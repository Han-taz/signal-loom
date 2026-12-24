"""Replays every strategy the Studio ships, and proves it buys, sells, and passes default limits.

The graphs and sample prices are written by frontend/src/lib/strategy-library.test.ts.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from app.backtest.engine import BacktestEngine
from app.backtest.models import BacktestConfig, BacktestResult
from app.config import Settings
from app.domain.models import OrderSide, Symbol, TradingMode
from app.workflow.llm import LLMClient
from app.workflow.models import OHLCVBar, WorkflowGraph, WorkflowRunResult
from app.workflow.registry import MarketDataProvider, PortfolioView
from app.workflow.runner import WorkflowRunner

FIXTURES = Path(__file__).parent / "fixtures"
SHIPPED: dict[str, Any] = json.loads((FIXTURES / "shipped_studio_graphs.json").read_text(encoding="utf-8"))
SAMPLES: dict[str, Any] = json.loads((FIXTURES / "library_sample_bars.json").read_text(encoding="utf-8"))

# The starters keep their original sizes, some above the default per-symbol limit.
STARTERS = {
    "krx-sma-crossover",
    "us-aapl-momentum",
    "us-rebalance-50-50",
    "krx-samsung-ai-hybrid",
    "krx-rsi-oversold",
    "krx-bollinger-reversion",
    "us-nvda-macd-trend",
    "us-nvda-turtle-breakout",
    "krx-hynix-dip-buy",
    "us-all-weather",
    "us-60-40-classic",
    "us-dividend-growth",
    "krx-core-rebalance",
}
LIBRARY = [
    key.removeprefix("preset:")
    for key in SHIPPED
    if key.startswith("preset:") and key.removeprefix("preset:") not in STARTERS
]
TECHNIQUES = [key for key in SHIPPED if key.startswith("technique:") and key.endswith(":005930:plain")]

Bars = dict[Symbol, list[OHLCVBar]]

_defaults = Settings(_env_file=None).build_risk_config()
DEFAULT_LIMITS = _defaults.model_copy(update={"enforce_market_hours": False})


class RecordingRunner(WorkflowRunner):
    """Keeps every run so a test can see which rule caused an order."""

    def __init__(self) -> None:
        super().__init__()
        self.runs: list[WorkflowRunResult] = []

    async def run(
        self,
        graph: WorkflowGraph,
        *,
        run_id: str,
        mode: TradingMode,
        as_of_utc: datetime,
        market: MarketDataProvider,
        portfolio: PortfolioView,
        llm: LLMClient | None = None,
    ) -> WorkflowRunResult:
        result = await super().run(
            graph,
            run_id=run_id,
            mode=mode,
            as_of_utc=as_of_utc,
            market=market,
            portfolio=portfolio,
            llm=llm,
        )
        self.runs.append(result)
        return result


def _graph(key: str) -> WorkflowGraph:
    return WorkflowGraph.model_validate(SHIPPED[key])


def _symbols(graph: WorkflowGraph) -> list[Symbol]:
    found: dict[Symbol, None] = {}
    for node in graph.nodes:
        if node.type == "ohlcv_data":
            found[Symbol.model_validate(node.config["symbol"])] = None
        for key in node.config.get("target_weights", {}):
            found[Symbol.parse(key)] = None
    return list(found)


def _sample(symbol: Symbol, source: str | None = None) -> list[OHLCVBar]:
    raw = SAMPLES[source or symbol.canonical]
    start = datetime.fromisoformat(raw["start"])
    return [
        OHLCVBar(
            symbol=symbol,
            timestamp_utc=start + timedelta(days=day),
            open=Decimal(row[0]),
            high=Decimal(row[1]),
            low=Decimal(row[2]),
            close=Decimal(row[3]),
            volume=100_000,
        )
        for day, row in enumerate(raw["rows"])
    ]


def _extend(bars: list[OHLCVBar], daily: str, days: int = 60) -> list[OHLCVBar]:
    """Continue a series with the same percentage move every day."""
    out = list(bars)
    for _ in range(days):
        last = out[-1]
        close = (last.close * (Decimal(1) + Decimal(daily))).quantize(Decimal("0.01"))
        out.append(
            OHLCVBar(
                symbol=last.symbol,
                timestamp_utc=last.timestamp_utc + timedelta(days=1),
                open=last.close,
                high=max(last.close, close),
                low=min(last.close, close),
                close=close,
                volume=100_000,
            )
        )
    return out


def _low_high_flat(symbol: Symbol) -> list[OHLCVBar]:
    """A jump, a lower plateau, then a slow climb: long averages overtake shorter ones."""
    template = _sample(symbol)
    unit = template[0].close / 100
    levels = [50] * 20 + [110] * 20 + [100] * 15
    closes = [unit * level for level in levels] + [unit * (101 + Decimal(day) / 20) for day in range(45)]
    return [
        bar.model_copy(update={"open": close, "high": close, "low": close, "close": close})
        for bar, close in zip(template, closes, strict=False)
    ]


async def _replay(graph: WorkflowGraph, bars: Bars) -> tuple[BacktestResult, list[WorkflowRunResult]]:
    runner = RecordingRunner()
    result = await BacktestEngine(runner=runner).run(
        graph, bars, BacktestConfig(risk_config=DEFAULT_LIMITS)
    )
    assert [run.halted_reason for run in runner.runs if run.halted_reason] == []
    return result, runner.runs


def _promised_exits(graph: WorkflowGraph) -> set[str]:
    exits: set[str] = set()
    for node in graph.nodes:
        if node.type == "condition_filter" and "bearish" in (
            node.config["emit_direction"],
            node.config["else_direction"],
        ):
            exits.add(node.id)
        if node.type == "position_guard":
            exits |= {
                kind
                for kind in ("stop_loss", "take_profit", "trailing_stop")
                if f"{kind}_pct" in node.config
            }
    return exits


def _exits_behind_sells(runs: list[WorkflowRunResult]) -> set[str]:
    causes: set[str] = set()
    for run in runs:
        if not any(intent.side is OrderSide.SELL for intent in run.intents):
            continue
        for record in run.node_records:
            if record.output_summary.get("direction") != "bearish":
                continue
            if record.node_type == "condition_filter":
                causes.add(record.node_id)
            trigger = record.output_summary.get("guard_trigger", "none")
            if trigger != "none":
                causes.add(trigger)
    return causes


def test_default_limits_are_the_shipped_ones() -> None:
    assert DEFAULT_LIMITS.max_symbol_weight == Decimal("0.20")
    assert DEFAULT_LIMITS.max_order_notional_krw == Decimal("1000000")
    assert DEFAULT_LIMITS.max_order_notional_usd == Decimal("1000")
    assert len(LIBRARY) >= 25


@pytest.mark.parametrize("key", LIBRARY)
async def test_library_strategy_trades_its_samples_within_default_limits(key: str) -> None:
    graph = _graph(f"preset:{key}")
    result, runs = await _replay(graph, {symbol: _sample(symbol) for symbol in _symbols(graph)})

    sides = {fill.side for fill in result.fills}
    assert sides == {OrderSide.BUY, OrderSide.SELL}
    # The samples include a bear market, where the account-wide drawdown stop may block buying.
    assert [
        order.reason
        for order in result.rejected_orders
        if not order.reason.startswith("max_drawdown_reached") or ";" in order.reason
    ] == []

    sizer_inputs = [
        record.signals[0].direction.value
        for run in runs
        for record in run.node_records
        if record.node_type in {"condition_filter", "logic_gate", "position_guard"} and record.signals
    ]
    if sizer_inputs:
        assert len(set(sizer_inputs)) > 1, "the signal never changes"


@pytest.mark.parametrize(
    "key", [key for key in LIBRARY if _promised_exits(_graph(f"preset:{key}"))]
)
async def test_every_promised_exit_of_a_library_strategy_can_sell(key: str) -> None:
    graph = _graph(f"preset:{key}")
    sample = {symbol: _sample(symbol) for symbol in _symbols(graph)}
    result, runs = await _replay(graph, sample)
    seen = _exits_behind_sells(runs)

    # Then steer prices up and down from just after the first purchase.
    bought_at = next(fill.filled_at_utc for fill in result.fills if fill.side is OrderSide.BUY)
    traded = result.fills[0].symbol
    cut = {
        symbol: [bar for bar in bars if bar.timestamp_utc <= bought_at] for symbol, bars in sample.items()
    }
    for own in ("0.01", "0", "-0.01"):
        for others in ("0.01", "-0.01"):
            steered = {
                symbol: _extend(bars, own if symbol == traded else others) for symbol, bars in cut.items()
            }
            _, runs = await _replay(graph, steered)
            seen |= _exits_behind_sells(runs)
    if len(sample) == 1:
        _, runs = await _replay(graph, {traded: _low_high_flat(traded)})
        seen |= _exits_behind_sells(runs)

    assert _promised_exits(graph) - seen == set()


@pytest.mark.parametrize("key", TECHNIQUES)
async def test_easy_mode_technique_buys_and_sells(key: str) -> None:
    graph = _graph(key)
    (symbol,) = _symbols(graph)
    result, _ = await _replay(graph, {symbol: _sample(symbol, "KRX:005380")})
    assert {fill.side for fill in result.fills} == {OrderSide.BUY, OrderSide.SELL}


async def test_a_strategy_above_the_default_symbol_limit_is_caught() -> None:
    """The limit check above must fail for an oversized preset."""
    graph = _graph("preset:us-nasdaq-200-day-line")
    sizer = next(node for node in graph.nodes if node.type == "position_sizer")
    sizer.config["equity_fraction"] = "0.30"
    result, _ = await _replay(graph, {symbol: _sample(symbol) for symbol in _symbols(graph)})
    assert result.fills == ()
    assert all("symbol_weight_exceeds_limit" in order.reason for order in result.rejected_orders)
