"""Workflow editing by chat: scripted-model tool loop, rule parser, and delete targeting.

The model is scripted, so these tests prove what the server does with a model's calls. They do
not measure how well a real model reads a request.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.copilot.service import _extract_share_count
from app.copilot.workflow_agent import (
    MAX_REPAIRS,
    _missing_exits,
    _reject_disguised_indicator,
    _reject_split_buy_setting,
)
from app.domain.errors import WorkflowValidationError
from app.domain.models import TradingMode
from app.main import create_app
from app.workflow.models import ExecutionPolicy, WorkflowGraph
from app.workflow.patch_ops import (
    AddNodeOp,
    UpdateNodeConfigOp,
    apply_workflow_patch,
    build_workflow,
)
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


def _calls(*calls: tuple[str, Json]) -> str:
    return json.dumps(
        {"type": "tool_calls", "calls": [{"name": n, "arguments": a} for n, a in calls]}
    )


def _edit(*ops: Json) -> str:
    return _calls(("edit_workflow", {"ops": list(ops)}))


def _final(*requests: tuple[str, str], markdown: str = "정리했어요.") -> str:
    return json.dumps(
        {
            "type": "final",
            "markdown": markdown,
            "requests": [{"request": r, "status": s, "detail": ""} for r, s in requests],
        }
    )


class ScriptedLLM:
    """Replays fixed replies to the workflow loop and records every prompt it was given."""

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
    "rsi_cond": {
        "type": "condition_filter",
        "left_node_id": "rsi_14",
        "left_field": "value",
        "operator": "lte",
        "threshold": "35",
        "emit_direction": "bullish",
        "else_direction": "neutral",
    },
    "entry_and": {
        "type": "logic_gate",
        "operator": "and",
        "source_node_ids": ["ai", "rsi_cond"],
        "primary_node_id": "ai",
    },
}
RSI_LINKS = (
    "data>rsi_14", "rsi_14>rsi_cond", "rsi_cond>entry_and", "ai>entry_and",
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
        "pos_guard": {**GUARD_ON_AI, "source_node_id": "entry_and"},
    },
    set_={"sizer": {"signal_node_id": "pos_guard"}},
    link=(*RSI_LINKS, "entry_and>pos_guard", "pos_guard>sizer"),
    unlink=("ai>sizer",),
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
        "손절 5% 추가하고 거래량 2배 조건도 넣어줘",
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
        ("삼성전자 RSI 30 이하이면 매수하고 70 이상이면 매도하는 전략 만들어줘", False),
        ("엔비디아 RSI 과매도에 거래량 2배면 사는 전략 만들어줘", False),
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


# -- tool loop -------------------------------------------------------------------------------

ADD_RSI_AND_BOLLINGER = (
    {
        "op": "add_node",
        "node_id": "rsi",
        "node_type": "indicator",
        "config": {"source_node_id": "data", "indicator": "rsi", "period": 14},
    },
    {
        "op": "add_node",
        "node_id": "rsi_low",
        "node_type": "condition_filter",
        "config": {"left_node_id": "rsi", "operator": "lte", "threshold": 35},
    },
    {
        "op": "add_node",
        "node_id": "bb",
        "node_type": "indicator",
        "config": {"source_node_id": "data", "indicator": "bollinger_pct_b", "period": 20},
    },
    {
        "op": "add_node",
        "node_id": "bb_low",
        "node_type": "condition_filter",
        "config": {"left_node_id": "bb", "operator": "lte", "threshold": 0.2},
    },
    {
        "op": "add_node",
        "node_id": "entry",
        "node_type": "logic_gate",
        "config": {"source_node_ids": ["cross", "rsi_low", "bb_low"]},
        "connect_to": ["ai"],
    },
)


def test_model_adds_both_indicators_and_the_card_reports_each_request(tmp_path: Path) -> None:
    llm = ScriptedLLM(
        _calls(("list_node_types", {})),
        _edit(*ADD_RSI_AND_BOLLINGER),
        _final(("RSI 추가", "done"), ("볼린저 추가", "done")),
    )
    with _client(tmp_path, llm) as client:
        body = _say(client, "RSI와 볼린저 추가해줘", _workflow())
        nodes, links = _shape(body["candidate_graph"])
        assert nodes["entry"]["source_node_ids"] == ["cross", "rsi_low", "bb_low"]
        assert nodes["entry"]["primary_node_id"] == "cross"
        assert nodes["ai"]["source_node_id"] == "entry"
        # A decimal the model wrote as a JSON number arrives as an exact string (G.6).
        assert nodes["bb_low"]["threshold"] == "0.2"
        base_nodes, base_links = _shape(_workflow())
        assert {k: v for k, v in nodes.items() if k in base_nodes and k != "ai"} == {
            k: v for k, v in base_nodes.items() if k != "ai"
        }
        assert links == (base_links - {"cross>ai"}) | {
            "data>rsi", "rsi>rsi_low", "data>bb", "bb>bb_low",
            "cross>entry", "rsi_low>entry", "bb_low>entry", "entry>ai",
        }  # fmt: skip
        assert [(r["text"], r["done"]) for r in _card(body)["requests"]] == [
            ("RSI 추가", True),
            ("볼린저 추가", True),
        ]
        assert body["llm_used"] is True
        assert [t["tool"] for t in body["tool_calls"]] == ["list_node_types", "edit_workflow"]
        reloaded = client.get(f"/api/v1/copilot/threads/{body['thread_id']}").json()
        assert reloaded["messages"][1]["proposal_id"] == body["proposal_id"]
    catalog = llm.prompts[1]["observations"][0]["result"]["node_types"]
    assert {"inputs", "config_schema", "numeric_outputs"} <= catalog[0].keys()


def test_rejected_edit_is_repaired_from_structured_errors(tmp_path: Path) -> None:
    guard = {
        "op": "add_node",
        "node_id": "guard",
        "node_type": "position_guard",
        "config": {"source_node_id": "ai", "stop_loss_pct": 5},
        "connect_to": ["sizer"],
    }
    fixed = {**guard, "config": {"source_node_id": "ai", "stop_loss_pct": "0.05"}}
    allocation = {"op": "update_node_config", "node_id": "sizer", "changes": {"equity_fraction": "0.20"}}
    llm = ScriptedLLM(
        _edit(allocation, guard),
        _edit(allocation, fixed),
        _final(("add 5% stop", "done"), ("allocation 20%", "done")),
    )
    with _client(tmp_path, llm) as client:
        body = _say(client, "add 5% stop, set allocation to 20%", _workflow())
    error = llm.prompts[1]["observations"][0]["result"]["errors"][0]
    assert (error["op_index"], error["node_id"], error["field"]) == (1, "guard", "stop_loss_pct")
    nodes, _ = _shape(body["candidate_graph"])
    assert nodes["sizer"]["equity_fraction"] == "0.20"
    assert nodes["guard"]["stop_loss_pct"] == "0.05"


def test_no_card_after_three_failed_repairs(tmp_path: Path) -> None:
    good = {"op": "update_node_config", "node_id": "sizer", "changes": {"equity_fraction": "0.20"}}
    bad = {"op": "connect", "source": "data", "target": "sizer"}
    llm = ScriptedLLM(_edit(good), *[_edit(bad)] * (MAX_REPAIRS + 1), _final(("x", "done")))
    with _client(tmp_path, llm) as client:
        body = _say(client, "가격을 비중에 바로 연결해줘", _workflow())
    _assert_no_proposal(body)
    assert len(llm.replies) == 1, "the loop stops at the repair limit"
    assert "data" in _card(body)["reasons"][0]


@pytest.mark.parametrize(
    ("ops", "code"),
    [
        ((ADD_RSI_AND_BOLLINGER[0],), "node_has_no_effect"),
        (({"op": "set_policy", "execution_policy": "AUTO"},), "policy_escalation"),
        (
            ({"op": "update_node_config", "node_id": "sizer", "changes": {"equity_fraction": "0.10"}},),
            "no_change",
        ),
        (({"op": "explode", "node_id": "sizer"},), "invalid_arguments"),
        (({"op": "add_node", "node_id": "d", "node_type": "disclosure_replay"},), "unknown_node_type"),
    ],
)
def test_edits_that_would_mislead_the_user_are_rejected(
    tmp_path: Path, ops: tuple[Json, ...], code: str
) -> None:
    llm = ScriptedLLM(_edit(*ops), _final(("요청", "not_done")))
    with _client(tmp_path, llm) as client:
        body = _say(client, "바꿔줘", _workflow())
    assert llm.prompts[1]["observations"][0]["result"]["errors"][0]["code"] == code
    _assert_no_proposal(body)
    assert "바뀐 내용은 없어요" in body["reply_text"]


def test_model_cannot_claim_work_it_did_not_do(tmp_path: Path) -> None:
    good = {"op": "update_node_config", "node_id": "sizer", "changes": {"equity_fraction": "0.20"}}
    llm = ScriptedLLM(
        _final(("비중 20%", "done")),
        _edit(good),
        json.dumps({"type": "final", "markdown": "끝"}),
        _final(("비중 20%", "done"), ("텔레그램 알림", "not_done")),
    )
    with _client(tmp_path, llm) as client:
        body = _say(client, "비중 20%로 하고 텔레그램 알림도 켜줘", _workflow())
    assert "Nothing was changed" in llm.prompts[1]["observations"][-1]["error"]
    assert "`requests` is empty" in llm.prompts[3]["observations"][-1]["error"]
    assert [r["done"] for r in _card(body)["requests"]] == [True, False]
    assert "**[안 됨]** 텔레그램 알림" in body["reply_text"]


def test_model_asks_instead_of_guessing(tmp_path: Path) -> None:
    llm = ScriptedLLM(
        json.dumps({"type": "ask", "question": "어느 지표의 기간인가요?", "options": ["sma", "rsi"]})
    )
    with _client(tmp_path, llm) as client:
        body = _say(client, "기간 좀 바꿔줘", _workflow())
    _assert_no_proposal(body)
    assert body["reply_text"] == "어느 지표의 기간인가요?"
    assert body["suggestions"] == ["sma", "rsi"]


@pytest.mark.parametrize("error", [RuntimeError("down"), TimeoutError()])
def test_rules_take_over_when_the_model_never_answers(tmp_path: Path, error: Exception) -> None:
    with _client(tmp_path, ScriptedLLM(error)) as client:
        understood = _say(client, "비중을 15%로 바꿔줘", _workflow())
    assert _shape(understood["candidate_graph"]) == _changed(set_={"sizer": {"equity_fraction": "0.15"}})


def test_model_failing_midway_proposes_nothing(tmp_path: Path) -> None:
    good = {"op": "update_node_config", "node_id": "sizer", "changes": {"equity_fraction": "0.20"}}
    with _client(tmp_path, ScriptedLLM(_edit(good), RuntimeError("down"))) as client:
        body = _say(client, "비중 20%로 하고 손절도 넣어줘", _workflow())
    _assert_no_proposal(body)


def test_model_creates_a_connected_workflow_that_never_starts_on_auto(tmp_path: Path) -> None:
    nodes = [
        {"node_id": n["id"], "node_type": n["type"], "config": n["config"]}
        for n in _workflow()["nodes"]
    ]
    auto = {"name": "새 전략", "execution_policy": "AUTO", "nodes": nodes}
    llm = ScriptedLLM(
        _calls(("create_workflow", auto)),
        _calls(("create_workflow", {"name": "주문 없음", "nodes": nodes[:3]})),
        _calls(("create_workflow", {"name": "새 전략", "nodes": nodes})),
        _final(("새 전략", "done")),
        intent="create_strategy",
    )
    with _client(tmp_path, llm) as client:
        body = _say(client, "삼성전자 20일선 위에서 사는 전략 만들어줘")
        applied = _act(client, body, "apply_proposal")["applied_graph"]
        saved = client.post("/api/v1/workflows?expected_revision=0", json=applied)
        assert saved.status_code == 201
    first, second = (o["result"]["errors"] for o in llm.prompts[2]["observations"][::2])
    assert first[0]["field"] == "execution_policy"
    assert {e["code"] for e in second} == {"node_has_no_effect"}
    assert body["intent"] == "create_strategy"
    assert _shape(applied) == _shape(_workflow())
    assert applied["execution_policy"] == "APPROVAL_REQUIRED"
    assert applied["id"] != "wf-main"


def test_saved_workflow_can_be_edited_when_none_is_open(tmp_path: Path) -> None:
    op = {"op": "update_node_config", "node_id": "sizer", "changes": {"equity_fraction": "0.20"}}
    llm = ScriptedLLM(
        _edit(op),
        _calls(("edit_workflow", {"workflow_id": "wf-main", "ops": [op]})),
        _final(("비중 20%", "done")),
    )
    with _client(tmp_path, llm) as client:
        client.post("/api/v1/workflows", json=_workflow())
        body = _say(client, "삼성 추세 비중 20%로 바꿔줘", page="/")
        applied = _act(client, body, "apply_proposal")["applied_graph"]
        assert client.get("/api/v1/workflows/wf-main").json() == _workflow(), "only the user saves"
    assert _shape(applied) == _changed(set_={"sizer": {"equity_fraction": "0.20"}})


# -- deleting --------------------------------------------------------------------------------


def _save(client: TestClient, *workflows: Json) -> None:
    for workflow in workflows:
        assert client.post("/api/v1/workflows", json=workflow).status_code == 201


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


def test_model_delete_needs_an_exact_unambiguous_id(tmp_path: Path) -> None:
    llm = ScriptedLLM(
        _calls(("propose_delete_workflow", {"workflow_id": "쌍둥이"})),
        _calls(("propose_delete_workflow", {"workflow_id": "wf-c"})),
        json.dumps({"type": "ask", "question": "둘 중 어느 것인가요?", "options": ["wf-c", "wf-d"]}),
        intent="delete_workflow",
    )
    with _client(tmp_path, llm) as client:
        _save(client, _workflow("wf-c", "쌍둥이"), _workflow("wf-d", "쌍둥이"))
        body = _say(client, "쌍둥이 전략 삭제해줘")
        assert len(client.get("/api/v1/workflows").json()) == 2
    codes = [o["result"]["errors"][0]["code"] for o in llm.prompts[2]["observations"]]
    assert codes == ["unknown_workflow", "ambiguous_target"]
    _assert_no_proposal(body)


def test_one_turn_proposes_one_kind_of_change(tmp_path: Path) -> None:
    edit = {"op": "update_node_config", "node_id": "sizer", "changes": {"equity_fraction": "0.20"}}
    llm = ScriptedLLM(
        _edit(edit),
        _calls(("propose_delete_workflow", {"workflow_id": "wf-old"})),
        _final(("비중 20%", "done"), ("옛 전략 삭제", "not_done")),
    )
    with _client(tmp_path, llm) as client:
        _save(client, _workflow("wf-old", "옛 전략"))
        body = _say(client, "비중 20%로 바꾸고 옛 전략은 삭제해줘", _workflow())
    assert body["delete_target_id"] is None
    assert _shape(body["candidate_graph"]) == _changed(set_={"sizer": {"equity_fraction": "0.20"}})
    assert [r["done"] for r in _card(body)["requests"]] == [True, False]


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


@pytest.mark.parametrize(
    ("message", "missing"),
    [("손절 5% 추가해줘", ["stop_loss_pct"]), ("add take profit 15% and a trailing stop 8%",
     ["take_profit_pct", "trailing_stop_pct"]), ("손절 가드 삭제해줘", []), ("비중 10%", [])],
)
def test_a_requested_exit_needs_a_position_guard(message: str, missing: list[str]) -> None:
    unguarded = build_workflow(
        [
            AddNodeOp(node_id="data", node_type="ohlcv_data", config={"symbol": {"exchange": "KRX", "ticker": "005930"}, "lookback": 40}),
            AddNodeOp(node_id="sma", node_type="indicator", config={"source_node_id": "data", "indicator": "sma", "period": 5}),
            AddNodeOp(node_id="cond", node_type="condition_filter", config={"left_node_id": "sma", "operator": "gt", "threshold": "1"}),
            AddNodeOp(node_id="size", node_type="position_sizer", config={"signal_node_id": "cond", "equity_fraction": "0.05"}),
            AddNodeOp(node_id="order", node_type="order_intent", config={"source_node_id": "size", "order_kind": "market"}),
        ],
        workflow_id="g", name="g", description="", execution_policy=ExecutionPolicy.APPROVAL_REQUIRED,
    )
    assert _missing_exits(message, unguarded) == missing
    with pytest.raises(WorkflowValidationError) as rejected:
        ops = [UpdateNodeConfigOp(node_id="size", changes={"min_drop_from_avg_cost_pct": "0.05"})]
        _reject_split_buy_setting(ops, apply_workflow_patch(unguarded, list(ops)).candidate)
    assert rejected.value.issues[0].code == "split_buy_setting_is_not_a_stop"


def test_a_substitute_labelled_as_an_unsupported_indicator_is_rejected() -> None:
    ops = [AddNodeOp(node_id="stoch_k", node_type="indicator", config={"source_node_id": "data", "indicator": "momentum_pct", "period": 14})]
    with pytest.raises(WorkflowValidationError) as rejected:
        _reject_disguised_indicator(ops)
    assert rejected.value.issues[0].code == "unsupported_indicator"
    _reject_disguised_indicator([AddNodeOp(node_id="rsi", node_type="indicator", config={"source_node_id": "data", "indicator": "rsi", "period": 14})])
