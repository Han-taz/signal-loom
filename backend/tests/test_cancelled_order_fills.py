"""Shares that filled before a cancellation took effect are recorded, now or by reconciliation."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import aiosqlite
import pytest

from app.db.store import StateStore
from app.domain.errors import BrokerRejectedError, BrokerUnavailableError
from app.domain.models import (
    BrokerOrderAck,
    BrokerOrderFill,
    OrderRecord,
    OrderSide,
    OrderStatus,
    Symbol,
    TradingMode,
)
from app.engine.execution import ExecutionEngine
from app.engine.market_hours import exchange_trading_date
from app.engine.risk import RiskManager
from app.scheduler.position_ledger import purchases_of_position
from app.workflow.registry import PeakUnknown
from tests.test_scheduler import _FakePaperBroker, _RecordingNotifier, _risk_config

KR = Symbol.parse("KRX:005930")
CANCELLED, FILLED = OrderStatus.CANCELLED, OrderStatus.FILLED
SUBMITTED, PARTIAL = OrderStatus.SUBMITTED, OrderStatus.PARTIALLY_FILLED


class ListingBroker(_FakePaperBroker):
    """Accepts a cancellation, and lists the order as `row` says."""

    def __init__(self) -> None:
        super().__init__()
        self.row: BrokerOrderFill | None = None
        self.failure: Exception | None = None
        self.hangs = False
        self.listings = 0
        self.fills_during_cancel: ExecutionEngine | None = None

    def lists(
        self, status: OrderStatus, filled: int, *, ticker: str = "005930",
        ordered_at: datetime | None = None, cancelled_qty: Decimal | None = None,
    ) -> None:
        self.row = BrokerOrderFill(
            broker_order_id="77", symbol=Symbol.parse(f"KRX:{ticker}"), side=OrderSide.BUY,
            order_qty=Decimal(10), filled_qty=Decimal(filled), remaining_qty=Decimal(10 - filled),
            avg_fill_price=Decimal(101) if filled else None, status=status,
            ordered_at_utc=ordered_at, cancelled_qty=cancelled_qty, as_of_utc=datetime.now(UTC),
        )

    async def cancel_order(self, symbol: Symbol, broker_order_id: str) -> BrokerOrderAck:
        if self.fills_during_cancel is not None:
            self.lists(FILLED, 10)
            await self.fills_during_cancel.reconcile_open_orders()
        return BrokerOrderAck(
            broker_order_id="78", status=CANCELLED, submitted_at_utc=datetime.now(UTC)
        )

    async def list_order_fills(
        self, *, start_date_utc: datetime, end_date_utc: datetime, overseas: bool = False,
        require_complete: bool = False,
    ) -> tuple[BrokerOrderFill, ...]:
        self.listings += 1
        if self.hangs:
            await asyncio.sleep(3600)
        if self.failure is not None:
            raise self.failure
        return (self.row,) if self.row is not None else ()


class Desk:
    def __init__(self, store: StateStore) -> None:
        self.store, self.broker, self.alerts = store, ListingBroker(), _RecordingNotifier()
        self.engine = ExecutionEngine(
            self.broker, RiskManager(_risk_config()), store, notifier=self.alerts
        )

    async def order(self) -> OrderRecord:
        found = await self.store.get_order("k")
        assert found is not None
        return found

    async def state(self) -> tuple[OrderStatus, int, Decimal | None]:
        order = await self.order()
        return order.status, int(order.filled_qty), order.avg_fill_price


def a_minute_later() -> datetime:
    return datetime.now(UTC) + timedelta(seconds=61)


@asynccontextmanager
async def open_order(path: Path, *, filled: int = 0) -> AsyncIterator[Desk]:
    store = StateStore(path)
    await store.open()
    now = datetime.now(UTC)
    try:
        await store.insert_order(
            OrderRecord(
                idempotency_key="k", strategy_id="s", run_id="r", symbol=KR, side=OrderSide.BUY,
                quantity=Decimal(10), order_kind="market", broker_order_id="77",
                status=PARTIAL if filled else SUBMITTED, filled_qty=Decimal(filled),
                avg_fill_price=Decimal(100) if filled else None,
                created_at_utc=now, updated_at_utc=now, mode=TradingMode.PAPER,
            )
        )
        yield Desk(store)
    finally:
        await store.close()


async def test_shares_filled_before_the_cancellation_are_recorded(tmp_path: Path) -> None:
    async with open_order(tmp_path / "c.db", filled=2) as desk:
        desk.broker.lists(CANCELLED, 3)
        cancelled = await desk.engine.request_cancel("k")
        assert (cancelled.status, cancelled.filled_qty) == (CANCELLED, 3)
        # The list may lag behind the fills, so it is not final within the first minute.
        assert cancelled.final_fill_unknown
        desk.broker.lists(CANCELLED, 4)
        await desk.engine.reconcile_open_orders(now_utc=a_minute_later())
        assert await desk.state() == (CANCELLED, 4, Decimal(101))
        assert not (await desk.order()).final_fill_unknown
        # A slower reconciliation that read an older list comes too late.
        assert not await desk.store.settle_cancel(
            "k", status=CANCELLED, filled_qty=Decimal(2), avg_fill_price=None, final=False
        )
        assert await desk.state() == (CANCELLED, 4, Decimal(101))


async def test_confirmed_cancelled_shares_make_the_fill_final_at_once(tmp_path: Path) -> None:
    async with open_order(tmp_path / "c.db") as desk:
        desk.broker.lists(CANCELLED, 4, cancelled_qty=Decimal(6))
        assert not (await desk.engine.request_cancel("k")).final_fill_unknown


async def test_order_that_filled_completely_is_not_called_cancelled(tmp_path: Path) -> None:
    async with open_order(tmp_path / "c.db") as desk:
        desk.broker.lists(FILLED, 10)
        assert (await desk.engine.request_cancel("k")).status is FILLED
        assert "order_filled" in [event.kind for event in desk.alerts.events]


@pytest.mark.parametrize(
    "problem", ["error", "hang", "not listed", "not cancelled yet", "wrong row", "reused number"]
)
async def test_reconciliation_settles_an_unknown_final_fill(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, problem: str
) -> None:
    monkeypatch.setattr("app.engine.execution._FINAL_FILL_SECONDS", 0.05, raising=False)
    # During a session cancelled orders stay in the check, so the last count depends on the clock.
    monkeypatch.setattr("app.engine.execution.is_regular_market_open", lambda *_: False)
    async with open_order(tmp_path / "c.db", filled=2) as desk:
        broker = desk.broker
        if problem == "error":
            broker.failure = BrokerUnavailableError("no answer")
        elif problem == "hang":
            broker.hangs = True
        elif problem == "not cancelled yet":
            broker.lists(PARTIAL, 3)
        elif problem == "wrong row":
            broker.lists(CANCELLED, 9, ticker="000660")
        elif problem == "reused number":
            broker.lists(CANCELLED, 9, ordered_at=datetime.now(UTC) - timedelta(days=1))
        cancelled = await desk.engine.request_cancel("k")
        assert cancelled.status is CANCELLED
        assert cancelled.filled_qty == (3 if problem == "not cancelled yet" else 2)
        # The missing fill explains the 9 shares in the account. They are no outside trade.
        orders = await desk.store.list_position_orders(KR, mode=TradingMode.PAPER)
        today = exchange_trading_date(KR.exchange, cancelled.created_at_utc)
        bought = purchases_of_position(orders, held=Decimal(9), avg_cost=Decimal(100), today=today)
        assert not isinstance(bought, PeakUnknown)
        with pytest.raises(BrokerRejectedError):
            await desk.engine.request_cancel("k")

        broker.failure, broker.hangs = None, False
        broker.lists(PARTIAL, 1)  # an older page never takes shares back or reopens the order
        await desk.engine.reconcile_open_orders()
        status, filled, _ = await desk.state()
        assert (status, filled) == (CANCELLED, int(cancelled.filled_qty))

        broker.lists(CANCELLED, 5)
        summary = await desk.engine.reconcile_open_orders(now_utc=a_minute_later())
        assert (summary.checked, summary.updated, summary.cancelled) == (1, 1, 1)
        assert await desk.state() == (CANCELLED, 5, Decimal(101))
        assert (await desk.engine.reconcile_open_orders()).checked == 0


async def test_order_day_over_makes_the_listed_fill_final(tmp_path: Path) -> None:
    """A US order that KIS never marks as cancelled. Its orders expire with their session."""
    async with open_order(tmp_path / "c.db") as desk:
        desk.broker.lists(SUBMITTED, 0)
        await desk.engine.request_cancel("k")
        assert (await desk.engine.reconcile_open_orders()).checked == 1
        tomorrow = datetime.now(UTC) + timedelta(days=1)
        assert (await desk.engine.reconcile_open_orders(now_utc=tomorrow)).cancelled == 1
        assert (await desk.engine.reconcile_open_orders(now_utc=tomorrow)).checked == 0


async def test_fill_reported_during_the_cancellation_stays(tmp_path: Path) -> None:
    async with open_order(tmp_path / "c.db") as desk:
        desk.broker.fills_during_cancel = desk.engine
        assert (await desk.engine.request_cancel("k")).status is FILLED
        assert await desk.state() == (FILLED, 10, Decimal(101))
        assert not await desk.store.list_cancels_to_check(mode=TradingMode.PAPER, since=a_minute_later())


async def test_sale_with_unknown_fill_counts_as_an_exit(tmp_path: Path) -> None:
    async with open_order(tmp_path / "c.db") as desk:
        await desk.store.execute_autocommit("UPDATE orders SET side = 'sell'")
        desk.broker.failure = BrokerUnavailableError("no answer")
        await desk.engine.request_cancel("k")
        assert await desk.store.latest_exit_order(KR, mode=TradingMode.PAPER) is not None


async def test_older_database_gains_the_column(tmp_path: Path) -> None:
    async with open_order(tmp_path / "c.db"):
        pass
    async with aiosqlite.connect(tmp_path / "c.db") as conn:
        await conn.execute("ALTER TABLE orders DROP COLUMN final_fill_unknown")
        await conn.commit()
    store = StateStore(tmp_path / "c.db")
    await store.open()
    try:
        order = await store.get_order("k")
        assert order is not None and order.final_fill_unknown is False
    finally:
        await store.close()
