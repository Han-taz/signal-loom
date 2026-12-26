"""reentry_cooldown_bars delays a new purchase in backtests, scheduled runs, and Shadow Arena."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from itertools import pairwise
from pathlib import Path

import pytest

from app.backtest.broker import BacktestBroker
from app.backtest.engine import BacktestEngine, HistoricalMarketDataProvider
from app.backtest.models import BacktestConfig, FeeModel
from app.db.store import StateStore
from app.domain.models import (
    AccountSnapshot,
    OrderRecord,
    OrderSide,
    OrderStatus,
    Symbol,
    TradingMode,
)
from app.engine.execution import ExecutionEngine
from app.engine.risk import RiskManager
from app.scheduler.market_data import LiveBrokerMarketDataProvider
from app.scheduler.service import StrategyScheduler
from app.shadow.models import CreateShadowArenaRequest
from app.shadow.service import ShadowArenaService
from app.workflow.models import OHLCVBar, WorkflowGraph
from app.workflow.runner import WorkflowRunner
from tests.test_scheduler import _FakePaperBroker, _risk_config

SAMSUNG = Symbol.parse("KRX:005930")
FIRST_CLOSE = datetime(2026, 12, 1, 6, 30, tzinfo=UTC)  # Tuesday


def always_bullish(cooldown: int) -> WorkflowGraph:
    """Wants to hold at every bar above 1 won; only the 5% stop-loss sells."""
    nodes = [
        ("px", "ohlcv_data", {"symbol": SAMSUNG.model_dump(mode="json"), "lookback": 2}),
        ("up", "condition_filter", {"left_node_id": "px", "left_field": "latest_close", "operator": "gt",
                                    "threshold": "1"}),
        ("guard", "position_guard", {"source_node_id": "up", "stop_loss_pct": "0.05",
                                     "reentry_cooldown_bars": cooldown}),
        ("size", "position_sizer", {"signal_node_id": "guard", "sizing_mode": "fixed_qty", "own_shares_only": False, "fixed_quantity": "2"}),
        ("order", "order_intent", {"source_node_id": "size"}),
    ]
    return WorkflowGraph.model_validate(
        {
            "id": f"cooldown-{cooldown}",
            "name": "cooldown",
            "nodes": [{"id": i, "type": t, "config": c} for i, t, c in nodes],
            "edges": [
                {"id": f"{a[0]}-{b[0]}", "source": a[0], "target": b[0]}
                for a, b in pairwise(nodes)
            ],
        }
    )


def daily(closes: list[int]) -> list[OHLCVBar]:
    return [
        OHLCVBar(
            symbol=SAMSUNG,
            timestamp_utc=FIRST_CLOSE + timedelta(days=index),
            open=Decimal(close),
            high=Decimal(close),
            low=Decimal(close),
            close=Decimal(close),
            volume=1000,
        )
        for index, close in enumerate(closes)
    ]


@pytest.mark.parametrize(
    ("fill_timing", "cooldown", "second_buy_bar"),
    # Bought at the close of bar 0 (or open of 1), stopped out on bar 3 (or open of 4).
    [("same_close", 0, 4), ("same_close", 1, 4), ("same_close", 3, 6),
     ("next_open", 0, 5), ("next_open", 1, 6), ("next_open", 3, 8)],
)
async def test_backtest_waits_the_configured_bars(
    fill_timing: str, cooldown: int, second_buy_bar: int
) -> None:
    bars = daily([1000, 1000, 1000, 900, 900, 900, 900, 900, 900, 900])
    config = BacktestConfig.model_validate({"fill_timing": fill_timing})
    result = await BacktestEngine().run(always_bullish(cooldown), {SAMSUNG: bars}, config)
    assert [fill.side for fill in result.fills] == [OrderSide.BUY, OrderSide.SELL, OrderSide.BUY]
    assert result.fills[2].filled_at_utc == bars[second_buy_bar].timestamp_utc


async def test_first_purchase_is_never_delayed() -> None:
    bars = daily([1000, 1000])
    result = await BacktestEngine().run(always_bullish(60), {SAMSUNG: bars})
    assert [fill.side for fill in result.fills] == [OrderSide.BUY]


async def test_cooldown_without_exit_history_halts_instead_of_trading() -> None:
    class SnapshotOnly:
        def __init__(self, broker: BacktestBroker) -> None:
            self._broker = broker

        async def get_account_snapshot(self) -> AccountSnapshot:
            return await self._broker.get_account_snapshot()

    broker = BacktestBroker(
        initial_cash_krw=Decimal(1_000_000),
        initial_cash_usd=Decimal(0),
        kr_fees=FeeModel.kr_default(),
        us_fees=FeeModel.us_default(),
    )
    bars = daily([1000, 1000])
    for cooldown, halted in ((0, None), (3, "node_error:guard")):
        result = await WorkflowRunner().run(
            always_bullish(cooldown),
            run_id="r",
            mode=TradingMode.PAPER,
            as_of_utc=bars[-1].timestamp_utc,
            market=HistoricalMarketDataProvider({SAMSUNG: bars}),
            portfolio=SnapshotOnly(broker),
        )
        assert result.halted_reason == halted
        assert bool(result.intents) is (halted is None)


class _HistoryBroker(_FakePaperBroker):
    """Paper broker with weekday daily bars and no position."""

    async def get_daily_bars(
        self, symbol: Symbol, *, limit: int = 120, end_date_utc: datetime | None = None
    ) -> tuple[OHLCVBar, ...]:
        assert end_date_utc is not None
        bars = [bar for bar in daily([75_000] * 25) if bar.timestamp_utc.weekday() < 5]
        return tuple(bar for bar in bars if bar.timestamp_utc <= end_date_utc)[-limit:]


async def _scheduled_orders(
    tmp_path: Path, *, sold_on: datetime | None, status: OrderStatus, filled: str, now: datetime,
    cooldown: int = 3,
) -> int:
    store = StateStore(tmp_path / f"{now:%d%H}-{status.value}-{filled}.db")
    await store.open()
    try:
        broker = _HistoryBroker(quote_price=Decimal(75_000))

        async def quote_now(symbol: Symbol) -> object:
            quote = await _FakePaperBroker.get_quote(broker, symbol)
            return quote.model_copy(update={"as_of_utc": now})

        broker.get_quote = quote_now  # type: ignore[assignment,method-assign]
        graph = always_bullish(cooldown)
        await store.save_workflow(
            workflow_id=graph.id, name=graph.name, schema_version=1, graph_json=graph.model_dump_json()
        )
        await store.upsert_schedule(
            schedule_id="s", workflow_id=graph.id, name="s", enabled=True, interval_seconds=300,
            market_hours_only=False, execution_policy="AUTO",
        )
        if sold_on is not None:
            await store.insert_order(
                OrderRecord(
                    idempotency_key="exit", strategy_id="another-strategy", run_id="r", symbol=SAMSUNG,
                    side=OrderSide.SELL, quantity=Decimal(2), order_kind="market", status=status,
                    filled_qty=Decimal(filled), rationale="", created_at_utc=sold_on, updated_at_utc=now,
                )
            )
        scheduler = StrategyScheduler(
            store=store,
            broker=broker,
            execution=ExecutionEngine(broker, RiskManager(_risk_config()), store),
            market_data=LiveBrokerMarketDataProvider(broker, store),
        )
        summary = await scheduler.execute_schedule("s", now_utc=now)
        assert summary.status == "completed", summary
        return len(broker.submitted_orders)
    finally:
        await store.close()


async def test_scheduled_run_derives_the_wait_from_stored_orders(tmp_path: Path) -> None:
    sold = datetime(2026, 12, 10, 1, 0, tzinfo=UTC)  # Thursday 10:00 in Seoul
    filled = OrderStatus.FILLED

    async def orders(now: datetime, *, status: OrderStatus = filled, qty: str = "2") -> int:
        return await _scheduled_orders(tmp_path, sold_on=sold, status=status, filled=qty, now=now)

    assert await orders(datetime(2026, 12, 10, 2, 0, tzinfo=UTC)) == 0  # the same day
    assert await orders(datetime(2026, 12, 14, 2, 0, tzinfo=UTC)) == 0  # Monday is bar 2
    assert await orders(datetime(2026, 12, 15, 2, 0, tzinfo=UTC)) == 0  # Tuesday is bar 3, still open
    assert await orders(datetime(2026, 12, 15, 6, 30, tzinfo=UTC)) == 1  # closed
    assert await orders(datetime(2026, 12, 16, 2, 0, tzinfo=UTC)) == 1
    monday = datetime(2026, 12, 14, 3, 0, tzinfo=UTC)
    # Not yet confirmed: the account may already be empty, so wait.
    assert await orders(monday, status=OrderStatus.UNKNOWN_SUBMIT, qty="0") == 0
    # Never sold anything: no exit to wait for.
    assert await orders(monday, status=OrderStatus.REJECTED, qty="0") == 1
    assert await orders(monday, status=OrderStatus.CANCELLED, qty="0") == 1
    assert await orders(monday, status=OrderStatus.CANCELLED, qty="1") == 0


@pytest.mark.parametrize(
    ("now", "expected"),
    [
        (datetime(2026, 12, 18, 8, 0, tzinfo=UTC), 0),  # Friday after the close
        (datetime(2026, 12, 19, 3, 0, tzinfo=UTC), 0),  # Saturday
        (datetime(2026, 12, 21, 2, 0, tzinfo=UTC), 0),  # Monday, session open
        (datetime(2026, 12, 21, 6, 29, tzinfo=UTC), 0),
        (datetime(2026, 12, 21, 6, 30, tzinfo=UTC), 1),  # Monday's bar has closed
        (datetime(2026, 12, 22, 2, 0, tzinfo=UTC), 1),
    ],
)
async def test_one_bar_wait_after_a_friday_exit(tmp_path: Path, now: datetime, expected: int) -> None:
    friday = datetime(2026, 12, 18, 1, 0, tzinfo=UTC)
    orders = await _scheduled_orders(
        tmp_path, sold_on=friday, status=OrderStatus.FILLED, filled="2", now=now, cooldown=1
    )
    assert orders == expected


async def test_shadow_arena_waits_too() -> None:
    store = StateStore(Path(":memory:"))
    await store.open()
    try:
        prices = {"now": Decimal(1000)}

        class Market:
            async def get_bars(
                self, symbol: Symbol, *, as_of_utc: datetime, limit: int
            ) -> tuple[OHLCVBar, ...]:
                days = (as_of_utc.date() - FIRST_CLOSE.date()).days
                bars = daily([1000] * (days + 1))
                live = bars[-1].model_copy(
                    update={"timestamp_utc": as_of_utc, "close": prices["now"], "low": prices["now"]}
                )
                return (*bars[:-1], live)[-limit:]

        for cooldown in (0, 2):
            graph = always_bullish(cooldown)
            await store.save_workflow(
                workflow_id=graph.id, name="x", schema_version=1, graph_json=graph.model_dump_json()
            )
        service = ShadowArenaService(store=store, market_data=Market())
        await service.create_arena(
            CreateShadowArenaRequest(
                arena_id="a", name="a", benchmark_symbol=SAMSUNG, workflow_ids=("cooldown-0", "cooldown-2")
            ),
            now_utc=FIRST_CLOSE,
        )

        async def tick(day: int, hour: int, price: int) -> dict[str, int]:
            prices["now"] = Decimal(price)
            await service.tick_arena(
                "a", now_utc=datetime(2026, 12, day, hour, 0, tzinfo=UTC), force_market_hours=True
            )
            rows = await store.fetch_all(
                """
                SELECT e.workflow_id AS wf, COUNT(*) AS n FROM shadow_fills f
                JOIN shadow_entries e ON e.entry_id = f.entry_id
                WHERE e.is_benchmark = 0 GROUP BY e.workflow_id
                """
            )
            return {str(row["wf"]): int(row["n"]) for row in rows}

        assert await tick(7, 1, 1000) == {"cooldown-0": 1, "cooldown-2": 1}
        assert await tick(7, 2, 900) == {"cooldown-0": 2, "cooldown-2": 2}
        # A stop ends the buying of its session even without a wait.
        assert await tick(7, 3, 900) == {"cooldown-0": 2, "cooldown-2": 2}
        assert await tick(8, 1, 900) == {"cooldown-0": 3, "cooldown-2": 2}
        assert (await tick(9, 1, 900))["cooldown-2"] == 2  # the second session is still open
        assert (await tick(9, 7, 900))["cooldown-2"] == 3
    finally:
        await store.close()
