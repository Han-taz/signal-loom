"""Editing and deleting strategies by chat with the rules alone: exact graphs, refusals, targets."""

from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from functools import partial
from pathlib import Path
from typing import Any, cast

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.config import Settings
from app.copilot.service import _extract_share_count
from app.domain.models import TradingMode
from app.main import create_app
from app.workflow.models import WorkflowGraph
from app.workflow.patch_ops import UpdateNodeConfigOp, apply_workflow_patch
from app.workflow.semantic_validator import validate_workflow_semantics
from tests.test_a2ui_copilot import _QuoteRecordingBroker

Json = dict[str, Any]
Shape = tuple[dict[str, Json], set[str]]

DATA = {"symbol": {"exchange": "KRX", "ticker": "005930"}, "lookback": 40}


def _workflow(workflow_id: str = "wf-main", name: str = "삼성 추세", policy: str = "APPROVAL_REQUIRED") -> Json:
    """data -> sma/macd -> cross -> ai -> sizer (10%) -> order."""
    nodes: dict[str, tuple[str, Json]] = {
        "data": ("ohlcv_data", DATA),
        "sma": ("indicator", {"source_node_id": "data", "indicator": "sma", "period": 20}),
        "cross": (
            "condition_filter",
            {
                "left_node_id": "data",
                "left_field": "latest_close",
                "operator": "gt",
                "right_node_id": "sma",
                "right_field": "value",
            },
        ),
        "ai": ("ai_signal", {"source_node_id": "cross", "min_confidence": "0.65"}),
        "sizer": (
            "position_sizer",
            {
                "signal_node_id": "ai",
                "sizing_mode": "percent_of_equity",
                "equity_fraction": "0.10",
            },
        ),
        "order": ("order_intent", {"source_node_id": "sizer", "order_kind": "market"}),
    }
    links = ["data>sma", "data>cross", "sma>cross", "cross>ai", "ai>sizer", "sizer>order"]
    raw = {
        "schema_version": 1,
        "id": workflow_id,
        "name": name,
        "execution_policy": policy,
        "nodes": [
            {"id": nid, "type": t, "config": c, "ui_position": {"x": 240 * i, "y": 120}}
            for i, (nid, (t, c)) in enumerate(nodes.items())
        ],
        "edges": [
            {"id": f"e{i}", "source": link.split(">")[0], "target": link.split(">")[1]}
            for i, link in enumerate(links)
        ],
    }
    return WorkflowGraph.model_validate(raw).model_dump(mode="json")


def _shape(graph: Json) -> Shape:
    """Everything that decides behavior: node configs by ID and the connections between them."""
    return (
        {n["id"]: {"type": n["type"], **n["config"]} for n in graph["nodes"]},
        {f"{e['source']}>{e['target']}" for e in graph["edges"]},
    )


def _changed(
    *,
    set_: dict[str, Json] | None = None,
    add: dict[str, Json] | None = None,
    drop: tuple[str, ...] = (),
    link: tuple[str, ...] = (),
    unlink: tuple[str, ...] = (),
) -> Shape:
    nodes, links = _shape(_workflow())
    for node_id, changes in (set_ or {}).items():
        nodes[node_id] = {**nodes[node_id], **changes}
    nodes.update(add or {})
    for node_id in drop:
        del nodes[node_id]
    return nodes, (links - set(unlink)) | set(link)


def _sentences(*sentences: str, left_out: tuple[str, ...] = (), vague: bool = False) -> str:
    """The reply of a model that says a wish in the reader's sentences."""
    return json.dumps({"vague": vague, "sentences": list(sentences), "left_out": list(left_out)}, ensure_ascii=False)


class ScriptedLLM:
    """Replays fixed replies and records every prompt it was given."""

    def __init__(self, *replies: str | Exception, intent: str = "edit_workflow") -> None:
        self.replies = list(replies)
        self.intent = intent
        self.prompts: list[Json] = []

    def has_any_provider(self) -> bool:
        return True

    def resolve_effective_model_ref(self, requested_model: str | None) -> str:
        return requested_model or "fake/scripted"

    async def evaluate_signal(self, **kwargs: object) -> object:
        raise NotImplementedError

    async def list_models(self, *, refresh: bool = False) -> list[str]:
        return ["fake/scripted"]

    async def close(self) -> None:
        return None

    async def complete_json(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        model: str | None = None,
        max_tokens: int = 1200,
    ) -> str:
        if "classify Korean/English" in system_prompt:
            return json.dumps({"intent": self.intent})
        self.prompts.append(json.loads(user_prompt))
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


@contextmanager
def _client(tmp_path: Path, llm: ScriptedLLM | None = None) -> Iterator[TestClient]:
    cfg = Settings(
        trading_mode=TradingMode.PAPER, database_path=tmp_path / "chat.db", llm_api_base_url=""
    )
    broker = _QuoteRecordingBroker()
    app = create_app(settings=cfg, broker=broker, llm=llm, start_scheduler=False)  # type: ignore[arg-type]
    with TestClient(app) as client:
        yield client
    assert broker.submitted_orders == []


def _say(client: TestClient, message: str, workflow: Json | None = None, **extra: Any) -> Json:
    locale = "ko" if any("가" <= ch <= "힣" for ch in message) else "en"
    resp = client.post(
        "/api/v1/copilot/turn",
        json={
            "message": message,
            "page": "/studio",
            "locale": locale,
            "active_workflow": workflow,
            **extra,
        },
    )
    assert resp.status_code == 200, resp.text
    body: Json = resp.json()
    return body


def _card(body: Json) -> Json:
    view: Json = body["surfaces"][2]["updateDataModel"]["value"]["view"]
    return view


def _act(client: TestClient, body: Json, name: str, workflow: Json | None = None) -> Json:
    resp = client.post(
        "/api/v1/copilot/action",
        json={
            "action": {
                "version": "1.0",
                "name": name,
                "surfaceId": body["surfaces"][0]["createSurface"]["surfaceId"],
                "sourceComponentId": "root",
                "timestamp": "2026-12-24T00:00:00Z",
                "context": {
                    "proposalId": body["proposal_id"],
                    "proposalSignature": body["proposal_signature"],
                },
            },
            "locale": "ko",
            "active_workflow": workflow,
        },
    )
    assert resp.status_code == 200, resp.text
    result: Json = resp.json()
    return result


def _assert_no_proposal(body: Json) -> None:
    assert body["proposal_id"] is None
    assert body["candidate_graph"] is None
    assert body["delete_target_id"] is None


# -- request suite: exact resulting graphs ---------------------------------------------------

GUARD_ON_AI = {"type": "position_guard", "source_node_id": "ai", "stop_loss_pct": "0.05"}
RSI_NODES: dict[str, Json] = {
    "rsi_14": {"type": "indicator", "source_node_id": "data", "indicator": "rsi", "period": 14},
    "rule_cond": {
        "type": "condition_filter",
        "left_node_id": "rsi_14",
        "operator": "lte",
        "threshold": "35",
        "emit_direction": "bullish",
        "else_direction": "neutral",
    },
    # The new rule joins before the AI review, so that the AI looks at the whole rule.
    "rule_gate": {
        "type": "logic_gate",
        "operator": "and",
        "bearish_policy": "primary_only",
        "source_node_ids": ["cross", "rule_cond"],
        "primary_node_id": "cross",
    },
}
RSI_LINKS = (
    "data>rsi_14", "rsi_14>rule_cond", "rule_cond>rule_gate", "cross>rule_gate", "rule_gate>ai",
)  # fmt: skip
STOP_AND_ALLOCATION = _changed(
    add={"pos_guard": GUARD_ON_AI},
    set_={"sizer": {"signal_node_id": "pos_guard", "equity_fraction": "0.20"}},
    link=("ai>pos_guard", "pos_guard>sizer"),
    unlink=("ai>sizer",),
)
RSI_AND_STOP = _changed(
    add={
        **RSI_NODES,
        "pos_guard": GUARD_ON_AI,
    },
    set_={"sizer": {"signal_node_id": "pos_guard"}, "ai": {"source_node_id": "rule_gate"}},
    link=(*RSI_LINKS, "ai>pos_guard", "pos_guard>sizer"),
    unlink=("ai>sizer", "cross>ai"),
)
WITHOUT_AI = _changed(
    drop=("ai",),
    set_={"sizer": {"signal_node_id": "cross"}},
    link=("cross>sizer",),
    unlink=("cross>ai", "ai>sizer"),
)

RULE_SUITE: list[tuple[str, Shape]] = [
    ("add 5% stop, set allocation to 20%", STOP_AND_ALLOCATION),
    ("손절 5% 추가하고 비중 20%로 바꿔줘", STOP_AND_ALLOCATION),
    ("비중을 20%로 바꾸고 -5% 손절 가드 붙여줘", STOP_AND_ALLOCATION),
    ("여기에 RSI 35 이하 조건 추가하고 손절 -5% 가드 붙여줘", RSI_AND_STOP),
    ("Add RSI <= 35 condition and -5% stop loss guard", RSI_AND_STOP),
    ("delete the AI node", WITHOUT_AI),
    ("remove the AI filter from this strategy", WITHOUT_AI),
    ("AI 노드 삭제해줘", WITHOUT_AI),
    ("이 전략에서 AI 노드 지워줘", WITHOUT_AI),
    ("비중을 12.5%로 바꿔줘", _changed(set_={"sizer": {"equity_fraction": "0.125"}})),
    ("Set allocation to 15%", _changed(set_={"sizer": {"equity_fraction": "0.15"}})),
    ("기간 5일로 바꿔줘", _changed(set_={"sma": {"period": 5}})),
    (
        "손절 5%와 익절 10% 추가해줘",
        _changed(
            add={"pos_guard": {**GUARD_ON_AI, "take_profit_pct": "0.10"}},
            set_={"sizer": {"signal_node_id": "pos_guard"}},
            link=("ai>pos_guard", "pos_guard>sizer"),
            unlink=("ai>sizer",),
        ),
    ),
]


@pytest.mark.parametrize(("message", "expected"), RULE_SUITE, ids=[m for m, _ in RULE_SUITE])
def test_rules_produce_exactly_the_requested_graph(
    tmp_path: Path, message: str, expected: Shape
) -> None:
    workflow = _workflow()
    with _client(tmp_path) as client:
        body = _say(client, message, workflow)
        assert body["intent"] == "edit_workflow"
        assert body["llm_used"] is False
        assert _shape(body["candidate_graph"]) == expected
        applied = _act(client, body, "apply_proposal", workflow)["applied_graph"]
    assert applied == body["candidate_graph"]
    validate_workflow_semantics(WorkflowGraph.model_validate(applied))


@pytest.mark.parametrize(
    "message",
    [
        "add RSI and Bollinger",
        "RSI와 볼린저 조건 추가해줘",
        "Add RSI <= 35 condition and Bollinger",
        "손절 5% 추가하고 스토캐스틱 조건도 넣어줘",
        "손절 5% 추가하지 말고 비중 20%로 바꿔줘",
        "don't add a 5% stop",
        "비중 5% 줄여줘",
        "비중을 20%로, 30%로 바꿔줘 아니 40%",
        "비중 150%로 바꿔줘",
        "손절 5% 추가하고 자동 주문으로 바꿔줘",
        "sma 노드 삭제해줘",
        "가드 삭제해줘",
        "AI 노드 추가해줘",
        "add 5% stop and remove",
    ],
)
def test_rules_refuse_the_whole_message_when_any_part_is_unclear(
    tmp_path: Path, message: str
) -> None:
    with _client(tmp_path) as client:
        body = _say(client, message, _workflow())
    _assert_no_proposal(body)
    assert body["intent"] == "edit_workflow"
    assert body["surfaces"] == []
    assert "아무것도 바꾸지 않았어요" in body["reply_text"] or "nothing was changed" in body["reply_text"]


@pytest.mark.parametrize(
    ("message", "name", "stop"),
    [
        ("이름을 단타로 바꾸고 손절 7%로 바꿔줘", "단타", "0.07"),
        ("rename it to Foo and add stop loss 7%", "Foo", "0.07"),
        ("손절 7% 추가하고 이름을 단타로 바꿔줘", "단타", "0.07"),
        ('rename it to "Foo and Bar", add stop loss 7%', "Foo and Bar", "0.07"),
        ("이름을 '손절 7% 전략'으로 바꿔줘", "손절 7% 전략", None),
        ("이름을 사과 전략으로 바꿔줘", "사과 전략", None),
        ("rename this strategy to Slow Trend", "Slow Trend", None),
    ],
)
def test_rename_applies_the_name_and_every_other_request(
    tmp_path: Path, message: str, name: str, stop: str | None
) -> None:
    with _client(tmp_path) as client:
        body = _say(client, message, _workflow())
    graph = body["candidate_graph"]
    assert graph["name"] == name
    guards = [n["config"]["stop_loss_pct"] for n in graph["nodes"] if n["type"] == "position_guard"]
    assert guards == ([stop] if stop else [])


@pytest.mark.parametrize(
    "message",
    [
        "이름을 단타로 하고 손절 7%로 바꿔줘",
        "이름을 단타 손절 7%로 바꿔줘",
        "이름을 단타 신호만 받기로 바꿔줘",
        "이름을 단타로 바꾸고 더 빨리 팔아줘",
        "rename it to Foo and lower the risk",
        "rename it to Foo with stop loss 7%",
        "rename it to Foo, sell faster",
        "rename it to Foo plus remove the AI node",
        "rename it to " + "x" * 200,
    ],
)
def test_rename_that_may_hold_another_request_is_refused(tmp_path: Path, message: str) -> None:
    with _client(tmp_path) as client:
        body = _say(client, message, _workflow())
    _assert_no_proposal(body)


def test_rules_only_tighten_the_policy(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        tightened = _say(client, "신호만 받기로 바꿔줘", _workflow())
        loosened = _say(client, "승인 모드로 바꿔줘", _workflow(policy="DRY_RUN"))
    assert tightened["candidate_graph"]["execution_policy"] == "DRY_RUN"
    _assert_no_proposal(loosened)


@pytest.mark.parametrize(
    ("message", "reads_all"),
    [
        ("엔비디아 200만원어치 RSI 과매도 전략 만들어줘", True),
        ("삼성전자 5일선 20일선 골든크로스 전략 만들어줘", True),
        ("Build an NVDA RSI oversold strategy", True),
        ("Create a Samsung Electronics SMA golden cross strategy", True),
        ("엔비디아 20일 고점 대비 5% 떨어지면 매수, 손절 7%, 익절 15% 전략 만들어줘", True),
        ("삼성전자 RSI 30 이하 매수, RSI 70 이상 매도, 손절 5% 전략 만들어줘", True),
        ("삼성전자 골든크로스 매수 데드크로스 매도 전략 만들어줘", True),
        ("Create an NVDA strategy buy when golden cross and sell when dead cross", True),
        ("삼성전자 RSI 30 이하 매도 전략 만들어줘", False),
        ("삼성전자 골든크로스 매도 전략 만들어줘", False),
        ("삼성전자 골든크로스 매도 전략", False),
        ("삼성전자 RSI 과매도 매도 전략 만들어줘", False),
        ("삼성전자 RSI 30 이하 청산 전략 만들어줘", False),
        ("삼성전자 골든크로스 매수, RSI 70 이상 매수 전략 만들어줘", False),
        ("삼성전자 골든크로스 매수 매도 전략 만들어줘", False),
        ("Build an NVDA golden cross sell strategy", False),
        ("Create an NVDA strategy sell when golden cross", False),
        # The rule compiler reads "Samsung SMA" as SM Entertainment and drops "70 이상".
        ("Create a Samsung SMA golden cross strategy", False),
        ("삼성전자 RSI 30 이하이면 매수하고 70 이상이면 매도하는 전략 만들어줘", True),
        ("엔비디아 RSI 과매도에 거래량 2배면 사는 전략 만들어줘", True),
        ("엔비디아 RSI 과매도에 외국인이 사면 사는 전략 만들어줘", False),
        ("Build an NVDA RSI oversold strategy with volume filter", False),
    ],
)
def test_rule_compiled_strategies_cover_the_whole_request_or_are_refused(
    tmp_path: Path, message: str, reads_all: bool
) -> None:
    with _client(tmp_path) as client:
        body = _say(client, message)
    assert body["intent"] == "create_strategy"
    assert (body["proposal_id"] is not None) is reads_all


@pytest.mark.parametrize(
    ("message", "parts"),
    [
        ("삼성전자 200일선 위에서 RSI 30 이하 또는 골든크로스 매수 전략 만들어줘", ["200일선 위에서 RSI 30 이하 또는 골든크로스 매수"]),
        ("삼성전자 RSI 30 이하 매수, 한 달 보유, 외국인이 팔면 매도 전략 만들어줘", ["한 달 보유", "외국인이 팔면 매도"]),
        ("삼성전자 무지개 뜨면 매수 전략 만들어줘", ["무지개 뜨면 매수"]),
    ],
)
def test_a_new_strategy_that_leaves_something_out_names_it_and_builds_nothing(
    tmp_path: Path, message: str, parts: list[str]
) -> None:
    with _client(tmp_path) as client:
        body = _say(client, message)
    _assert_no_proposal(body)
    assert [n["text"] for n in body["extras"]["not_understood"]] == parts


def _use_form(client: TestClient, body: Json, **form: str) -> Json:
    """Press the button of the strategy card with the values the card binds."""
    components = body["surfaces"][1]["updateComponents"]["components"]
    model = body["surfaces"][2]["updateDataModel"]["value"]
    model["form"].update(form)
    bindings = next(c for c in components if c["id"] == "actions")["props"]["contextBindings"]

    def bound(path: str) -> Any:
        _, group, key = path.split("/")
        return model[group][key]

    response = client.post(
        "/api/v1/copilot/action",
        json={
            "action": {
                "version": "1.0", "name": "preview_strategy_form", "surfaceId": "card",
                "sourceComponentId": "actions", "timestamp": "2026-12-24T00:00:00Z",
                "context": {name: bound(b["@path"]) for name, b in bindings.items()},
            },
            "locale": "ko",
        },
    )  # fmt: skip
    assert response.status_code == 200, response.text
    applied: Json = response.json()["applied_graph"]
    return applied


@pytest.mark.parametrize(
    "message",
    [
        "엔비디아 20일 고점 대비 5% 떨어지면 매수, 손절 7% 전략 만들어줘",
        "삼성전자 MACD 양전환하면 매수 전략 만들어줘",
        "삼성전자 골든크로스에 5%씩 분할 매수 전략 만들어줘",
        "삼성전자 RSI 30 이하 10주 매수, RSI 70 이상 매도 전략 만들어줘",
    ],
)
def test_the_strategy_card_returns_the_strategy_it_showed(tmp_path: Path, message: str) -> None:
    with _client(tmp_path) as client:
        body = _say(client, message)
        applied = _use_form(client, body)
    assert _shape(applied) == _shape(body["candidate_graph"])


def test_the_strategy_card_changes_only_the_entry_rsi_and_the_share(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        body = _say(client, "삼성전자 200일선 위에서 RSI 30 이하 매수, RSI 70 이상 매도 전략 만들어줘")
        applied = _use_form(client, body, threshold="25", equityFraction="0.10")
    nodes, links = _shape(body["candidate_graph"])
    nodes["dna_entry_cond_1"]["threshold"] = "25"
    nodes["dna_sizer"]["equity_fraction"] = "0.10"
    assert _shape(applied) == (nodes, links)


@pytest.mark.parametrize(
    "text", ["손절 5% 익절 10%", "익절 10% 손절 5%", "5% 손절 10% 익절", "10% 익절 5% 손절", "손절 -5%, 익절 +10%"]
)
def test_one_edit_sets_stop_and_target_in_any_order(tmp_path: Path, text: str) -> None:
    with _client(tmp_path) as client:
        body = _say(client, f"{text} 추가해줘", _workflow())
    guards = [n["config"] for n in body["candidate_graph"]["nodes"] if n["type"] == "position_guard"]
    assert [(g["stop_loss_pct"], g["take_profit_pct"]) for g in guards] == [("0.05", "0.10")]


# -- deleting --------------------------------------------------------------------------------


def _save(client: TestClient, *workflows: Json) -> None:
    """Writes to the store, because the API gives a second strategy of the same name a number."""
    store = cast(FastAPI, client.app).state.container.store
    assert client.portal is not None
    for workflow in workflows:
        graph = WorkflowGraph.model_validate(workflow)
        client.portal.call(
            partial(
                store.save_workflow,
                workflow_id=graph.id,
                name=graph.name,
                schema_version=graph.schema_version,
                graph_json=graph.model_dump_json(),
            )
        )


@pytest.mark.parametrize(
    ("message", "open_id", "target"),
    [
        ("삼성 RSI 전략 삭제해줘", None, "wf-b"),
        ("Delete the 삼성 RSI strategy", None, "wf-b"),
        ("wf-a 전략 삭제해줘", None, "wf-a"),
        ("이 전략 삭제해줘", "wf-a", "wf-a"),
        ("delete this strategy", "wf-a", "wf-a"),
        ("이 전략 삭제해줘", None, None),
        ("전략 하나 지워줘", None, None),
        ("카카오 전략 삭제해줘", "wf-a", None),
        ("삼성 RSI 모멘텀 전략 삭제해줘", None, None),
        ("쌍둥이 전략 삭제해줘", None, None),
        ("전략 전부 삭제해줘", "wf-a", None),
    ],
)
def test_rules_delete_only_an_unmistakable_target(
    tmp_path: Path, message: str, open_id: str | None, target: str | None
) -> None:
    saved = [
        _workflow("wf-a", "삼성"),
        _workflow("wf-b", "삼성 RSI"),
        _workflow("wf-c", "쌍둥이"),
        _workflow("wf-d", "쌍둥이"),
    ]
    with _client(tmp_path) as client:
        _save(client, *saved)
        body = _say(client, message, next((w for w in saved if w["id"] == open_id), None))
        assert body["intent"] == "delete_workflow"
        assert body["delete_target_id"] == target
        assert len(client.get("/api/v1/workflows").json()) == 4
        if target is None:
            _assert_no_proposal(body)
            assert "wf-c 전략 삭제해줘" in body["suggestions"]
        else:
            assert _act(client, body, "confirm_delete_workflow")["deleted_workflow_id"] == target


@pytest.mark.parametrize(
    ("message", "count"),
    [("삼성전자 100주 사", 100), ("buy 3 shares of AAPL", 3), ("1,000주 매수", 1000),
     ("삼성전자 주가 얼마야", None), ("2주문 넣어", None), ("삼성전자 사줘", None)],
)
def test_order_draft_reads_the_stated_share_count(message: str, count: int | None) -> None:
    assert _extract_share_count(message) == count


def test_patch_stores_integer_settings_as_integers() -> None:
    base = WorkflowGraph.model_validate(
        {"id": "g", "name": "g", "nodes": [
            {"id": "data", "type": "ohlcv_data", "config": {"symbol": {"exchange": "KRX", "ticker": "005930"}, "lookback": 40}},
            {"id": "sma", "type": "indicator", "config": {"source_node_id": "data", "indicator": "sma", "period": 5}},
            {"id": "cond", "type": "condition_filter", "config": {"left_node_id": "sma", "operator": "gt", "threshold": "1"}},
            {"id": "size", "type": "position_sizer", "config": {"signal_node_id": "cond", "equity_fraction": "0.05"}},
            {"id": "order", "type": "order_intent", "config": {"source_node_id": "size", "order_kind": "market"}},
        ], "edges": [
            {"id": "a", "source": "data", "target": "sma"}, {"id": "b", "source": "sma", "target": "cond"},
            {"id": "c", "source": "cond", "target": "size"}, {"id": "d", "source": "size", "target": "order"},
        ]}
    )
    preview = apply_workflow_patch(base, [UpdateNodeConfigOp(node_id="sma", changes={"period": "10"})])
    period = next(n for n in preview.candidate.nodes if n.id == "sma").config["period"]
    assert period == 10 and isinstance(period, int)
