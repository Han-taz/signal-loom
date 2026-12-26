"""An edit by chat changes what was asked and nothing else (P.1).

This runs over the 45 shipped strategies, and every selection of the cards is applied and compared
with the request by an oracle that reads the settings itself. What a model may do is in
`test_rephrase.py`, and `test_rule_corpus.py` compares what the rules do on random prices.
"""

from __future__ import annotations

import itertools
import json
import re
from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from app.copilot.change_set import ChangeSetStore
from app.copilot.changes import plain_facts, read_or_none, rule_sentences
from app.copilot.settle import EditRequest, Settlement
from app.copilot.truth import (
    asks_whether_done,
    claims_an_action,
    with_the_real_rule,
    without_claims,
)
from app.workflow.dna_parser import strategy_from_rules
from app.workflow.graph_reading import read_graph
from app.workflow.models import WorkflowGraph
from tests.test_chat_edits import ScriptedLLM, _client, _say, _sentences

Json = dict[str, Any]
FIXTURE = Path(__file__).parent / "fixtures" / "shipped_studio_graphs.json"
PRESETS: dict[str, WorkflowGraph] = {
    key.removeprefix("preset:"): WorkflowGraph.model_validate(graph)
    for key, graph in json.loads(FIXTURE.read_text(encoding="utf-8")).items()
    if key.startswith("preset:")
}
READABLE = {key: graph for key, graph in PRESETS.items() if read_or_none(graph) is not None}


def D(raw: str | int) -> Decimal:
    return Decimal(raw)


def built(sentence: str) -> WorkflowGraph:
    strategy = strategy_from_rules(sentence)
    assert strategy is not None, sentence
    return strategy.graph


def test_the_library_has_the_strategies_this_file_speaks_of() -> None:
    assert len(PRESETS) == 45 and len(READABLE) == 35


# -- requests, and an oracle that does not use the code under test ----------------------------------


def settings(graph: WorkflowGraph) -> dict[str, Any]:
    """Every setting of the graph by block, read from the raw configuration."""
    found: dict[str, Any] = {"name": graph.name, "policy": graph.execution_policy.value}
    for node in graph.nodes:
        for key, value in node.config.items():
            found[f"{node.type}:{node.id}.{key}"] = value
    return found


class Want:
    """One clause and what it must do to the settings of a graph."""

    def __init__(self, text: str, slot: str, value: Decimal | int | str) -> None:
        self.text, self.slot, self.value = text, slot, value

    def is_met_by(self, graph: WorkflowGraph) -> bool:
        if self.slot == "order_kind":
            return all(n.config["order_kind"] == self.value for n in graph.nodes if "order_kind" in n.config)
        if self.slot == "name":
            return graph.name == self.value
        if self.slot == "period":
            return any(n.type == "indicator" and n.config["period"] == self.value for n in graph.nodes)
        return any(
            n.config.get(self.slot) is not None and D(str(n.config[self.slot])) == self.value for n in graph.nodes
        )


def wants(graph: WorkflowGraph) -> list[Want]:
    """What a person may ask of this strategy, in several ways of saying it."""
    size = next((n.config for n in graph.nodes if n.type == "position_sizer"), None)
    found = [Want("지정가로 바꿔줘", "order_kind", "limit"), Want("이름을 새봄으로 바꿔줘", "name", "새봄")]
    if size is None:
        return found
    found += [
        Want("손절 6% 넣고", "stop_loss_pct", D("0.06")),
        Want("11% 먹으면 팔고", "take_profit_pct", D("0.11")),
        Want("고점 대비 9% 빠지면 팔아줘", "trailing_stop_pct", D("0.09")),
    ]
    if size.get("sizing_mode", "percent_of_equity") == "percent_of_equity":
        found.append(Want("주문 비중은 12%로 해줘", "equity_fraction", D("0.12")))
    periods = [n.config["period"] for n in graph.nodes if n.type == "indicator"]
    lines = [n.config["period"] for n in graph.nodes if n.type == "indicator" and n.config["indicator"] in {"sma", "ema"}]
    alone = [p for p in lines if periods.count(p) == 1]
    if alone:
        found.append(Want(f"{alone[0]}일선을 {alone[0] + 7}일선으로 바꾸고", "period", alone[0] + 7))
    return found


def allowed_settings(base: WorkflowGraph, graph: WorkflowGraph, asked: list[Want]) -> list[str]:
    """The settings that differ although no clause names them. Blocks added for a clause are fine."""
    old, new = settings(base), settings(graph)
    names = {w.slot for w in asked} | ({"source_node_ids", "primary_node_id"} if asked else set())
    # A stop brings its default wait, a longer line more bars, and a new block its wiring.
    follows = {"reentry_cooldown_bars", "source_node_id", "signal_node_id", "lookback"}
    return [
        key
        for key in old.keys() | new.keys()
        if old.get(key) != new.get(key) and key.rpartition(".")[2] not in names | follows
        # A sizer that ignored every sale has to listen to its new stop.
        and not (key.endswith(".exit_on_bearish") and new[key] is True and names & {"stop_loss_pct", "take_profit_pct", "trailing_stop_pct"})
        and not (key.partition(":")[0] == "position_guard" and key.partition(":")[2].partition(".")[0] not in base.node_map()
                 and new.get(key) is None)
    ]  # fmt: skip


def settled(base: WorkflowGraph, message: str) -> Settlement:
    return EditRequest(message, base).settle()


def every_selection(base: WorkflowGraph, cards: Settlement) -> Iterator[tuple[tuple[str, ...], WorkflowGraph]]:
    store = ChangeSetStore()
    view = store.create(base, cards.steps)
    needs = {c.change_id: set(c.requires) for c in view.changes}
    for size in range(1, len(view.changes) + 1):
        for chosen in itertools.combinations(view.changes, size):
            ids = {c.change_id for c in chosen}
            if all(needs[i] <= ids for i in ids):
                graph = store.select(view.change_set_id, sorted(ids), base, remember=False).graph
                yield tuple(c.request for c in chosen), graph


# -- the matrix --------------------------------------------------------------------------------------


@pytest.mark.parametrize("key", PRESETS)
def test_any_selection_of_cards_does_exactly_what_its_clauses_say(key: str) -> None:
    base = PRESETS[key]
    asked = wants(base)
    checked = 0
    for size in (1, 2, 3):
        for group in itertools.combinations(asked, size):
            ordered = sorted(group, key=lambda w: not w.text.endswith("고"))
            message = ", ".join(w.text for w in ordered)
            cards = settled(base, message)
            assert [s.request for s in cards.steps] == [w.text for w in ordered], (message, cards.refused)
            assert cards.refused == []
            for texts, graph in every_selection(base, cards):
                chosen = [w for w in ordered if w.text in texts]
                assert all(w.is_met_by(graph) for w in chosen), (message, texts)
                assert not any(w.is_met_by(graph) and not w.is_met_by(base) for w in ordered if w not in chosen)
                assert allowed_settings(base, graph, chosen) == [], (message, texts)
                checked += 1
    assert checked >= (3 if len(asked) == 2 else 100)


def test_a_card_is_never_empty_and_says_what_it_does() -> None:
    for base in PRESETS.values():
        cards = settled(base, ", ".join(w.text for w in sorted(wants(base), key=lambda w: not w.text.endswith("고"))))
        view = ChangeSetStore().create(base, cards.steps)
        for card in view.changes:
            assert card.title_ko and card.title_en
            for text in (card.title_ko, *card.also_ko):
                assert re.search(r"[a-z]+_[a-z0-9_]+|KRX:|None", text) is None, text


def test_every_strategy_is_said_in_sentences_without_internal_names() -> None:
    for key, base in PRESETS.items():
        for ko in (True, False):
            lines = rule_sentences(base, ko=ko)
            assert len(lines) >= 2, key
            assert re.search(r"[a-z]+_[a-z0-9_]+|None", " ".join(lines)) is None, lines
        assert "KRX:" not in " ".join(rule_sentences(base, ko=True))


# -- the reported conversations ----------------------------------------------------------------------

VOLUME = built("삼성전자 20일선 뚫고 올라오는데 거래량도 평소의 2배면 매수, 5일선 아래로 내려가면 매도")
KODEX = built("KODEX 200이 120일선 위일 때만 보유")


@pytest.mark.parametrize(
    ("message", "reason", "answer"),
    [
        ("RSI가 200을 넘으면 팔아줘", "0에서 100 사이", "RSI가 70을 넘으면 팔게 해줘"),
        ("RSI 200 넘으면 팔게 해줘", "0에서 100 사이", "RSI가 70을 넘으면 팔게 해줘"),
        ("RSI -10 밑이면 사게 해줘", "0에서 100 사이", "RSI가 30 이하일 때만 사게 해줘"),
        ("비중 200%로 해줘", "100% 이하", "비중을 10%로 바꿔줘"),
        ("손절 90%로 해줘", "1%에서 50%", "손절 7%로 해줘"),
        ("비중 5% 줄여줘", "지금 비중은 20%", "비중을 15%로 바꿔줘"),
        ("손절 5% 넣고 손절 10%로 해줘", "두 값", "손절 5% 넣고"),
        ("20일선 아래일 때만 사게 해줘", "절대 사지 않아요", "사는 조건을 종가가 20일 이동평균선보다 낮을 때로 바꿔줘"),
        ("외국인이 팔면 팔게 해줘", "수급", None),
    ],
)
def test_an_impossible_or_unclear_request_gets_a_reason_and_no_card(
    tmp_path: Path, message: str, reason: str, answer: str | None
) -> None:
    """The model must not be asked, because it answered such a request by turning the exit around."""
    llm = ScriptedLLM(RuntimeError("must not be asked"))
    with _client(tmp_path, llm) as client:
        body = _say(client, message, VOLUME.model_dump(mode="json"))
        assert llm.prompts == []
        assert body["extras"]["change_set"] is None and body["proposal_id"] is None and body["surfaces"] == []
        told = body["extras"]["not_understood"]
        assert reason in told[0]["reason"], told
        if answer is None:
            return
        assert answer in body["suggestions"]
        followed = _say(client, answer, VOLUME.model_dump(mode="json"))
    assert followed["extras"]["change_set"] is not None, "the alternative works"


HYNIX = built("SK하이닉스 20일 신고가 돌파하고 거래량 2배면 매수, 익절 15%, 손절 7%, 비중 10%")


@pytest.mark.parametrize(
    ("base", "message", "titles"),
    [
        (KODEX, "20일선으로 바꾸고 신호만 알려줘 주문은 하지 말고", ["사는 조건: 종가가 120일", "주문 방식: 내가 승인해야 주문해요 → 알림만"]),
        (KODEX, "macd도 양수일 때만 사게 조건 하나 더 붙이고 비중 15", ["사는 조건 추가: MACD 히스토그램이 0보다", "비중: 자산의 20%까지 사요 → 자산의 15%"]),
        (VOLUME, "5% 먹으면 팔고 3% 물리면 손절해", ["익절 추가: 산 가격보다 5%", "손절 추가: 산 가격보다 3%"]),
        (VOLUME, "거래량 조건 1.5배로 낮춰줘", ["사는 조건: 거래량이 직전 20일 평균의 2배"]),
        (HYNIX, "신고가 기준을 20일 말고 60일로 하고 목표수익은 30%까지 늘려", ["사는 조건: 종가가 최근 20일", "익절: 산 가격보다 15%"]),
        (HYNIX, "비중을 두배로 늘리고 싶은데 대신 손절은 반으로 줄여줘", ["비중: 자산의 10%까지 사요 → 자산의 20%", "손절: 산 가격보다 7% 내리면 모두 팔아요 → 산 가격보다 3.5%"]),
        (HYNIX, "아 그냥 손절 없애고 고점에서 10% 빠지면 파는 걸로 가자", ["손절 없애기", "추적 손절 추가: 산 뒤 가장 높았던 가격보다 10%"]),
        (HYNIX, "10일 저가 깨지면 바로 팔아버려", ["파는 조건 추가: 종가가 최근 10일 최저가보다"]),
        (HYNIX, "거래대금이 평소 두배 넘게 터질 때만 들어가게 해줄래?", ["사는 조건 추가: 거래대금이 직전 20일 평균의 2배"]),
        (HYNIX, "3일 연속 오르면 팔게 하고 갭 상승 3%일 때만 사게 해줘", ["파는 조건 추가: 종가가 3거래일 연속 올랐을 때", "사는 조건 추가: 시가가 전날 종가보다 3%"]),
    ],
)
def test_what_people_typed_is_read_without_a_model(base: WorkflowGraph, message: str, titles: list[str]) -> None:
    """Sentences from the runs on the real models, which failed or needed a model at first."""
    request = EditRequest(message, base)
    assert request.refused == []
    changes = ChangeSetStore().create(base, request.settle().steps).changes
    assert len(changes) == len(titles)
    assert all(c.title_ko.startswith(t) for c, t in zip(changes, titles, strict=True)), [c.title_ko for c in changes]


def test_an_impossible_part_does_not_hold_back_the_others(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        body = _say(client, "손절 7% 넣고 RSI 200 넘으면 팔게 해줘", VOLUME.model_dump(mode="json"))
    (card,) = body["extras"]["change_set"]["changes"]
    assert card["title_ko"].startswith("손절 추가")
    assert [n["text"] for n in body["extras"]["not_understood"]] == ["RSI 200 넘으면 팔게 해줘"]


LISTED = "첫째, 손절 7% 넣고, 둘째, 이동평균은 200일로 바꾸고, 셋째, 주문 비중은 10%로 줄여줘"


def test_three_requests_give_three_cards_without_doubts_about_list_words(tmp_path: Path) -> None:
    with _client(tmp_path, ScriptedLLM(RuntimeError("must not be asked"))) as client:
        body = _say(client, LISTED, KODEX.model_dump(mode="json"))
        changes = body["extras"]["change_set"]
        assert [c["title_ko"].split(":")[0] for c in changes["changes"]] == ["손절 추가", "사는 조건", "비중"]
        assert [c["requires"] for c in changes["changes"]] == [[], [], []]
        assert body["extras"]["not_understood"] == [] and body["reply_text"] == "변경 3건을 제안했어요. 아직 적용하지 않았어요."
        # The sale of a strategy that is held through follows its buying rule, and the card says so.
        assert "200일 이동평균선보다 낮을 때" in changes["changes"][1]["also_ko"][0]
        url = f"/api/v1/agent/change-sets/{changes['change_set_id']}/apply"
        only_stop = client.post(url, json={"change_ids": ["c1"], "active_workflow": KODEX.model_dump(mode="json")}).json()
    rule = " ".join(only_stop["rule_ko"])
    assert "120일" in rule and "자산의 20%까지" in rule and "7% 내리면 모두 팔아요" in rule
    assert "200일" not in rule and "10%" not in rule


@pytest.mark.parametrize("words", ["좀 덜 팔리게 해줘", "너무 자주 사는 것 같은데 까다롭게 해줘", "이 전략 좀 더 좋게 만들어줘", "좀 더 안전하게 바꿔줘", "손절 좀 넉넉하게"])
def test_every_idea_of_the_server_can_be_followed(words: str) -> None:
    for key, base in READABLE.items():
        for idea in EditRequest(words, base).ideas():
            followed = EditRequest(idea, base)
            assert followed.is_followed and len(followed.steps) == 1, (key, idea, followed.refused)
    stop = next(i for i in (*EditRequest(words, HYNIX).ideas(), "") if "손절" in i or not i)
    if stop:
        assert (stop == "손절 4.2%로 바꿔줘") is ("넉넉" not in words), stop


@pytest.mark.parametrize(
    ("message", "intent"),
    [
        ("RSI 25까지 기다렸다가 사고 싶어 그리고 한번에 너무 많이 사지 말고 10프로만", "edit_workflow"),
        ("코스피 분위기 안좋을 땐 사지 말아줘", "edit_workflow"),
        ("손절 3%로 바꾸고 무지개도 봐줘", "edit_workflow"),
        ("손절 규칙 설명해줘", "general_help"),
        ("환율 좀 봐줘", "general_help"),
    ],
)
def test_a_wish_about_the_open_strategy_is_an_edit_whatever_the_model_calls_it(tmp_path: Path, message: str, intent: str) -> None:
    """The second real model called both wishes questions, and the change was lost."""
    base = built("삼성전자 RSI 30 이하면 매수, RSI 70 이상이면 매도, 손절 5%, 비중 20%")
    with _client(tmp_path, ScriptedLLM(_sentences(), intent="general_help")) as client:
        body = _say(client, message, base.model_dump(mode="json"))
    assert body["intent"] == intent
    if "손절 3%" in message:
        (card,) = body["extras"]["change_set"]["changes"]
        assert "3% 내리면" in card["title_ko"]


def test_one_weight_of_a_portfolio_changes_alone() -> None:
    base = PRESETS["us-all-weather"]
    weights = next(n.config["target_weights"] for n in base.nodes)
    cards = settled(base, "SPY 비중을 20%로 올려줘")
    assert cards.graph.nodes[0].config["target_weights"] == {**weights, "AMEX:SPY": "0.20"}
    assert len(cards.steps) == 1 and settled(base, "카카오 비중을 20%로 올려줘").steps == []


def test_words_that_turn_a_rule_around_on_purpose_are_followed() -> None:
    base = built("삼성전자 RSI 30 이하면 매수, 5일선 아래로 내려가면 매도")
    cards = settled(base, "5일선 위로 올라가면 팔게 해줘")
    facts = plain_facts(read_graph(cards.graph))
    assert {f.value.operator for f in facts if f.slot == "signal_exit"} == {"lt", "gt"}, "said, so added; the old sale stays"


# -- what a model says --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "claim",
    [
        "손절 7%만 적용했어요.", "감시를 만들었습니다.", "전략을 저장했어요.", "비중을 10%로 줄였습니다.", "자동 운용을 시작했어요. 전략이 실행됐습니다.",
        "알림을 걸어 두었어요.", "매수 주문을 제출했습니다.", "조건을 추가해 드렸어요.", "RSI 조건이 반영되었습니다.", "손절 설정 완료했습니다.",
        "I've added the stop loss.", "The strategy has been saved.", "Your alert is now live.",
    ],
)  # fmt: skip
def test_a_claim_of_an_action_is_taken_out(claim: str) -> None:
    assert without_claims(f"RSI는 과매도 지표예요. {claim}") == "RSI는 과매도 지표예요."


@pytest.mark.parametrize(
    "text",
    [
        "아직 적용하지 않았어요.", "저장하면 다음 실행부터 반영돼요.", "손절을 5%로 줄여 보세요.", "주문이 거절됐어요. 한도를 넘었기 때문이에요.",
        "12월 24일에 삼성전자를 5주 매수했어요.", "정부가 [규제를 완화했다](https://a.kr/1)고 해요.", "주가가 3% 올랐어요.",
        "The rule was not applied.", "If you save it, the change is kept.",
    ],
)  # fmt: skip
def test_reports_and_advice_stay(text: str) -> None:
    assert not any(claims_an_action(s) for s in [text]) and without_claims(text) == text


def test_a_pending_alert_is_not_called_made(tmp_path: Path) -> None:
    """The model said "감시를 만들었습니다" for a proposal that waited for the user."""
    say = json.dumps({"type": "final", "markdown": "감시를 만들었습니다. (command:create_watch) 삼성전자는 반도체 회사예요.", "suggestions": []})
    llm = ScriptedLLM(say, intent="general_help")
    with _client(tmp_path, llm) as client:
        body = _say(client, "삼성전자는 어떤 회사야")
    assert body["reply_text"] == "삼성전자는 반도체 회사예요.\n\n> 이 답변으로 바뀌거나 시작된 것은 없어요."


def test_the_open_strategy_is_described_from_its_graph() -> None:
    base = built("삼성전자 RSI 30 이하면 매수, RSI 70 이상이면 매도, 손절 7%")
    wrong = "이 전략은 RSI 70 이상일 때 7% 손절로 팔아요. 검증은 거래 수가 적어서 확실하지 않아요."
    said = with_the_real_rule(wrong, "이 검증 결과가 왜 이래?", base, ko=True)
    assert "7% 손절로 팔아요" not in said and "거래 수가 적어서" in said
    assert "RSI(14)가 70 이상일 때 모두 팔아요." in said and "산 가격보다 7% 내리면 모두 팔아요(손절)." in said
    assert with_the_real_rule("환율은 1,400원이에요.", "환율 알려줘", base, ko=True) == "환율은 1,400원이에요."


def test_whether_something_was_applied_or_saved_is_answered_from_the_records(tmp_path: Path) -> None:
    assert asks_whether_done("방금 손절 적용됐어?") and asks_whether_done("저장된 거지?")
    assert not asks_whether_done("손절은 어떻게 추가해?") and not asks_whether_done("비중 10%로 바꿔줘")
    llm = ScriptedLLM(RuntimeError("must not be asked"))
    canvas = KODEX.model_dump(mode="json")
    with _client(tmp_path, llm) as client:
        body = _say(client, LISTED, canvas)
        thread = {"thread_id": body["thread_id"]}
        before = _say(client, "손절 적용됐어?", canvas, **thread)["reply_text"]
        url = f"/api/v1/agent/change-sets/{body['extras']['change_set']['change_set_id']}/apply"
        applied = client.post(url, json={"change_ids": ["c1"], "active_workflow": canvas}).json()["graph"]
        after = _say(client, "손절 적용됐어?", applied, **thread)["reply_text"]
        client.post("/api/v1/workflows?expected_revision=0", json=applied)
        saved = _say(client, "저장됐어?", client.get(f"/api/v1/workflows/{applied['id']}").json(), **thread)["reply_text"]
    assert "[적용 안 됨]** 손절 추가" in before and "아직 저장한 적이 없어요" in before
    assert "[적용됨]** 손절 추가" in after and "[적용 안 됨]** 비중" in after
    assert "저장된 그대로예요" in saved and "운용하고 있지 않아요" in saved
