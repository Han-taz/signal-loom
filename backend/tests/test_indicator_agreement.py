"""Chat, chart, radar, backtest and live runs show one value for one day."""

from __future__ import annotations

import random
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from app.backtest.engine import HistoricalMarketDataProvider
from app.copilot.tools import CopilotDataPorts, CopilotToolExecutor
from app.db.store import StateStore
from app.domain.models import AccountSnapshot, Symbol, TradingMode
from app.workflow.models import OHLCVBar, WorkflowGraph
from app.workflow.nodes import compute_ema_series, compute_macd_hist_series, compute_rsi_series
from app.workflow.requirements import history_bars
from app.workflow.runner import WorkflowRunner
from app.workflow.warmup import settling_bars

SAMSUNG = Symbol.parse("KRX:005930")
START = datetime(2024, 1, 1, 6, 30, tzinfo=UTC)


def _bars(count: int = 900) -> list[OHLCVBar]:
    rng = random.Random(3)
    price, bars = 70_000, []
    for day in range(count):
        price = max(1000, price + rng.randint(-2500, 2550))
        bars.append(
            OHLCVBar(
                symbol=SAMSUNG, timestamp_utc=START + timedelta(days=day), open=Decimal(price),
                high=Decimal(price + 700), low=Decimal(price - 700), close=Decimal(price),
                volume=1000 + day,
            )
        )  # fmt: skip
    return bars


class _NoHoldings:
    async def get_account_snapshot(self) -> AccountSnapshot:
        return AccountSnapshot(balances={})


async def _strategy_value(bars: list[OHLCVBar], indicator: str, period: int) -> Decimal:
    graph = WorkflowGraph.model_validate(
        {
            "id": "g",
            "name": "g",
            "nodes": [
                {"id": "d", "type": "ohlcv_data",
                 "config": {"symbol": SAMSUNG.model_dump(mode="json"), "lookback": 60}},
                {"id": "i", "type": "indicator",
                 "config": {"source_node_id": "d", "indicator": indicator, "period": period}},
            ],
            "edges": [{"id": "e", "source": "d", "target": "i"}],
        }
    )  # fmt: skip
    result = await WorkflowRunner().run(
        graph, run_id="r", mode=TradingMode.PAPER, as_of_utc=bars[-1].timestamp_utc,
        market=HistoricalMarketDataProvider({SAMSUNG: bars}), portfolio=_NoHoldings(),
    )  # fmt: skip
    data, indicator_record = result.node_records
    assert data.output_summary["bar_count"] == "60", "a strategy still sees the bars it asked for"
    return Decimal(indicator_record.output_summary["value"])


async def _chat_answer(bars: list[OHLCVBar], tmp_path: Path) -> dict[str, object]:
    async def stored(_symbol: Symbol, limit: int) -> tuple[tuple[OHLCVBar, ...], str]:
        return tuple(bars[-limit:]), "cache"

    store = StateStore(tmp_path / "x.db")
    await store.open()
    try:
        executor = CopilotToolExecutor(store=store, ports=CopilotDataPorts(get_daily_bars=stored))
        payload, _ = await executor.execute(
            "get_technical_analysis", {"exchange": "KRX", "ticker": "005930"}
        )
    finally:
        await store.close()
    return payload


async def test_rsi_is_the_same_in_chat_strategy_and_chart(tmp_path: Path) -> None:
    bars = _bars()
    closes = [bar.close for bar in bars]
    full = compute_rsi_series(closes, 14)[-1].quantize(Decimal("0.01"))
    assert compute_rsi_series(closes[-60:], 14)[-1].quantize(Decimal("0.01")) != full

    chat = await _chat_answer(bars, tmp_path)
    assert chat["rsi_14"] == str(full)
    assert chat["bars_count"] == 60
    assert (await _strategy_value(bars, "rsi", 14)).quantize(Decimal("0.01")) == full


@pytest.mark.parametrize(("indicator", "period"), [("ema", 20), ("ema", 60), ("macd_hist", 12)])
async def test_other_recursive_indicators_settle_too(indicator: str, period: int) -> None:
    bars = _bars()
    closes = [bar.close for bar in bars]
    series = compute_ema_series if indicator == "ema" else compute_macd_hist_series
    short, full = (series(part, period)[-1] for part in (closes[-(period + 41) :], closes))
    settled = await _strategy_value(bars, indicator, period)
    # Within 0.01 percent of the price. A short window is further away.
    assert abs(settled - full) < closes[-1] / 10_000 < abs(short - full) + closes[-1] / 10_000
    assert abs(settled - full) * 10 < abs(short - full)


@pytest.mark.parametrize("period", [2, 5, 14, 50, 100])
def test_the_first_bar_weighs_less_than_one_in_ten_thousand(period: int) -> None:
    steps = settling_bars("rsi", period) - period - 1
    assert (1 - Decimal(1) / period) ** steps < Decimal("0.0001")
    steps = settling_bars("ema", period) - period
    assert (1 - Decimal(2) / (period + 1)) ** steps < Decimal("0.0001")


def test_the_chart_uses_the_same_numbers() -> None:
    """`frontend/src/lib/indicators.test.ts` checks them too."""
    assert (settling_bars("rsi", 14), settling_bars("macd_hist", 12)) == (155, 220)


def test_fixed_windows_read_no_more_than_the_strategy_asks() -> None:
    assert settling_bars("sma", 200) == settling_bars("donchian_high", 20) == 0
    assert settling_bars("rsi", 500) == 2600
    sma = WorkflowGraph.model_validate(
        {
            "id": "g", "name": "g",
            "nodes": [
                {"id": "d", "type": "ohlcv_data", "config": {}},
                {"id": "i", "type": "indicator", "config": {"indicator": "sma", "period": 20}},
            ],
            "edges": [{"id": "e", "source": "d", "target": "i"}],
        }
    )  # fmt: skip
    assert history_bars(sma) == {}
