"""A model may only word a wish. It never builds, and the app never shows a sentence that it did not try (P.1).

The fake models here do what the real one did: they bring numbers along, name another index, turn a
side around, replace "and" by "or", drop a stop, or answer with something that no reader knows.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest

from app.copilot import rephrase as module
from app.copilot.asked_for import rules_that_stay
from app.copilot.changes import changes_between, outcome
from app.copilot.rephrase import Rephrasing, rephrase
from app.copilot.service import CopilotService, CopilotTurnRequest
from app.copilot.settle import EditRequest
from app.copilot.truth import with_app_facts, with_the_real_rule
from app.workflow.dna_parser import strategy_from_rules
from app.workflow.models import WorkflowGraph
from app.workflow.prompt_reading import explain_unread
from tests.rule_corpus import BASES, graph_of
from tests.test_chat_edits import ScriptedLLM, _assert_no_proposal, _client, _say, _sentences

Json = dict[str, Any]
HOLD, RSI, DIP = (graph_of(BASES[name]) for name in ("hold-stops", "rsi", "dip"))


def _built(sentence: str) -> WorkflowGraph:
    made = strategy_from_rules(sentence)
    assert made is not None and made.is_complete
    return made.graph


TRAIL = _built("테슬라 종가가 최근 20일 최고가보다 높을 때 매수, 비중 5%, 추적 손절 7%")
CROSS = _built("삼성전자 20일선이 60일선 위일 때 매수, 20일선이 60일선을 하향 돌파하면 매도, 손절 7%, 익절 15%")


def _open(graph: WorkflowGraph) -> Json:
    return graph.model_dump(mode="json")


async def _said(message: str, base: WorkflowGraph | None, *replies: str) -> tuple[Rephrasing | None, ScriptedLLM]:
    llm = ScriptedLLM(*replies)
    return await rephrase(llm, message, base=base, model=None, ko=True), llm


async def test_a_condition_that_was_read_keeps_its_meaning_in_the_offer() -> None:
    message = "SK하이닉스 종가가 120일선 위로 올라가면 사고 아래로 가면 팔아, 손절 5%"
    state = "SK하이닉스 종가가 120일 이동평균선보다 높을 때 매수, 종가가 120일 이동평균선보다 낮을 때 매도, 손절 5%"
    cross = "SK하이닉스 종가가 120일 이동평균선을 위로 뚫을 때 매수, 종가가 120일 이동평균선을 아래로 뚫을 때 매도, 손절 5%"
    found, llm = await _said(message, None, _sentences(state), _sentences(cross))
    assert found is not None and found.sentences == (cross,)
    assert "keep crossing apart" in json.dumps(llm.prompts[1])


# -- nothing is built before the user has sent a sentence ----------------------------------------------


def test_a_model_only_proposes_words_and_the_reader_builds_after_a_press(tmp_path: Path) -> None:
    wish = "볼밴 하단 아니어도 rsi가 25밑이면 그때도 매수해주라"
    sentence = "RSI(14)가 25보다 낮을 때도 사게 해줘"
    base = graph_of(BASES["bands"])
    with _client(tmp_path, ScriptedLLM(_sentences(sentence))) as client:
        offered = _say(client, wish, _open(base))
        pressed = _say(client, sentence, _open(base))
    _assert_no_proposal(offered)
    assert offered["extras"]["change_set"] is None and offered["llm_used"] is True
    assert sentence in offered["reply_text"] and "확인해 주세요" in offered["reply_text"]
    assert "사는 조건 추가: RSI(14)가 25보다 낮을 때" in offered["reply_text"] and "그 뒤 파는 규칙" in offered["reply_text"]
    assert offered["suggestions"] == [sentence]
    (card,) = pressed["extras"]["change_set"]["changes"]
    assert card["title_ko"] == "사는 조건 추가: RSI(14)가 25보다 낮을 때" and pressed["llm_used"] is False


def test_a_new_strategy_is_not_built_from_a_message_that_was_not_read(tmp_path: Path) -> None:
    sentence = "삼성전자 RSI(14)가 30 이하일 때 매수, RSI(14)가 70 이상일 때 매도, 손절 7%"
    with _client(tmp_path, ScriptedLLM(_sentences(sentence), intent="create_strategy")) as client:
        offered = _say(client, "삼선전자 알에스아이 30 미티면 사고 70 위면 팔고 손절 7프로 전략 만들어줘")
        pressed = _say(client, sentence)
    _assert_no_proposal(offered)
    assert offered["suggestions"] == [sentence] and pressed["candidate_graph"] is not None


def test_a_vague_wish_gives_choices_and_no_change(tmp_path: Path) -> None:
    choices = ("손절 4%로 바꿔줘", "비중을 5%로 바꿔줘")
    with _client(tmp_path, ScriptedLLM(_sentences(*choices, vague=True))) as client:
        body = _say(client, "좀 더 안전하게 해줘", _open(HOLD))
        for choice in body["suggestions"]:
            assert _say(client, choice, _open(HOLD))["extras"]["change_set"] is not None
    _assert_no_proposal(body)
    assert body["suggestions"] == list(choices) and "다를 수 있는 예시예요" in body["reply_text"]


def test_a_part_that_was_read_is_offered_and_the_other_is_named(tmp_path: Path) -> None:
    with _client(tmp_path, ScriptedLLM(_sentences(left_out=("무지개가 뜨면 쉬게",)), _sentences())) as client:
        body = _say(client, "손절 3%로 바꾸고 무지개가 뜨면 쉬게 해줘", _open(HOLD))
    (card,) = body["extras"]["change_set"]["changes"]
    assert "3% 내리면" in card["title_ko"]
    assert [n["text"] for n in body["extras"]["not_understood"]] == ["무지개가 뜨면 쉬게 해줘"]


def test_a_protection_stays_while_a_part_was_not_read(tmp_path: Path) -> None:
    """"손절은 없애고 -6% 되면 ..." took the stop away, and the sale at -6% was missing."""
    with _client(tmp_path, ScriptedLLM(_sentences(), _sentences())) as client:
        body = _say(client, "손절 없애고 무지개가 뜨면 팔게 해줘", _open(HOLD))
    assert body["extras"]["change_set"] is None
    assert any("파는 규칙을 없애는 이 변경도 멈췄어요" in n["reason"] for n in body["extras"]["not_understood"])


@pytest.mark.parametrize("reply", [RuntimeError("down"), "no json", json.dumps({"sentences": "x"}), json.dumps({"type": "tool_calls"})])
def test_a_model_that_fails_leaves_reasons_and_no_change(tmp_path: Path, reply: str | Exception) -> None:
    with _client(tmp_path, ScriptedLLM(reply, reply)) as client:
        body = _say(client, "무지개가 뜨면 쉬게 해줘", _open(HOLD))
    _assert_no_proposal(body)
    assert [n["text"] for n in body["extras"]["not_understood"]] == ["무지개가 뜨면 쉬게 해줘"]


# -- sentences that the app does not show -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("base", "message", "sentence", "why"),
    [
        (RSI, "하닉 살때 5주씩만 사주라", "10주씩 사게 바꿔줘", "10주"),
        (RSI, "rsi 25밑에서만 사는걸로", "RSI(14)가 25보다 높을 때만 사게 해줘", "other side"),
        (HOLD, "120일선 깨지면 파는걸로 갈아타자", "파는 조건을 종가가 120일 이동평균선보다 높을 때로 바꿔줘", "other side"),
        (DIP, "나스닥 200일선 위에서만 사는걸로", "코스피200이 200일선 위일 때만 사게 해줘", "another index"),
        (DIP, "TSLA 말고 MSFT로 비중은 3%", "비중을 3%로 바꿔줘", "keeps the old one"),
        (DIP, "카카오로 갈아타자", "애플 주식으로 바꿔줘", "does not name this stock"),
        (HOLD, "150일선 말고 120일선 보자", "종가가 120일 이동평균선보다 높을 때만 사는 조건 추가해줘", "still use 150"),
        (HOLD, "좀 더 안전하게 부탁", "손절만 없애줘", "weakens a selling rule"),
        (HOLD, "추세 좋을때만 들어가자", "무지개가 뜰 때만 사게 해줘", "does not know the word"),
        (None, "카카오 거래량 3배 터지면서 5% 오르면 사는 전략", "카카오 거래량이 직전 20일 평균의 3배 이상일 때 또는 종가가 전날보다 5% 이상 올랐을 때 매수", '"or"'),
        (None, "카카오 rsi 30 밑이면 줍는 전략", "삼성전자 RSI(14)가 30 이하일 때 매수", "another stock"),
        (None, "카카오 rsi 30 밑이면 줍는 전략", "카카오 RSI(14)가 30 이하일 때 매수, RSI(14)가 30 이하일 때 매도", "never buys"),
        (None, "카카오 rsi 30 밑이면 줍는 전략", "카카오 RSI(14)가 30 이하일 때 매수, 익절 15%", "15%"),
        # Found by the last user test: another sale in the place of one that the app cannot do.
        (RSI, "사고 3일 지나면 무조건 팔아", "종가가 3거래일 연속 떨어졌을 때 파는 조건 추가해줘", "number of days"),
        (RSI, "일주일 들고 있다가 팔아", "RSI로 파는 조건 없애줘", "number of days"),
        (HOLD, "만약 한 달 안에 안 오르면 팔아", "손절만 없애줘", "number of days"),
        (None, "네이버 rsi 30 이하면 사고 5일 뒤에 팔아", "네이버 RSI(14)가 30 이하일 때 매수, 종가가 5일 이동평균선보다 낮을 때 매도", "number of days"),
        (HOLD, "매도는 손절만 남겨", "익절만 없애줘", "exactly one selling rule stays"),
        (CROSS, "익절은 놔두고 신호 매도만 빼", "신호로 파는 조건만 없애줘, 손절만 없애줘", "weakens a selling rule"),
        (CROSS, "손절 없애면 안 돼", "손절만 없애줘", "wants to keep"),
        (CROSS, "익절 그대로 두고 손절이랑 데크 매도 둘 다 빼", "익절만 없애줘", "wants to keep"),
        (CROSS, "손절이랑 익절은 유지하고 데크만 어케 좀", "익절만 없애줘", "wants to keep"),
        (HOLD, "익절 빼고 다 없애", "익절만 없애줘", "exactly one selling rule stays"),
        (HOLD, "손절만 남기고 파는 조건 다 빼", "파는 조건을 모두 없애줘", "exactly one selling rule stays"),
        (TRAIL, "트레일링 말고 그냥 손절 10%", "손절 10%로 바꿔줘", "does not want"),
        (RSI, "70 넘으면 말고 70에서 다시 내려올 때 팔아", "RSI(14)가 70 이상일 때 파는 조건 없애줘, RSI(14)가 70보다 높을 때 파는 조건 추가해줘", "moment of a crossing"),
        (HOLD, "60일선 밑으로 내려가고 RSI 50 아래면 팔아", "종가가 60일 이동평균선보다 낮을 때 파는 조건 추가해줘, RSI(14)가 50보다 낮을 때 파는 조건 추가해줘", "wants them together"),
        (HOLD, "5일선 20일선 데드크로스로 바꿔", "사는 조건을 5일 이동평균선이 20일 이동평균선을 아래로 뚫을 때로 바꿔줘", "about selling"),
        (RSI, "20일선 위로 다시 올라오면 팔아", "파는 조건을 종가가 20일 이동평균선보다 높을 때로 바꿔줘", "moment of a crossing"),
        (None, "카카오 120일선 아래일 때만 사고 120일선 아래로 내려가면 다 팔아줘",
         "카카오 종가가 120일 이동평균선보다 낮을 때 매수, 종가가 120일 이동평균선보다 높을 때 매도", "other side"),
    ],
)
async def test_a_sentence_that_says_something_else_is_sent_back_and_never_shown(
    base: WorkflowGraph | None, message: str, sentence: str, why: str
) -> None:
    found, llm = await _said(message, base, _sentences(sentence), _sentences(sentence))
    assert found is not None and found.sentences == ()
    assert why in llm.prompts[1]["not_understood"][sentence], "the model hears why, once"


def test_news_on_a_strategy_screen_is_no_wish_about_the_rule(tmp_path: Path) -> None:
    with _client(tmp_path, ScriptedLLM('{"intent": "edit_workflow"}', '{"done": true}', "answer")) as client:
        assert _say(client, "삼성전자 이번 주 뉴스 알려줘", _open(RSI))["intent"] == "general_help"
        assert _say(client, "뉴스 나오면 사는 조건 추가해줘", _open(RSI))["intent"] == "edit_workflow"


async def test_the_second_answer_counts_when_it_is_right() -> None:
    right = "150일선을 120일선으로 바꿔줘"
    found, _ = await _said("150일선 넘 느린듯 120일선 가자", HOLD, _sentences("120일선으로 갈아타기"), _sentences(right))
    assert found == Rephrasing("same", (right,))


async def test_a_lost_number_makes_a_sentence_only_close() -> None:
    message = "손절은 8퍼로 늘리고 익절은 20퍼에서"
    short = _sentences("손절 8%로 바꿔줘")
    found, llm = await _said(message, HOLD, short, short)
    assert found is not None and found.kind == "close"
    assert "20%" in llm.prompts[1]["not_understood"]["손절 8%로 바꿔줘"]


async def test_one_wish_in_pieces_is_joined() -> None:
    found, _ = await _said("손절은 8퍼로 늘리고 익절은 20퍼에서", HOLD, _sentences("손절 8%로 바꿔줘", "익절 20%로 바꿔줘"))
    assert found == Rephrasing("same", ("손절 8%로 바꿔줘, 익절 20%로 바꿔줘",))


# -- the sentences that the model is told -------------------------------------------------------------------


def test_every_sentence_in_the_prompt_is_read() -> None:
    graphs = [graph_of(rule) for rule in BASES.values()]
    examples = [s for _, reply in module._EDIT_EXAMPLES for s in reply["sentences"]]
    forms = [re.sub(r"\s*\([A-Za-z].*$", "", form) for form in module._EDITS]
    for form in [*forms, *(part for example in examples for part in example.split(", "))]:
        with_rule = re.search(r"\bC(?=로|만|도|\s)", form)
        for condition in module._CONDITIONS if with_rule else ("",):
            sentence = re.sub(r"\bC(?=로|만|도|\s)", condition, form).replace("D로", "RSI(14)가 77 이상일 때로") if with_rule else form
            read = [r for g in graphs for r in EditRequest(sentence, g).refused]
            follows = any(EditRequest(sentence, g).is_followed for g in graphs)
            assert follows or not any(r.unread and "읽지 못했어요" in r.reason for r in read), sentence
    for sentence in [*module._NEW, *(s for _, reply in module._NEW_EXAMPLES for s in reply["sentences"])]:
        made = strategy_from_rules(sentence)
        assert made is not None and made.is_complete, sentence


@pytest.mark.parametrize(("strategy", "indicator"), [("애플 MACD 양전환에 매수", "MACD"), ("애플 20일선 60일선 골든크로스에 매수", "20일")])
def test_a_cross_is_about_the_lines_of_the_open_strategy(strategy: str, indicator: str) -> None:
    made = strategy_from_rules(strategy)
    assert made is not None
    request = EditRequest("데드크로스에 팔게 해줘", made.graph)
    (change,) = changes_between(made.graph, request.settle().graph, ko=True)
    assert indicator in change.new_text and "5일" not in change.new_text
    named = EditRequest("5일선 20일선 데드크로스에 팔게 해줘", made.graph).settle().graph
    (as_named,) = changes_between(made.graph, named, ko=True)
    assert "5일" in as_named.new_text


# -- the owner sees every rule that sells ---------------------------------------------------------------


@pytest.mark.parametrize("message", ["손절은 하지 말고 데드크로스에만 팔아", "데드크로스에만 팔아"])
def test_only_this_sale_is_not_done_while_a_stop_sells_too(tmp_path: Path, message: str) -> None:
    """The last user test read "이미 그렇게 되어 있어요" while a 7% stop was still there."""
    with _client(tmp_path, ScriptedLLM()) as client:
        body = _say(client, message, _open(CROSS))
        (first, *_) = body["suggestions"]
        pressed = _say(client, first, _open(CROSS))
    (said,) = body["extras"]["not_understood"]
    assert "이미 그렇게" not in said["reason"] and "손절 7%" in said["reason"] and "익절 15%" in said["reason"]
    assert first == "손절만 없애줘, 익절만 없애줘"
    assert len(pressed["extras"]["change_set"]["changes"]) == 2


def test_what_is_there_already_is_said_with_the_other_sales(tmp_path: Path) -> None:
    with _client(tmp_path, ScriptedLLM()) as client:
        body = _say(client, "데드크로스에 팔아", _open(CROSS))
    (said,) = body["extras"]["not_understood"]
    assert "이미 그렇게" in said["reason"] and "손절 7%" in said["reason"]


def test_a_stop_that_goes_with_the_same_message_is_not_named_again(tmp_path: Path) -> None:
    with _client(tmp_path, ScriptedLLM()) as client:
        body = _say(client, "손절은 빼고 익절도 빼줘, 데드크로스에서만 팔아", _open(CROSS))
    assert body["extras"]["change_set"] is not None
    assert not any("어느 것을 없앨지" in n["reason"] for n in body["extras"]["not_understood"])


def test_an_offer_shows_every_rule_that_would_sell(tmp_path: Path) -> None:
    """A model that misses "only" cannot hide the stop that stays."""
    sentence = "종가가 60일 이동평균선보다 낮을 때 파는 조건 추가해줘"
    with _client(tmp_path, ScriptedLLM(_sentences(sentence), _sentences(sentence))) as client:
        body = _say(client, "60일선 이탈 시엔 정리하는 걸루 함 넣어보자구", _open(CROSS))
    assert body["suggestions"] == [sentence]
    line = next(x for x in body["reply_text"].splitlines() if "그 뒤 파는 규칙" in x)
    for rule in ("60일 이동평균선보다 낮을 때", "20일 이동평균선이 60일", "손절 7%", "익절 15%"):
        assert rule in line
    assert "4개(하나만 맞아도 모두 팔아요)" in line


def test_a_wish_about_sales_never_deletes_a_strategy(tmp_path: Path) -> None:
    with _client(tmp_path, ScriptedLLM(_sentences(), _sentences(), intent="delete_workflow")) as client:
        body = _say(client, "익절 빼고 다 없애", _open(CROSS))
        asked = _say(client, "KODEX 200 150일선 위 보유 전략 삭제해줘", _open(CROSS))
    assert body["intent"] == "edit_workflow" and not any("삭제" in s for s in body["suggestions"])
    assert asked["intent"] == "delete_workflow" and asked["extras"]["change_set"] is None


@pytest.mark.parametrize("message", ["주말 전에는 다 팔아", "며칠 뒤에 안 오르면 손절해", "일주일 들고 있다가 팔아", "한 달 지나면 정리해"])
def test_a_sale_at_a_time_gets_a_reason_and_no_other_sale(tmp_path: Path, message: str) -> None:
    """A model called these vague and offered stops and averages as examples."""
    examples = _sentences("손절 5%로 바꿔줘", "종가가 20일 이동평균선보다 낮을 때 파는 조건 추가해줘", vague=True)
    with _client(tmp_path, ScriptedLLM(examples, examples)) as client:
        body = _say(client, message, _open(CROSS))
    _assert_no_proposal(body)
    assert body["suggestions"] == [] and body["extras"]["not_understood"]


@pytest.mark.parametrize(
    "message", ["데드크로스 매도는 없애줘", "20일선 60일선 데드크로스 매도 빼줘", "20일선이 60일선을 아래로 뚫을 때 파는 조건 없애줘"]
)
def test_a_named_sale_goes_and_is_never_called_done_already(tmp_path: Path, message: str) -> None:
    """The reader took the condition for one to add, found it there, and said "이미 그렇게 되어 있어요"."""
    with _client(tmp_path, ScriptedLLM()) as client:
        body = _say(client, message, _open(CROSS))
    (card,) = body["extras"]["change_set"]["changes"]
    assert card["title_ko"].startswith("파는 조건 없애기: 20일 이동평균선이 60일") and body["extras"]["not_understood"] == []


def test_a_sale_that_is_not_there_is_not_added_by_its_removal() -> None:
    edit = EditRequest("5일선 20일선 데드크로스 매도 빼줘", CROSS)
    assert edit.steps == [] and "이미" not in edit.refused[0].reason


def test_the_result_names_what_goes_along() -> None:
    after = EditRequest("종가가 20일 이동평균선보다 낮을 때도 사게 해줘", RSI).settle().graph
    assert "하나만 맞아도" in outcome(RSI, after, ko=True)


def test_an_order_draft_is_never_for_a_stock_that_nobody_named(tmp_path: Path) -> None:
    with _client(tmp_path, ScriptedLLM(intent="prepare_order")) as client:
        body = _say(client, "지정가로 1주 주문 준비해줘", None)
    assert "어느 종목" in body["reply_text"] and not body["surfaces"]


@pytest.mark.parametrize(
    ("message", "stays"),
    [
        ("손절 없애면 안 돼", {"stop_loss_pct"}),
        ("트레일링은 지우지 마라", {"trailing_stop_pct"}),
        ("익절 그대로 두고 손절 빼", {"take_profit_pct"}),
        ("손절 빼고 익절은 유지", {"take_profit_pct"}),
        ("손절이랑 익절은 그대로", {"stop_loss_pct", "take_profit_pct"}),
        ("손절은 없애고, RSI 매도는 그대로 둬", set()),
        ("익절 없애줘", set()),
        ("손절 빼고 트레일링 8 넣고 상단 매도는 유지", {"trailing_stop_pct"}),
    ],
)
def test_the_stops_that_a_message_keeps(message: str, stays: set[str]) -> None:
    assert rules_that_stay(message) == stays


@pytest.mark.parametrize("message", ["손절 없애지 마", "손절 없애면 안 돼", "손절은 빼지 말아줘", "익절 지우면 안됨"])
def test_the_reader_never_removes_what_should_stay(message: str) -> None:
    assert EditRequest(message, CROSS).steps == []


def test_a_market_that_sells_also_says_that_it_stops_buying(tmp_path: Path) -> None:
    with _client(tmp_path, ScriptedLLM()) as client:
        body = _say(client, "S&P500이 200일선 아래면 다 팔고 사지도 마", _open(RSI))
    (card,) = body["extras"]["change_set"]["changes"]
    assert "모두 팔고, 새로 사지도 않아요" in card["title_ko"] and body["extras"]["not_understood"] == []


# -- what a model writes about the app ------------------------------------------------------------------


@pytest.mark.parametrize(
    "claim",
    [
        "전체 정지, 야간 보호, 위험 한도는 매수를 제한할 수 있지만 매도에는 적용되지 않습니다.",
        "전체 정지를 눌러도 손절은 그대로 나갑니다.",
        "킬 스위치는 매수만 막아요.",
    ],
)
def test_the_app_says_itself_that_the_stop_button_blocks_stops(claim: str) -> None:
    """The real model wrote the first one although its prompt says the opposite."""
    said = with_app_facts(f"RSI는 과매도 지표예요. {claim}", "위험해?", ko=True)
    assert claim not in said and "RSI는 과매도 지표예요." in said
    assert "손절도 나가지 않아요" in said


def test_the_words_about_the_stop_button_match_the_risk_engine() -> None:
    source = (Path(__file__).parents[1] / "app/engine/risk.py").read_text()
    kill = source[source.index("# 1. Global Kill Switch") : source.index("# 2. Symbol")]
    assert "OrderSide" not in kill, "the stop button now tells purchases and sales apart; change truth.py"


@pytest.mark.parametrize(
    "claim",
    [
        "20일선이 60일선을 아래로 뚫는 데드크로스가 발생하려면 추가 하락이 필요합니다.",
        "여러 번 신호가 나오면 누적 비중이 커질 수 있습니다.",
        "현재 운용 중인 전략의 규칙입니다.",
    ],
)
def test_an_answer_about_the_rule_keeps_no_guess_and_labels_the_rest(claim: str) -> None:
    said = with_the_real_rule(f"RSI는 47이에요. {claim}", "이 전략 괜찮아 보여?", CROSS, ko=True)
    assert claim not in said and "아래로 뚫을 때 모두 팔아요" in said
    assert said.index("AI가 덧붙인 설명") < said.index("RSI는 47이에요.")


def test_an_index_in_a_wish_about_the_open_strategy_is_a_market_and_not_a_stock(tmp_path: Path) -> None:
    offered = _sentences("코스피 종가가 120일 이동평균선보다 높을 때만 매수")
    with _client(tmp_path, ScriptedLLM(offered, offered, intent="create_strategy")) as client:
        body = _say(client, "코스피가 120일선 위일 때만 사게 해줘. 파는 건 상관없이", _open(CROSS))
    (card,) = body["extras"]["change_set"]["changes"]
    assert body["intent"] == "edit_workflow" and card["title_ko"].startswith("시장 조건 추가: KODEX 200이 120일선 아래면")
    assert "전체 정지" not in body["reply_text"] and not any("매수" in s for s in body["suggestions"])


@pytest.mark.parametrize(
    ("message", "fact"),
    [
        ("전체 정지 누르면 손절은 나가지?", "손절도 나가지 않아요"),
        ("야간 보호 켜면 손절도 안 돼?", "파는 주문은 막지 않아요"),
        ("위험 한도 걸리면 못 팔아?", "이 한도들은 파는 주문을 막지 않아요"),
    ],
)
def test_a_question_about_a_feature_needs_no_model(tmp_path: Path, message: str, fact: str) -> None:
    with _client(tmp_path, ScriptedLLM()) as client:
        body = _say(client, message, _open(CROSS))
    assert fact in body["reply_text"] and body["llm_used"] is False and body["extras"]["change_set"] is None


def test_a_next_step_never_loosens_a_stop_that_nobody_asked_about(tmp_path: Path) -> None:
    base = _built("삼성전자 RSI(14)가 30 이하일 때 매수, 손절 5%")
    with _client(tmp_path, ScriptedLLM('{"intent": "explain_workflow"}')) as client:
        body = _say(client, "이 전략 설명해줘", _open(base))
    assert "손절 7% 추가해줘" not in body["suggestions"]


def test_the_wait_that_goes_with_the_last_stop_is_named() -> None:
    settled = EditRequest("익절 없애고 손절도 없애줘", CROSS).settle()
    assert len(settled.steps) == 2
    assert any("모두 판 뒤 3거래일 동안 다시 사지 않아요" in w for w in settled.warnings)
    assert EditRequest("익절 없애줘", CROSS).settle().warnings == ()


def test_a_wish_to_sell_is_not_sent_to_the_buying_block() -> None:
    message = "60일선 말고 가격이 20일선 밑으로 내려가면 팔아"
    why = explain_unread(message)
    assert why is None or "수식이 맞으면 사기'에" not in why[0]
    assert EditRequest(message, CROSS).is_followed, "the glossary reads it now"


@pytest.mark.parametrize(
    "claim",
    [
        "다만 손절 규칙을 아예 두지 않으면 가격이 내려가도 전략이 자동으로 팔지 않으므로, 하락분을 떠안게 됩니다.",
        "항상 승인 후 주문 또는 알림만 방식으로만 움직입니다.",
    ],
)
def test_a_model_never_says_that_nothing_is_sold(claim: str) -> None:
    said = with_the_real_rule(f"RSI는 47이에요. {claim}", "손실 나면 안 팔고 버틸래", CROSS, ko=True)
    assert claim not in said and "아래로 뚫을 때 모두 팔아요" in said


def test_the_words_of_the_app_are_whole() -> None:
    """The check of the model's sentences once cut the app's own fact in half."""
    asked = CopilotTurnRequest(message="이 규칙 괜찮아 보여?", active_workflow=CROSS)
    said = CopilotService._checked_answer("RSI는 47이에요. 위험 한도는 매도를 막습니다.", asked, ko=True)
    assert "위험 한도는 매도를 막습니다" not in said and "RSI는 47이에요." in said
    assert "- 위험 한도: 한 번에 사는 금액" in said and "장이 닫혔거나" in said


def test_a_warning_about_an_edit_stands_in_the_answer(tmp_path: Path) -> None:
    """The pane shows the answer. `extras.warnings` alone never reached a person."""
    with _client(tmp_path, ScriptedLLM()) as client:
        both = _say(client, "익절 없애고 손절도 없애줘", _open(CROSS))
        every = _say(client, "파는 규칙을 모두 없애줘", _open(CROSS))
        one = _say(client, "손절 5%로 바꿔줘", _open(CROSS))
    assert "[주의]" in both["reply_text"] and "모두 판 뒤 3거래일" in both["reply_text"]
    assert "파는 규칙이 하나도 없어요" in every["reply_text"]
    assert "[주의]" not in one["reply_text"]


@pytest.mark.parametrize("message", ["이거 언제 팔아?", "손실 나면 안 팔고 버틸래", "데드크로스 나면 파는 거 맞아?", "손절 이미 있지?"])
def test_whether_it_sells_is_answered_by_the_rules_alone(message: str) -> None:
    said = with_the_real_rule("120일선은 약 86,411원이에요. 지금은 여유 있습니다.", message, CROSS, ko=True)
    assert "산 가격보다 7% 내리면 모두 팔아요" in said and "86,411" not in said and "AI가" not in said


def test_an_opinion_on_a_stop_may_come_from_the_model() -> None:
    said = with_the_real_rule("변동이 큰 종목이에요.", "손절 7%면 적당해?", CROSS, ko=True)
    assert said.index("AI가 덧붙인 설명") < said.index("변동이 큰 종목이에요.")


@pytest.mark.parametrize(
    ("phrase", "partly"),
    [
        ("골든크로스 반대 신호 대신 종가가 20일선 밑이면 팔게", False),
        ("MACD 반대 신호가 나오면 팔게 해줘", False),
        ("일반 손절 대신 RSI 80 넘으면 팔아", False),
        ("반드시 다 팔아", False),
        ("반만 먼저 팔아", True),
        ("반 정도 팔아", True),
        ("절반 팔고 나머지는 들고 가", True),
        ("10% 오르면 일부 매도", True),
    ],
)
def test_only_a_wish_to_sell_a_part_is_refused_as_one(phrase: str, partly: bool) -> None:
    """The word for "half" also stands in "반대" and "일반"."""
    why = explain_unread(phrase)
    assert (why is not None and why[0].startswith("일부만 파는 규칙은 없어요")) is partly
