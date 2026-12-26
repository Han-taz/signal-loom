"""Declared input ports, strict save validation, and atomic patch semantics."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from hypothesis import given, settings
from hypothesis import strategies as st
from pydantic import TypeAdapter

from app.config import Settings
from app.copilot.settle import EditRequest
from app.db.store import StateStore
from app.domain.errors import WorkflowIssue, WorkflowValidationError
from app.domain.models import TradingMode
from app.main import create_app
from app.shadow.service import _build_starter_samsung_workflows
from app.workflow.compiler import compile_strategy_spec
from app.workflow.dna_parser import DEFAULT_PRESET_SUGGESTIONS, parse_korean_rule_fallback
from app.workflow.models import WorkflowGraph
from app.workflow.patch_ops import WorkflowPatchOp, apply_workflow_patch, compute_workflow_diff
from app.workflow.registry import NODE_REGISTRY
from app.workflow.semantic_validator import validate_workflow_semantics
from tests.test_a2ui_copilot import _QuoteRecordingBroker

# Every graph the Studio can load on its own: presets, techniques, and recipes from frontend/src/lib.
SHIPPED: dict[str, Any] = json.loads(
    (Path(__file__).parent / "fixtures" / "shipped_studio_graphs.json").read_text(encoding="utf-8")
)
# Shared with frontend/src/lib/workflow-editor.test.ts, so the Studio and chat decide alike.
GATE_REMOVALS: dict[str, Any] = json.loads(
    (Path(__file__).parent / "fixtures" / "gate_removal_cases.json").read_text(encoding="utf-8")
)
PATCH_OPS: TypeAdapter[list[WorkflowPatchOp]] = TypeAdapter(list[WorkflowPatchOp])
DATA = {"symbol": {"exchange": "KRX", "ticker": "005930"}, "lookback": 40}


def _node(node_id: str, node_type: str, **config: Any) -> dict[str, Any]:
    return {"id": node_id, "type": node_type, "config": config}


def _graph(nodes: list[dict[str, Any]], links: list[str]) -> WorkflowGraph:
    edges = [
        {"id": f"e{i}", "source": link.split(">")[0], "target": link.split(">")[1]}
        for i, link in enumerate(links)
    ]
    return WorkflowGraph.model_validate(
        {
            "id": "wf",
            "name": "전략",
            "execution_policy": "APPROVAL_REQUIRED",
            "nodes": nodes,
            "edges": edges,
        }
    )


def _rsi_graph() -> WorkflowGraph:
    return _graph(
        [
            _node("data", "ohlcv_data", **DATA),
            _node("rsi", "indicator", source_node_id="data", indicator="rsi", period=14),
            _node("cond", "condition_filter", left_node_id="rsi", operator="lte", threshold="35"),
            _node("sizer", "position_sizer", signal_node_id="cond", equity_fraction="0.10"),
            _node("order", "order_intent", source_node_id="sizer"),
        ],
        ["data>rsi", "rsi>cond", "cond>sizer", "sizer>order"],
    )


def _gated_graph() -> WorkflowGraph:
    """data feeds RSI and MACD conditions, joined by a gate, then a guard and the sizer."""
    return _graph(
        [
            _node("data", "ohlcv_data", **DATA),
            _node("rsi", "indicator", source_node_id="data", indicator="rsi", period=14),
            _node("macd", "indicator", source_node_id="data", indicator="macd_hist", period=12),
            _node("rsi_ok", "condition_filter", left_node_id="rsi", operator="lte", threshold="35"),
            _node("macd_ok", "condition_filter", left_node_id="macd", operator="gt", threshold="0"),
            _node(
                "gate",
                "logic_gate",
                source_node_ids=["rsi_ok", "macd_ok"],
                primary_node_id="rsi_ok",
            ),
            _node("guard", "position_guard", source_node_id="gate", stop_loss_pct="0.05"),
            _node("sizer", "position_sizer", signal_node_id="guard", equity_fraction="0.10"),
            _node("order", "order_intent", source_node_id="sizer"),
        ],
        [
            "data>rsi",
            "data>macd",
            "rsi>rsi_ok",
            "macd>macd_ok",
            "rsi_ok>gate",
            "macd_ok>gate",
            "gate>guard",
            "guard>sizer",
            "sizer>order",
        ],
    )


def _patch(graph: WorkflowGraph, *ops: dict[str, Any]) -> WorkflowGraph:
    return apply_workflow_patch(graph, PATCH_OPS.validate_python(list(ops))).candidate


def _issues(graph: WorkflowGraph, *ops: dict[str, Any]) -> tuple[WorkflowIssue, ...]:
    before = graph.model_dump_json()
    with pytest.raises(WorkflowValidationError) as exc:
        _patch(graph, *ops)
    assert graph.model_dump_json() == before
    assert exc.value.issues, "every rejection carries structured issues"
    assert all(i.message_ko and i.message_en and i.code for i in exc.value.issues)
    return exc.value.issues


def _links(graph: WorkflowGraph) -> set[str]:
    return {f"{e.source}>{e.target}" for e in graph.edges}


def _config(graph: WorkflowGraph, node_id: str) -> dict[str, Any]:
    return graph.node_map()[node_id].config


# -- shipped graphs --------------------------------------------------------------------------


@pytest.mark.parametrize("key", SHIPPED)
def test_every_shipped_studio_graph_passes_strict_validation(key: str) -> None:
    validate_workflow_semantics(WorkflowGraph.model_validate(SHIPPED[key]))


def test_backend_starters_and_compiled_presets_pass_strict_validation() -> None:
    graphs = list(_build_starter_samsung_workflows())
    prompts = [
        *(item.prompt for item in DEFAULT_PRESET_SUGGESTIONS),
        "NVDA RSI 30 이하 매수, RSI 70 이상 매도, S&P500 200일선 위, 손절 5%, 익절 10%, AI 검토",
        "삼성전자 5일선이 20일선 골든크로스",
        "삼성전자 볼린저 하단",
    ]
    for prompt in prompts:
        spec = parse_korean_rule_fallback(prompt)
        assert spec is not None, prompt
        graphs.append(compile_strategy_spec(spec))
    for graph in graphs:
        validate_workflow_semantics(graph)


# -- strict validation -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("nodes", "links", "node_id", "field", "code"),
    [
        ([_node("order", "order_intent")], [], "order", "source_node_id", "missing_input"),
        (
            [
                _node("data", "ohlcv_data", **DATA),
                _node("sizer", "position_sizer", equity_fraction="0.1"),
            ],
            ["data>sizer"],
            "sizer",
            "signal_node_id",
            "wrong_source_type",
        ),
        (
            [
                _node("data", "ohlcv_data", **DATA),
                _node("a", "indicator", source_node_id="data", indicator="rsi", period=14),
                _node("b", "indicator", source_node_id="a", indicator="sma", period=5),
            ],
            ["data>a", "a>b"],
            "b",
            "source_node_id",
            "wrong_source_type",
        ),
        (
            [
                _node("data", "ohlcv_data", **DATA),
                _node("cond", "condition_filter", left_node_id="data", operator="gt", threshold="1"),
            ],
            ["data>cond"],
            "cond",
            "left_field",
            "unknown_output_field",
        ),
        (
            [
                _node("data", "ohlcv_data", **DATA),
                _node("rebalance", "rebalance_allocator", target_weights={"KRX:005930": "0.5"}),
            ],
            ["data>rebalance"],
            "rebalance",
            None,
            "unbound_edge",
        ),
    ],
)
def test_graphs_that_cannot_trade_are_rejected(
    nodes: list[dict[str, Any]], links: list[str], node_id: str, field: str | None, code: str
) -> None:
    with pytest.raises(WorkflowValidationError) as exc:
        validate_workflow_semantics(_graph(nodes, links))
    assert (node_id, field, code) in {(i.node_id, i.field, i.code) for i in exc.value.issues}


def test_gate_edge_that_its_config_ignores_is_rejected() -> None:
    graph = _gated_graph()
    extra = graph.model_copy(
        update={"edges": (*graph.edges, graph.edges[2].model_copy(update={"id": "x", "target": "gate"}))}
    )
    with pytest.raises(WorkflowValidationError) as exc:
        validate_workflow_semantics(extra)
    assert [i.code for i in exc.value.issues] == ["unbound_edge"]


def test_node_types_serve_ports_and_labels(tmp_path: Path) -> None:
    cfg = Settings(trading_mode=TradingMode.PAPER, database_path=tmp_path / "t.db", llm_api_base_url="")
    with TestClient(create_app(settings=cfg, broker=_QuoteRecordingBroker(), start_scheduler=False)) as client:
        by_type = {d["type"]: d for d in client.get("/api/v1/workflows/node-types").json()}
    assert by_type.keys() == NODE_REGISTRY.keys()
    assert all(d["label_ko"] and d["label_en"] for d in by_type.values())
    assert by_type["condition_filter"]["inputs"] == [
        {
            "port": "left_node_id",
            "accepts": ["ohlcv_data", "indicator", "ai_signal"],
            "required": True,
            "many": False,
        },
        {
            "port": "right_node_id",
            "accepts": ["ohlcv_data", "indicator", "ai_signal"],
            "required": False,
            "many": False,
        },
    ]
    assert by_type["logic_gate"]["inputs"][0]["many"] is True
    for node_type, node_cls in NODE_REGISTRY.items():
        for port in by_type[node_type]["inputs"]:
            assert port["port"] in node_cls.config_model.model_fields
            assert set(port["accepts"]) <= NODE_REGISTRY.keys()


async def test_incomplete_workflow_saved_earlier_still_loads_and_can_be_repaired(tmp_path: Path) -> None:
    lone = _graph([_node("order", "order_intent")], [])
    db_path = tmp_path / "legacy.db"
    store = StateStore(db_path)
    await store.open()
    await store.save_workflow(
        workflow_id=lone.id, name=lone.name, schema_version=1, graph_json=lone.model_dump_json()
    )
    await store.close()
    cfg = Settings(trading_mode=TradingMode.PAPER, database_path=db_path, llm_api_base_url="")
    with TestClient(create_app(settings=cfg, broker=_QuoteRecordingBroker(), start_scheduler=False)) as client:
        assert client.get("/api/v1/workflows/wf").json()["nodes"][0]["id"] == "order"
        assert len(client.get("/api/v1/workflows").json()) == 1
        rejected = client.post("/api/v1/workflows", json=lone.model_dump(mode="json"))
        assert rejected.status_code == 422
        body = rejected.json()
        assert body["errors"][0]["code"] == "missing_input"
        assert body["errors"][0]["node_id"] == "order"
        assert all(isinstance(reason, str) for reason in body["detail"])
        repaired = client.post(
            "/api/v1/workflows/validate-patch",
            json={
                "graph": lone.model_dump(mode="json"),
                "operations": [
                    {
                        "op": "add_node",
                        "node_id": "weights",
                        "node_type": "rebalance_allocator",
                        "config": {"target_weights": {"KRX:005930": "0.5"}},
                    },
                    {"op": "connect", "source": "weights", "target": "order"},
                ],
            },
        )
        assert repaired.status_code == 200


# -- connecting ------------------------------------------------------------------------------


def test_connect_writes_reference_and_edge_together_and_replaces_the_old_ones() -> None:
    graph = _patch(
        _rsi_graph(),
        {
            "op": "add_node",
            "node_id": "sma",
            "node_type": "indicator",
            "config": {"source_node_id": "data", "indicator": "sma", "period": 20},
        },
        {"op": "connect", "source": "sma", "target": "cond", "port": "right_node_id"},
        {"op": "connect", "source": "data", "target": "cond", "port": "left_node_id"},
    )
    cond = _config(graph, "cond")
    assert (cond["left_node_id"], cond["left_field"]) == ("data", "latest_close")
    assert cond["right_node_id"] == "sma"
    assert "threshold" not in cond
    assert _links(graph) == {
        "data>rsi", "data>sma", "data>cond", "sma>cond", "cond>sizer", "sizer>order",
    }


def test_changing_a_reference_or_threshold_keeps_edges_in_sync() -> None:
    base = _patch(
        _rsi_graph(),
        {
            "op": "add_node",
            "node_id": "sma",
            "node_type": "indicator",
            "config": {"source_node_id": "data", "indicator": "sma", "period": 20},
        },
        {"op": "update_node_config", "node_id": "cond", "changes": {"right_node_id": "sma"}},
    )
    assert "sma>cond" in _links(base)
    assert "threshold" not in _config(base, "cond")
    back = _patch(base, {"op": "update_node_config", "node_id": "cond", "changes": {"threshold": "30"}})
    assert "sma>cond" not in _links(back)
    assert "right_node_id" not in _config(back, "cond")


def test_inserting_into_the_chain_moves_the_consumer() -> None:
    base = _rsi_graph()
    graph = _patch(
        base,
        {
            "op": "add_node",
            "node_id": "guard",
            "node_type": "position_guard",
            "config": {"source_node_id": "cond", "stop_loss_pct": "0.05"},
            "connect_to": ["sizer"],
        },
    )
    assert _links(graph) == {"data>rsi", "rsi>cond", "cond>guard", "guard>sizer", "sizer>order"}
    assert _config(graph, "sizer")["signal_node_id"] == "guard"
    assert graph.nodes[:3] == base.nodes[:3]


def test_older_edge_operations_keep_their_request_shape_and_stay_consistent() -> None:
    graph = _patch(
        _gated_graph(),
        {"op": "rewire_input", "target_node_id": "sizer", "input_field": "signal_node_id",
         "new_source_id": "gate", "remove_previous_edge": True},
        {"op": "remove_node", "node_id": "guard"},
        {"op": "remove_edge", "source": "macd_ok", "target": "gate"},
        {"op": "add_edge", "source": "macd_ok", "target": "gate"},
    )
    assert _config(graph, "gate")["source_node_ids"] == ["rsi_ok", "macd_ok"]
    assert "gate>sizer" in _links(graph)


@pytest.mark.parametrize(
    ("op", "field", "code"),
    [
        ({"op": "connect", "source": "data", "target": "sizer"}, None, "wrong_source_type"),
        (
            {"op": "connect", "source": "data", "target": "sizer", "port": "signal_node_id"},
            "signal_node_id",
            "wrong_source_type",
        ),
        ({"op": "connect", "source": "data", "target": "cond"}, "port", "ambiguous_port"),
        ({"op": "connect", "source": "cond", "target": "sizer", "port": "nope"}, "nope", "unknown_port"),
        ({"op": "connect", "source": "ghost", "target": "sizer"}, "source", "unknown_node"),
        ({"op": "disconnect", "target": "sizer", "source": "cond"}, "signal_node_id", "missing_input"),
        ({"op": "disconnect", "target": "sizer", "source": "rsi"}, None, "not_connected"),
        (
            {"op": "update_node_config", "node_id": "sizer", "changes": {"equity_fraction": "1.5"}},
            "equity_fraction",
            "invalid_value",
        ),
        (
            {"op": "update_node_config", "node_id": "sizer", "changes": {"equity_fraction": 0.2}},
            "equity_fraction",
            "float_not_allowed",
        ),
        (
            {"op": "update_node_config", "node_id": "sizer", "changes": {"stop_loss": "0.05"}},
            "stop_loss",
            "unknown_field",
        ),
        ({"op": "add_node", "node_id": "x", "node_type": "magic"}, "type", "unknown_node_type"),
        ({"op": "remove_node", "node_id": "ghost"}, "node_id", "unknown_node"),
        ({"op": "set_policy", "execution_policy": "AUTO"}, "execution_policy", "policy_escalation"),
    ],
)
def test_one_bad_operation_rejects_the_whole_batch_and_names_it(
    op: dict[str, Any], field: str | None, code: str
) -> None:
    valid = {"op": "update_node_config", "node_id": "rsi", "changes": {"period": 7}}
    issues = _issues(_rsi_graph(), valid, op)
    assert (1, field, code) in {(i.op_index, i.field, i.code) for i in issues}


def test_cycle_is_rejected_with_a_structured_issue() -> None:
    issues = _issues(
        _gated_graph(),
        {"op": "connect", "source": "guard", "target": "gate"},
    )
    assert [i.code for i in issues] == ["cycle"]


# -- removing --------------------------------------------------------------------------------


def test_removing_a_signal_node_reconnects_its_consumer() -> None:
    graph = _patch(_gated_graph(), {"op": "remove_node", "node_id": "guard"})
    assert _config(graph, "sizer")["signal_node_id"] == "gate"
    assert "gate>sizer" in _links(graph)


@pytest.mark.parametrize("removed", ["rsi", "rsi_ok"])
def test_removing_one_gate_input_collapses_the_gate(removed: str) -> None:
    graph = _patch(_gated_graph(), {"op": "remove_node", "node_id": removed})
    assert "gate" not in graph.node_map()
    assert "rsi_ok" not in graph.node_map()
    assert _config(graph, "guard")["source_node_id"] == "macd_ok"
    assert {"macd_ok>guard", "guard>sizer", "sizer>order"} <= _links(graph)


def test_removed_input_refilled_later_in_the_batch_keeps_its_consumer() -> None:
    graph = _patch(
        _gated_graph(),
        {"op": "remove_node", "node_id": "rsi"},
        {
            "op": "add_node",
            "node_id": "mom",
            "node_type": "indicator",
            "config": {"source_node_id": "data", "indicator": "momentum_pct", "period": 5},
        },
        {"op": "connect", "source": "mom", "target": "rsi_ok", "port": "left_node_id"},
    )
    assert _config(graph, "gate")["source_node_ids"] == ["rsi_ok", "macd_ok"]
    assert _config(graph, "rsi_ok")["left_node_id"] == "mom"


def test_removal_that_would_stop_orders_is_rejected_unless_the_order_path_goes_too() -> None:
    graph = _rsi_graph()
    for removed in ("data", "rsi", "cond", "sizer"):
        issues = _issues(graph, {"op": "remove_node", "node_id": removed})
        assert [i.code for i in issues] == ["removal_breaks_orders"]
    for order in (("cond", "sizer", "order"), ("order", "sizer", "cond")):
        left = _patch(graph, *({"op": "remove_node", "node_id": n} for n in order))
        assert set(left.node_map()) == {"data", "rsi"}


def test_removing_a_gate_with_two_live_inputs_asks_which_one_to_keep() -> None:
    issues = _issues(_gated_graph(), {"op": "remove_node", "node_id": "gate"})
    assert [i.code for i in issues] == ["ambiguous_bypass"]
    graph = _patch(
        _gated_graph(),
        {"op": "remove_node", "node_id": "gate"},
        {"op": "remove_node", "node_id": "rsi_ok"},
    )
    assert _config(graph, "guard")["source_node_id"] == "macd_ok"


def _gate_case_graph(overrides: dict[str, Any]) -> WorkflowGraph:
    nodes = [
        _node(node_id, node_type, **config)
        for node_id, (node_type, base) in GATE_REMOVALS["nodes"].items()
        for config in [{**base, **overrides.get(node_id, {})}]
    ]
    links = dict.fromkeys(
        f"{source}>{node['id']}"
        for node in nodes
        for port in NODE_REGISTRY[node["type"]].inputs
        for source in (
            node["config"][port.port] if port.many else [node["config"].get(port.port)]
        )
        if source
    )
    graph = _graph(nodes, list(links))
    validate_workflow_semantics(graph)
    return graph


@pytest.mark.parametrize("case", GATE_REMOVALS["cases"], ids=[c["name"] for c in GATE_REMOVALS["cases"]])
def test_removal_around_a_gate_never_changes_what_is_traded(case: dict[str, Any]) -> None:
    graph = _gate_case_graph(case["set"])
    ops = [{"op": "remove_node", "node_id": node_id} for node_id in case["remove"]]
    if case["signal"] is None:
        assert [i.code for i in _issues(graph, *ops)] == ["removal_changes_strategy"]
        return
    left = _patch(graph, *ops)
    assert _config(left, "sizer")["signal_node_id"] == case["signal"]
    if "main" in case:
        assert _config(left, "gate")["primary_node_id"] == case["main"]


def test_removing_the_entry_of_a_compiled_strategy_never_buys_its_market_filter() -> None:
    spec = parse_korean_rule_fallback("NVDA RSI 30 이하 매수, S&P500 200일선 위")
    assert spec is not None
    graph = compile_strategy_spec(spec)
    request = EditRequest("RSI 삭제해줘", graph)
    (refused,) = request.settle().refused
    assert request.steps == [] and "사는 조건이 이것뿐이라" in refused.reason
    assert refused.answers == ("사는 조건을 RSI(14)가 25 이하일 때로 바꿔줘",)


def test_replacing_the_entry_in_one_batch_keeps_the_filter_a_filter() -> None:
    graph = _gate_case_graph(
        {"gate": {"source_node_ids": ["rsi_ok", "market_ok"], "bearish_policy": "primary_only"}}
    )
    left = _patch(
        graph,
        {"op": "remove_node", "node_id": "rsi_ok"},
        {"op": "connect", "source": "macd_ok", "target": "gate"},
    )
    assert _config(left, "gate")["source_node_ids"] == ["market_ok", "macd_ok"]
    assert _config(left, "gate")["primary_node_id"] == "macd_ok"
    issues = _issues(
        graph,
        {"op": "update_node_config", "node_id": "gate", "changes": {"primary_node_id": "market_ok"}},
        {"op": "remove_node", "node_id": "rsi_ok"},
    )
    assert [i.code for i in issues] == ["removal_changes_strategy"]


# -- describing changes ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("before", "after", "shown"),
    [
        (
            {"KRX:005930": "0.20", "KRX:000660": "0.20", "KRX:035420": "0.10", "KRX:035720": "0.10"},
            {"KRX:005930": "0.20", "KRX:000660": "0.20", "KRX:035420": "0.10", "KRX:035720": "0.30"},
            ["target_weights.KRX:035720: 0.10 → 0.30"],
        ),
        (
            {"KRX:005930": "0.2", "KRX:000660": "0.3"},
            {"KRX:005930": "0.2", "NASDAQ:NVDA": "0.3"},
            ["target_weights.KRX:000660: 0.3 → -", "target_weights.NASDAQ:NVDA: - → 0.3"],
        ),
    ],
)
def test_card_shows_each_changed_weight(before: Any, after: Any, shown: list[str]) -> None:
    def portfolio(weights: Any) -> WorkflowGraph:
        return _graph([_node("mix", "rebalance_allocator", target_weights=weights)], [])

    diff = compute_workflow_diff(portfolio(before), portfolio(after))
    for summary in (diff.summary_ko, diff.summary_en):
        assert len(summary) == 1
        assert all(item in summary[0] for item in shown)
        assert "KRX:005930" not in summary[0]


_SCALAR = st.one_of(st.none(), st.booleans(), st.integers(), st.text(max_size=80), st.sampled_from(["-", "5", "a" * 60]))
_SETTING = st.recursive(
    _SCALAR, lambda inner: st.lists(inner, max_size=4) | st.dictionaries(st.text(max_size=5), inner, max_size=4)
)


@settings(max_examples=500, deadline=None)
@given(before=_SETTING, after=_SETTING)
def test_card_text_never_hides_a_change(before: Any, after: Any) -> None:
    def ai(value: Any) -> WorkflowGraph:
        return _graph([_node("ai", "ai_signal", prompt=value)], [])

    diff = compute_workflow_diff(ai(before), ai(after))
    if not diff.modified_nodes:
        assert diff.summary_en == []
        return
    line = diff.summary_en[0].removeprefix("~ Update node: ai (").removesuffix(")")
    assert line
    if not isinstance(before, dict | list) and not isinstance(after, dict | list):
        old, new = line.removeprefix("prompt: ").split(" → ", 1)
        assert old != new


def test_card_shows_the_changed_part_of_a_long_text_and_a_changed_type() -> None:
    base = _graph([_node("ai", "ai_signal", prompt="가" * 200 + "사세요" + "나" * 200)], [])
    text = compute_workflow_diff(
        base, _graph([_node("ai", "ai_signal", prompt="가" * 200 + "파세요" + "나" * 200)], [])
    ).summary_ko[0]
    assert "사세요" in text and "파세요" in text
    assert len(text) < 200
    retyped = compute_workflow_diff(base, _graph([_node("ai", "position_guard")], [])).summary_ko[0]
    assert "type: ai_signal → position_guard" in retyped


def test_card_lists_all_weights_of_an_added_portfolio() -> None:
    weights = {f"KRX:00000{i}": "0.1" for i in range(8)}
    base = _graph([_node("data", "ohlcv_data", **DATA)], [])
    added = _graph(
        [_node("data", "ohlcv_data", **DATA), _node("mix", "rebalance_allocator", target_weights=weights)], []
    )
    text = compute_workflow_diff(base, added).summary_ko[0]
    assert all(symbol in text for symbol in weights)


def test_removing_every_node_is_rejected() -> None:
    graph = _rsi_graph()
    issues = _issues(graph, *({"op": "remove_node", "node_id": n.id} for n in graph.nodes))
    assert [i.code for i in issues] == ["empty_workflow"]


def test_no_single_removal_leaves_a_dangling_reference_in_any_shipped_graph() -> None:
    """Exhaustive over shipped graphs: removal either yields a valid graph or changes nothing."""
    outcomes = {"applied": 0, "rejected": 0}
    for raw in SHIPPED.values():
        graph = WorkflowGraph.model_validate(raw)
        for node in graph.nodes:
            try:
                left = _patch(graph, {"op": "remove_node", "node_id": node.id})
            except WorkflowValidationError as exc:
                # Refusals for a gate: it has several sources to choose from, or loses its main signal.
                assert {i.code for i in exc.issues} <= {
                    "removal_breaks_orders",
                    "empty_workflow",
                    "ambiguous_bypass",
                    "removal_changes_strategy",
                }
                outcomes["rejected"] += 1
            else:
                assert node.id not in left.model_dump_json(include={"nodes", "edges"}).split('"')
                validate_workflow_semantics(left)
                outcomes["applied"] += 1
    assert min(outcomes.values()) > 0


# -- arbitrary batches -----------------------------------------------------------------------

_IDS = st.sampled_from([*(n.id for n in _gated_graph().nodes), "new1", "new2", "ghost"])
_PORTS = st.sampled_from(
    ["source_node_id", "left_node_id", "right_node_id", "signal_node_id", "source_node_ids", "x"]
)
_VALUES = st.one_of(st.none(), _IDS, st.lists(_IDS, max_size=3), st.sampled_from(["0.1", 5, 0.5, {}]))
_CONFIG = st.dictionaries(
    st.one_of(_PORTS, st.sampled_from(["threshold", "primary_node_id", "left_field", "stop_loss_pct"])),
    _VALUES,
    min_size=1,
    max_size=3,
)
_OPS = st.one_of(
    st.builds(lambda n: {"op": "remove_node", "node_id": n}, _IDS),
    st.builds(lambda n, c: {"op": "update_node_config", "node_id": n, "changes": c}, _IDS, _CONFIG),
    st.builds(
        lambda s, t, p: {"op": "connect", "source": s, "target": t, "port": p},
        _IDS,
        _IDS,
        st.none() | _PORTS,
    ),
    st.builds(
        lambda t, s, p: {"op": "disconnect", "target": t, "source": s, "port": p},
        _IDS,
        st.none() | _IDS,
        st.none() | _PORTS,
    ),
    st.builds(
        lambda n, t, c, a, b: {
            "op": "add_node",
            "node_id": n,
            "node_type": t,
            "config": c,
            "connect_from": a,
            "connect_to": b,
        },
        _IDS,
        st.sampled_from([*NODE_REGISTRY, "magic"]),
        _CONFIG,
        st.lists(_IDS, max_size=2),
        st.lists(_IDS, max_size=2),
    ),
)


@settings(max_examples=1500, deadline=None)
@given(ops=st.lists(_OPS, min_size=1, max_size=5))
def test_any_batch_is_either_valid_or_rejected_with_located_issues(ops: list[dict[str, Any]]) -> None:
    base = _gated_graph()
    before = base.model_dump_json()
    try:
        candidate = _patch(base, *ops)
    except WorkflowValidationError as exc:
        assert exc.issues
    else:
        validate_workflow_semantics(candidate)
        ids = set(candidate.node_map())
        for node in candidate.nodes:
            named = {
                value
                for port in NODE_REGISTRY[node.type].inputs
                for value in (
                    node.config.get(port.port, [])
                    if port.many
                    else [node.config.get(port.port)]
                )
                if value is not None
            }
            assert named <= ids
            assert named == set(candidate.upstream_ids(node.id))
    assert base.model_dump_json() == before
