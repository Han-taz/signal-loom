"""formula_condition and volatility_target sizing in graphs: validation, replay, and patching."""

from __future__ import annotations

import itertools
from datetime import date
from decimal import Decimal
from typing import Any

import pytest

from app.backtest.engine import BacktestEngine
from app.domain.errors import WorkflowValidationError
from app.domain.models import OrderSide, Symbol
from app.engine.market_hours import session_close_utc
from app.workflow.models import ExecutionPolicy, OHLCVBar, WorkflowGraph
from app.workflow.patch_ops import (
    AddNodeOp,
    RemoveNodeOp,
    UpdateNodeConfigOp,
    apply_workflow_patch,
    build_workflow,
)
from app.workflow.requirements import bars_needed, referenced_symbols, traded_weights
from app.workflow.semantic_validator import validate_workflow_semantics, workflow_issues
from tests.quant_samples import walk, weekdays

D = Decimal
SAMSUNG = Symbol.parse("KRX:005930")
PRICE = {"symbol": SAMSUNG.model_dump(mode="json"), "lookback": 60}


def chain(*nodes: tuple[str, str, dict[str, Any]]) -> WorkflowGraph:
    return WorkflowGraph.model_validate(
        {
            "id": "g",
            "name": "g",
            "nodes": [{"id": i, "type": t, "config": c} for i, t, c in nodes],
            "edges": [
                {"id": f"{a[0]}-{b[0]}", "source": a[0], "target": b[0]}
                for a, b in itertools.pairwise(nodes)
            ],
        }
    )


def formula_graph(expression: str, sizer: dict[str, Any] | None = None, lookback: int = 60) -> WorkflowGraph:
    return chain(
        ("px", "ohlcv_data", {**PRICE, "lookback": lookback}),
        ("when", "formula_condition", {"source_node_id": "px", "expression": expression, "else_direction": "bearish"}),
        ("size", "position_sizer", {"signal_node_id": "when", **(sizer or {"equity_fraction": "0.5"})}),
        ("order", "order_intent", {"source_node_id": "size"}),
    )


def bars(closes: list[Decimal]) -> dict[Symbol, list[OHLCVBar]]:
    return {
        SAMSUNG: [
            OHLCVBar(
                symbol=SAMSUNG,
                timestamp_utc=session_close_utc(SAMSUNG.exchange, day),
                open=close, high=close, low=close, close=close,
                volume=1000 + 1000 * (i % 7 == 0),
            )
            for i, (day, close) in enumerate(zip(weekdays(len(closes), date(2024, 1, 1)), closes, strict=True))
        ]
    }


# --- formula_condition ------------------------------------------------------


async def test_formula_matches_the_equivalent_indicator_condition() -> None:
    plain = chain(
        ("px", "ohlcv_data", PRICE),
        ("sma", "indicator", {"source_node_id": "px", "indicator": "sma", "period": 20}),
        ("when", "condition_filter", {"left_node_id": "sma", "left_field": "latest_close", "operator": "gt",
                                      "right_node_id": "sma", "else_direction": "bearish"}),
        ("size", "position_sizer", {"signal_node_id": "when", "equity_fraction": "0.5"}),
        ("order", "order_intent", {"source_node_id": "size"}),
    )
    data = bars(walk(300, seed=8))
    expected = await BacktestEngine().run(plain, data)
    found = await BacktestEngine().run(formula_graph("close > sma(close, 20)"), data)
    assert len(found.fills) > 10
    assert [(f.side, f.quantity, f.filled_at_utc) for f in found.fills] == [
        (f.side, f.quantity, f.filled_at_utc) for f in expected.fills
    ]


async def test_formula_reads_opens_and_volume_and_stays_silent_when_not_ready() -> None:
    passed: dict[str, int] = {}

    def observe(run: Any) -> None:
        record = next(r for r in run.node_records if r.node_id == "when")
        key = record.output_summary["passed"] if record.output_summary["ready"] == "True" else "silent"
        assert bool(record.signals) is (key != "silent")
        passed[key] = passed.get(key, 0) + 1

    graph = formula_graph("volume > 1.2 * sma(volume, 5) and open >= close")
    await BacktestEngine().run(graph, bars(walk(70, seed=8)), observer=observe)
    assert passed == {"silent": 4, "True": 9, "False": 57}


@pytest.mark.parametrize(
    ("expression", "code", "text"),
    [
        ("__import__('os')", "invalid_value", "at character 11"),
        ("close[-1] > 0", "invalid_value", "at character 6"),
        ("close", "invalid_value", "at character 0"),
        ("close > sma(close, 100)", "lookback_too_short", "needs 100 bars"),
    ],
)
def test_bad_formulas_are_rejected_on_save(expression: str, code: str, text: str) -> None:
    issues = workflow_issues(formula_graph(expression))
    assert [(i.node_id, i.field, i.code) for i in issues] == [("when", "expression", code)]
    assert text in issues[0].message_en


def test_formula_only_reads_price_data() -> None:
    graph = chain(
        ("px", "ohlcv_data", PRICE),
        ("sma", "indicator", {"source_node_id": "px", "indicator": "sma", "period": 20}),
        ("when", "formula_condition", {"source_node_id": "sma", "expression": "close > 1"}),
    )
    assert "wrong_source_type" in {issue.code for issue in workflow_issues(graph)}


# --- volatility_target ------------------------------------------------------

TARGET = {"sizing_mode": "volatility_target", "target_volatility": "0.10", "max_equity_fraction": "0.8",
          "volatility_lookback": 20}


async def first_buy(closes: list[Decimal]) -> Decimal:
    result = await BacktestEngine().run(formula_graph("close > 0", TARGET), bars(closes))
    fill = result.fills[0]
    assert fill.side is OrderSide.BUY
    return fill.quantity * fill.fill_price / result.config.initial_cash_krw


async def test_calmer_prices_get_a_larger_position_up_to_the_cap() -> None:
    def swinging(percent: str) -> list[Decimal]:
        return [D(100) * (1 + D(percent) * (i % 2)) for i in range(40)]

    # Alternating +2% and -1.96%: daily deviation 0.0203, annual 0.318, so 0.10 / 0.318 = 31%.
    assert await first_buy(swinging("0.02")) == pytest.approx(D("0.315"), abs=D("0.006"))
    assert await first_buy(swinging("0.001")) == pytest.approx(D("0.8"), abs=D("0.002"))


async def test_volatility_sizing_waits_for_history_and_does_not_trade_daily() -> None:
    result = await BacktestEngine().run(formula_graph("close > 0", TARGET), bars(walk(300, seed=8)))
    assert result.fills[0].filled_at_utc == bars(walk(300, seed=8))[SAMSUNG][21].timestamp_utc
    assert len(result.fills) < 15
    flat = await BacktestEngine().run(formula_graph("close > 0", TARGET), bars([D(100)] * 60))
    assert flat.fills == ()


@pytest.mark.parametrize("tick", ["100.01", "100.0000001", "99.99"])
async def test_an_almost_still_price_buys_no_more_than_the_cap(tick: str) -> None:
    """The target divided by almost nothing is enormous, so only the cap limits the size."""
    closes = [D(100)] * 30 + [D(tick)] + [D(100)] * 30
    result = await BacktestEngine().run(formula_graph("close > 0", TARGET), bars(closes))
    held = sum((fill.quantity for fill in result.fills), D(0))
    equity = result.config.initial_cash_krw
    assert held > 0 and held * D("99.99") <= equity * D(TARGET["max_equity_fraction"])
    assert held * 100 > equity * D("0.79")
    assert not result.rejected_orders


@pytest.mark.parametrize("missing", ["target_volatility", "max_equity_fraction"])
def test_volatility_sizing_needs_a_target_and_a_cap(missing: str) -> None:
    sizer = {k: v for k, v in TARGET.items() if k != missing}
    with pytest.raises(WorkflowValidationError, match="are required when sizing_mode"):
        validate_workflow_semantics(formula_graph("close > 0", sizer))


def test_binary_floats_are_rejected_for_the_new_ratios() -> None:
    for graph in (
        formula_graph("close > 0", {**TARGET, "target_volatility": 0.1}),
        chain(("rank", "universe_rank", {**RANK, "factors": [{"kind": "momentum", "lookback": 20, "weight": 1.0}]})),
        chain(("rank", "universe_rank", {**RANK, "cash_buffer": 0.02})),
    ):
        assert "float_not_allowed" in {issue.code for issue in workflow_issues(graph)}


# --- Requirements and patches -----------------------------------------------

NAMES = ("QQQ", "SMH", "XBI")
RANK: dict[str, Any] = {
    "symbols": [{"exchange": "NASDAQ", "ticker": t} for t in NAMES],
    "factors": [{"kind": "momentum", "lookback": 252, "skip_recent": 21, "weight": "1"}],
    "top_n": 1, "keep_rank": 2, "order_kind": "limit",
}


def test_requirements_name_symbols_weights_and_bars() -> None:
    rank = chain(("rank", "universe_rank", RANK))
    assert [s.ticker for s in referenced_symbols(rank)] == list(NAMES)
    assert set(traded_weights(rank).values()) == {D(1) / 3}
    assert set(bars_needed(rank).values()) == {252 + 21 + 1 + 23}
    assert bars_needed(formula_graph("close > sma(close, 50)[1]")) == {SAMSUNG: 51}
    assert bars_needed(formula_graph("rsi(close, 14) < 30")) == {SAMSUNG: 155}
    assert bars_needed(formula_graph("close > 0", TARGET)) == {SAMSUNG: 21}
    split = chain(("mix", "rebalance_allocator", {"target_weights": {"AMEX:SPY": "0.6", "NASDAQ:TLT": "0.3"}}))
    assert list(traded_weights(split).values()) == [D("0.6") / D("0.9"), D("0.3") / D("0.9")]


def test_requirements_of_an_unconnected_node_raise_an_ordinary_lookup_error() -> None:
    """Shadow Arena catches this. StopIteration inside a coroutine would end the whole tick."""
    alone = chain(("sma", "indicator", {"source_node_id": "px", "indicator": "sma", "period": 20}))
    with pytest.raises(LookupError):
        bars_needed(alone)


def test_a_filter_symbol_is_read_but_not_traded() -> None:
    graph = WorkflowGraph.model_validate(
        {
            "id": "g", "name": "g",
            "nodes": [
                {"id": "own", "type": "ohlcv_data", "config": PRICE},
                {"id": "market", "type": "ohlcv_data",
                 "config": {"symbol": {"exchange": "KRX", "ticker": "069500"}, "lookback": 60}},
                {"id": "a", "type": "formula_condition", "config": {"source_node_id": "own", "expression": "close > 1"}},
                {"id": "b", "type": "formula_condition", "config": {"source_node_id": "market", "expression": "close > 1"}},
                {"id": "both", "type": "logic_gate", "config": {"source_node_ids": ["b", "a"], "primary_node_id": "a"}},
                {"id": "size", "type": "position_sizer", "config": {"signal_node_id": "both", "equity_fraction": "0.1"}},
                {"id": "order", "type": "order_intent", "config": {"source_node_id": "size"}},
            ],
            "edges": [
                {"id": str(i), "source": a, "target": b}
                for i, (a, b) in enumerate(
                    [("own", "a"), ("market", "b"), ("a", "both"), ("b", "both"), ("both", "size"), ("size", "order")]
                )
            ],
        }
    )
    validate_workflow_semantics(graph)
    assert len(referenced_symbols(graph)) == 2
    assert traded_weights(graph) == {SAMSUNG: D(1)}


def test_patches_add_and_edit_the_new_nodes() -> None:
    created = build_workflow(
        [AddNodeOp(node_id="rank", node_type="universe_rank", config=RANK)],
        workflow_id="g", name="g", description="", execution_policy=ExecutionPolicy.DRY_RUN,
    )
    assert [s.ticker for s in referenced_symbols(created)] == list(NAMES)
    fewer = RANK["symbols"][:2]
    with pytest.raises(WorkflowValidationError) as caught:
        apply_workflow_patch(created, [UpdateNodeConfigOp(node_id="rank", changes={"symbols": fewer})])
    assert caught.value.issues[0].op_index == 0

    base = formula_graph("close > sma(close, 20)")
    edited = apply_workflow_patch(
        base, [UpdateNodeConfigOp(node_id="when", changes={"expression": "close > sma(close, 30)"})]
    )
    assert edited.candidate.node_map()["when"].config["expression"] == "close > sma(close, 30)"
    with pytest.raises(WorkflowValidationError, match="without a signal"):
        apply_workflow_patch(base, [RemoveNodeOp(node_id="when")])
