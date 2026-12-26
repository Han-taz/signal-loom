"""KR sell tax follows the trade date and the asset type."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest

from app.backtest.engine import BacktestEngine
from app.backtest.models import BacktestConfig, FeeModel
from app.backtest.taxes import statutory_sell_tax_rate
from app.domain.models import Symbol
from app.workflow.models import OHLCVBar, WorkflowGraph

STOCK = Symbol.parse("KRX:005930")
ETF = Symbol.parse("KRX:069500")


@pytest.mark.parametrize(
    ("day", "rate"),
    [
        ("2016-01-04", "0.0030"), ("2019-05-29", "0.0030"), ("2019-05-30", "0.0025"),
        ("2020-12-28", "0.0025"), ("2020-12-29", "0.0023"), ("2022-12-27", "0.0023"),
        ("2022-12-28", "0.0020"), ("2023-12-26", "0.0020"), ("2023-12-27", "0.0018"),
        ("2024-12-26", "0.0018"), ("2024-12-27", "0.0015"), ("2025-12-26", "0.0015"),
        ("2025-12-29", "0.0020"), ("2027-01-04", "0.0020"),
    ],
)
def test_rate_by_trade_date(day: str, rate: str) -> None:
    traded = date.fromisoformat(day)
    assert statutory_sell_tax_rate(STOCK, traded) == Decimal(rate)
    assert statutory_sell_tax_rate(Symbol.parse("NXT:005930"), traded) == Decimal(rate)
    assert statutory_sell_tax_rate(Symbol.parse("KRX:999999"), traded) == Decimal(rate)
    assert statutory_sell_tax_rate(ETF, traded) == 0


# KRX closing days around each change, weekends aside.
CLOSED = {
    date.fromisoformat(day)
    for day in (
        "2019-06-06", "2020-12-25", "2020-12-31", "2021-01-01", "2022-12-30", "2023-12-25", "2023-12-29",
        "2024-01-01", "2024-12-25", "2024-12-31", "2025-01-01", "2025-12-25", "2025-12-31", "2026-01-01",
    )
}


def _settlement(traded: date) -> date:
    day = traded
    for _ in range(2):
        day += timedelta(days=1)
        while day.weekday() >= 5 or day in CLOSED:
            day += timedelta(days=1)
    return day


@pytest.mark.parametrize(
    ("effective", "old", "new"),
    [
        ("2019-06-03", "0.0030", "0.0025"), ("2021-01-01", "0.0025", "0.0023"),
        ("2023-01-01", "0.0023", "0.0020"), ("2024-01-01", "0.0020", "0.0018"),
        ("2025-01-01", "0.0018", "0.0015"), ("2026-01-01", "0.0015", "0.0020"),
    ],
)
def test_rate_changes_with_settlement(effective: str, old: str, new: str) -> None:
    """Every session of the two weeks around a change pays the rate of its settlement day."""
    change = date.fromisoformat(effective)
    days = [change + timedelta(days=offset) for offset in range(-9, 6)]
    sessions = [day for day in days if day.weekday() < 5 and day not in CLOSED]
    assert {statutory_sell_tax_rate(STOCK, day) for day in sessions} == {Decimal(old), Decimal(new)}
    for day in sessions:
        expected = new if _settlement(day) >= change else old
        assert statutory_sell_tax_rate(STOCK, day) == Decimal(expected), day


def _round_trip(symbol: Symbol) -> tuple[WorkflowGraph, list[OHLCVBar]]:
    """Buys at the first close, sells at the open after the price falls below 95."""
    graph = WorkflowGraph.model_validate(
        {
            "id": "rt",
            "name": "rt",
            "nodes": [
                {"id": "px", "type": "ohlcv_data", "config": {"symbol": symbol.model_dump(mode="json")}},
                {"id": "c", "type": "condition_filter", "config": {
                    "left_node_id": "px", "left_field": "latest_close", "operator": "gt",
                    "threshold": "95", "else_direction": "bearish"}},
                {"id": "s", "type": "position_sizer", "config": {
                    "signal_node_id": "c", "sizing_mode": "fixed_qty", "fixed_quantity": "100"}},
                {"id": "o", "type": "order_intent", "config": {"source_node_id": "s"}},
            ],
            "edges": [
                {"id": "1", "source": "px", "target": "c"},
                {"id": "2", "source": "c", "target": "s"},
                {"id": "3", "source": "s", "target": "o"},
            ],
        }
    )
    # 28 December 23:00 UTC is already the 29th in Seoul, which settles in 2026 and pays its rate.
    stamps = [datetime(2025, 12, d, h, 0, tzinfo=UTC) for d, h in ((24, 6), (26, 6), (28, 23))]
    bars = [
        OHLCVBar(symbol=symbol, timestamp_utc=ts, open=p, high=p, low=p, close=p, volume=1)
        for ts, p in zip(stamps, (Decimal(100), Decimal(90), Decimal(90)), strict=True)
    ]
    return graph, bars


@pytest.mark.parametrize(
    ("symbol", "rate", "tax"),
    [(STOCK, None, "18.0000"), (ETF, None, "0.0000"), (ETF, "0.0018", "16.2000")],
)
async def test_backtest_charges_the_rate_of_the_fill(symbol: Symbol, rate: str | None, tax: str) -> None:
    graph, bars = _round_trip(symbol)
    fees = FeeModel(
        commission_rate=Decimal(0),
        sell_tax_rate=Decimal(rate) if rate is not None else None,
        slippage_rate=Decimal(0),
    )
    result = await BacktestEngine().run(graph, {symbol: bars}, BacktestConfig(kr_fees=fees))
    assert [fill.tax for fill in result.fills] == [Decimal(0), Decimal(tax)]
