"""A live trailing stop fires on proof only, and never holds up another protective sale."""

from __future__ import annotations

import asyncio
import random
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from app.db.store import StateStore
from app.domain.errors import BrokerRejectedError, OrderResolutionError, RiskRejectedError
from app.domain.models import (
    MarketOrderSpec,
    OrderIntent,
    OrderRecord,
    OrderSide,
    OrderStatus,
    Symbol,
    TradingMode,
)
from app.engine.market_hours import exchange_trading_date, session_close_utc, session_open_utc
from app.engine.risk import compute_idempotency_key
from app.engine.risk_state import compute_open_order_exposure
from app.market.bar_history import BarHistoryService
from app.notifications.base import AlertEvent
from app.scheduler.models import StrategyRunSummary
from app.scheduler.portfolio import RecordedPortfolio
from app.workflow.runner import WorkflowRunner
from tests.test_scheduler import _RecordingNotifier
from tests.test_trailing_stop_simulation import GRAPH, KR, US, App, SimulatedBroker, Stock

THURSDAY = date(2027, 3, 11)
FRIDAY = date(2027, 3, 12)
MONDAY = date(2027, 3, 15)  # New York changed its clocks on Sunday
TUESDAY = date(2027, 3, 16)
BUY, SELL = OrderSide.BUY, OrderSide.SELL


class _FillsEverything(random.Random):
    def random(self) -> float:
        return 0.99


class Desk:
    """Scripted days on the simulated broker, with one app process at a time."""

    def __init__(self, path: Path, *, mode: TradingMode = TradingMode.PAPER) -> None:
        self.path = path
        self.broker = SimulatedBroker(_FillsEverything())
        self.broker.mode = mode
        self.alerts = _RecordingNotifier()
        self.app: App
        self.runs = 0

    def stock(self, symbol: Symbol) -> Stock:
        return self.broker.stocks[symbol]

    @asynccontextmanager
    async def open(self) -> AsyncIterator[Desk]:
        store = StateStore(self.path)
        await store.open()
        try:
            await store.save_workflow(
                workflow_id="two", name="two", schema_version=1, graph_json=GRAPH.model_dump_json()
            )
            await store.upsert_schedule(
                schedule_id="s", workflow_id="two", name="s", enabled=True, interval_seconds=60,
                market_hours_only=False, execution_policy="AUTO",
            )
            self.app = App(store, self.broker)
            self.app.scheduler._notifier = self.alerts
            yield self
        finally:
            await store.close()

    def price(self, symbol: Symbol, at: datetime, price: str, *, high: str | None = None) -> None:
        self.broker.now = at
        self.stock(symbol).move(
            exchange_trading_date(symbol.exchange, at), Decimal(price), high=Decimal(high or price)
        )

    async def order(self, symbol: Symbol, side: OrderSide, quantity: int) -> OrderRecord:
        self.runs += 1
        now = self.broker.now
        order = await self.app.execution.process_intent(
            OrderIntent(
                strategy_id="manual", run_id=f"m{self.runs}", symbol=symbol, side=side,
                quantity=Decimal(quantity), spec=MarketOrderSpec(),
                reference_price=self.stock(symbol).price, created_at_utc=now,
            ),
            now_utc=now,
        )
        await self.settle()
        return order

    async def settle(self) -> None:
        for key, (status, filled, price) in self.broker.unreported.items():
            await self.app.store.update_order_status(
                key, status=status, filled_qty=filled, avg_fill_price=price
            )
        self.broker.unreported.clear()

    def outside(self, symbol: Symbol, side: OrderSide, quantity: int) -> None:
        day = exchange_trading_date(symbol.exchange, self.broker.now)
        self.stock(symbol).trade(side, Decimal(quantity), day, outside=True)

    async def run(self, at: datetime) -> StrategyRunSummary:
        self.broker.now = at
        summary = await self.app.scheduler.execute_schedule("s", now_utc=at)
        await self.settle()
        assert summary.status == "completed", summary
        return summary

    def held(self, symbol: Symbol) -> Decimal:
        return self.stock(symbol).quantity


def opening(symbol: Symbol, day: date) -> datetime:
    return session_open_utc(symbol.exchange, day)


def closing(symbol: Symbol, day: date) -> datetime:
    return session_close_utc(symbol.exchange, day)


def stored(
    key: str, side: OrderSide, quantity: int, at: datetime, *, mode: TradingMode | None, symbol: Symbol = KR,
    status: OrderStatus = OrderStatus.FILLED, filled: int | None = None, before: int | None = None,
    price: int = 100,
) -> OrderRecord:
    fields = {"mode": mode} if mode is not None else {}
    return OrderRecord(
        idempotency_key=key, strategy_id="s", run_id="r", symbol=symbol, side=side,
        quantity=Decimal(quantity), order_kind="market", status=status,
        filled_qty=Decimal(quantity if filled is None else filled), avg_fill_price=Decimal(price),
        reference_price=Decimal(price), held_qty_before=Decimal(before) if before is not None else None,
        created_at_utc=at, updated_at_utc=at, **fields,
    )


# --- Price basis ---------------------------------------------------------------------------------


@pytest.mark.parametrize("symbol", [KR, US])
@pytest.mark.parametrize("restated", [timedelta(hours=-1), timedelta(0), timedelta(minutes=100)])
@pytest.mark.parametrize("todays_bar", [True, False])
async def test_split_never_sells_a_healthy_position(
    tmp_path: Path, symbol: Symbol, restated: timedelta, todays_bar: bool
) -> None:
    """The run on the evening before reads a price from before the 50:1 split.

    The New York clocks change between the purchase and the split.
    """
    async with Desk(tmp_path / "s.db").open() as desk:
        desk.broker.lists_open_session = todays_bar
        bought_at = opening(symbol, FRIDAY)
        desk.price(symbol, bought_at, "100")
        await desk.order(symbol, BUY, 9)
        await desk.run(bought_at + timedelta(minutes=5))
        for hours in (1, 3, 5):  # after the close, while the other market trades
            await desk.run(closing(symbol, FRIDAY) + timedelta(hours=hours))
        await desk.run(opening(symbol, MONDAY) - timedelta(minutes=30))

        split_at = opening(symbol, MONDAY)
        desk.stock(symbol).split(Decimal(50), split_at + restated, credit_in=0)
        for minutes in (0, 10, 99, 101, 200):
            desk.price(symbol, split_at + timedelta(minutes=minutes), "2")
            await desk.run(desk.broker.now)
            assert desk.held(symbol) == 450, minutes

        desk.price(symbol, split_at + timedelta(minutes=210), "1.79")
        await desk.run(desk.broker.now)
        assert desk.held(symbol) == 0


async def test_first_minutes_after_the_clock_change_count(tmp_path: Path) -> None:
    """New York opens at 13:30 UTC on Monday, an hour earlier than on Friday."""
    async with Desk(tmp_path / "s.db").open() as desk:
        desk.price(US, opening(US, FRIDAY), "100")
        await desk.order(US, BUY, 9)
        await desk.run(datetime(2027, 3, 15, 13, 29, tzinfo=UTC))
        desk.price(US, datetime(2027, 3, 15, 13, 30, tzinfo=UTC), "120")
        await desk.run(desk.broker.now)
        desk.price(US, datetime(2027, 3, 15, 13, 45, tzinfo=UTC), "107")
        await desk.run(desk.broker.now)
        assert desk.held(US) == 0


@pytest.mark.parametrize("ratios", [("5", "5"), ("2", "1.5")])
async def test_second_split_missing_from_the_history_is_noticed(
    tmp_path: Path, ratios: tuple[str, str]
) -> None:
    """Found by the simulation: the bars follow the first split and not yet the second."""
    before, after = Decimal(ratios[0]), Decimal(ratios[1])
    async with Desk(tmp_path / "s.db").open() as desk:
        desk.price(KR, opening(KR, THURSDAY), "100")
        await desk.order(KR, BUY, 10)
        first = opening(KR, FRIDAY)
        desk.stock(KR).split(before, first, credit_in=0)
        desk.price(KR, first, str(100 / before))
        await desk.run(first)
        second = opening(KR, MONDAY)
        desk.stock(KR).split(after, second + timedelta(minutes=100), credit_in=0)
        desk.price(KR, second, str(desk.stock(KR).price))
        summary = await desk.run(second)
        assert desk.held(KR) == 10 * before * after
        assert summary.messages == (
            "trailing_stop_unknown:KRX:005930:price_history_unavailable",
        )


async def test_shares_credited_days_after_the_split_price(tmp_path: Path) -> None:
    """Found by the simulation: Korean bonus shares arrive after the price has moved.

    Until then the average cost and the recorded fill are from before the split, and the entry
    day's high came before the purchase.
    """
    async with Desk(tmp_path / "s.db").open() as desk:
        desk.price(KR, opening(KR, FRIDAY), "120")
        desk.price(KR, opening(KR, FRIDAY) + timedelta(hours=1), "100")
        await desk.order(KR, BUY, 10)
        ex_day = opening(KR, MONDAY)
        desk.stock(KR).split(Decimal(2), ex_day, credit_in=2)
        desk.price(KR, ex_day, "50")
        await desk.run(ex_day)
        assert desk.held(KR) == 10
        desk.price(KR, ex_day + timedelta(minutes=5), "44.9")
        await desk.run(desk.broker.now)
        assert desk.held(KR) == 0


# --- An unknown peak concerns one stop only ------------------------------------------------------


async def _one_unknown_one_known(desk: Desk) -> None:
    """KR was bought elsewhere; US by the app at 100, on Friday."""
    desk.price(KR, opening(KR, FRIDAY), "100")
    desk.outside(KR, BUY, 7)
    desk.price(US, opening(US, FRIDAY), "100")
    await desk.order(US, BUY, 9)


async def test_unknown_peak_is_marked_and_other_stops_still_fire(tmp_path: Path) -> None:
    desk = Desk(tmp_path / "s.db")
    async with desk.open():
        await _one_unknown_one_known(desk)
        desk.price(US, opening(US, MONDAY), "89")
        summary = await desk.run(desk.broker.now)
        assert (desk.held(KR), desk.held(US)) == (7, 0)
        assert "trailing_stop_unknown:KRX:005930:no_opening_order" in summary.messages
        (receipt,) = [r for r in await desk.app.store.list_receipts(limit=50) if r.schedule_id == "s"]
        assert receipt.reason_params["trailing_stop_unknown"] == "KRX:005930=no_opening_order"


async def test_operator_hears_of_an_unknown_peak_once_per_position(tmp_path: Path) -> None:
    desk = Desk(tmp_path / "s.db")
    async with desk.open():
        await _one_unknown_one_known(desk)

    def told() -> int:
        return sum(1 for event in desk.alerts.events if event.kind == "trailing_stop_unknown")

    at = opening(US, MONDAY)
    for number in range(4):  # each in a new process
        async with desk.open():
            await desk.run(at + timedelta(minutes=number))
            assert told() == 1
    async with desk.open():
        desk.outside(KR, SELL, 7)
        await desk.run(at + timedelta(minutes=5))
        desk.outside(KR, BUY, 3)
        await desk.run(at + timedelta(minutes=6))
        await desk.run(at + timedelta(minutes=7))
        assert told() == 2


async def test_operator_hears_again_after_the_peak_was_known(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    read = BarHistoryService.load_range
    down = True

    async def load_range(
        self: BarHistoryService, symbol: Symbol, start: date, end: date, **options: bool
    ) -> object:
        if down:
            raise ConnectionError("no answer")
        return await read(self, symbol, start, end, **options)

    async with Desk(tmp_path / "s.db").open() as desk:
        desk.price(KR, opening(KR, FRIDAY), "100")
        await desk.order(KR, BUY, 9)
        monkeypatch.setattr(BarHistoryService, "load_range", load_range)
        at = opening(KR, MONDAY)
        desk.price(KR, at, "100")
        told = []
        for minute, outage in enumerate([True, True, False, True, True]):
            down = outage
            await desk.run(at + timedelta(minutes=minute))
            told.append(sum(e.kind == "trailing_stop_unknown" for e in desk.alerts.events))
        assert told == [1, 1, 1, 2, 2]


class _Broken(_RecordingNotifier):
    async def send(self, event: AlertEvent) -> None:
        raise ConnectionError("chat server is down")


class _Hanging(_RecordingNotifier):
    async def send(self, event: AlertEvent) -> None:
        await asyncio.sleep(3600)


@pytest.mark.parametrize("notifier", [_Broken(), _Hanging()])
async def test_failing_alert_stops_no_sale_and_is_sent_later(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, notifier: _RecordingNotifier
) -> None:
    monkeypatch.setattr("app.scheduler.service._ALERT_TIMEOUT_SECONDS", 0.05, raising=False)
    async with Desk(tmp_path / "s.db").open() as desk:
        await _one_unknown_one_known(desk)
        desk.app.scheduler._notifier = notifier
        desk.price(US, opening(US, MONDAY), "89")
        await desk.run(desk.broker.now)
        assert desk.held(US) == 0
        desk.app.scheduler._notifier = desk.alerts
        await desk.run(desk.broker.now + timedelta(minutes=1))
        assert [event.kind for event in desk.alerts.events] == ["trailing_stop_unknown"]


@pytest.mark.parametrize("failure", ["error", "hang"])
async def test_unreadable_history_of_one_symbol_stops_no_other_sale(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    read = BarHistoryService.load_range

    async def load_range(
        self: BarHistoryService, symbol: Symbol, start: date, end: date, **options: bool
    ) -> object:
        if symbol == US:
            return await read(self, symbol, start, end, **options)
        if failure == "hang":
            await asyncio.sleep(3600)
        raise ConnectionError("no answer")

    async with Desk(tmp_path / "s.db").open() as desk:
        monkeypatch.setattr("app.scheduler.portfolio._SPLIT_CHECK_SECONDS", 0.2)
        desk.app.scheduler._runner = WorkflowRunner(node_timeout_seconds=Decimal(1))
        desk.price(KR, opening(KR, FRIDAY), "100")
        await desk.order(KR, BUY, 9)
        desk.price(US, opening(US, FRIDAY), "100")
        await desk.order(US, BUY, 9)
        monkeypatch.setattr(BarHistoryService, "load_range", load_range)
        desk.price(US, opening(US, MONDAY), "89")
        summary = await desk.run(desk.broker.now)
        assert (desk.held(KR), desk.held(US)) == (9, 0)
        assert "trailing_stop_unknown:KRX:005930:price_history_unavailable" in summary.messages


# --- Orders prove a position only for its own account --------------------------------------------


@pytest.mark.parametrize(
    ("mode", "held", "cost", "reason"),
    [
        (TradingMode.LIVE, 9, 100, None),
        (TradingMode.PAPER, 9, 100, "no_opening_order"),
        (None, 9, 100, None),  # from before the column, and it explains the holding
        (None, 7, 100, "holding_not_explained_by_orders"),
        (None, 9, 135, "holding_not_explained_by_orders"),
        (None, 18, 50, "holding_not_explained_by_orders"),
    ],
)
async def test_paper_orders_say_nothing_about_the_live_account(
    tmp_path: Path, mode: TradingMode | None, held: int, cost: int, reason: str | None
) -> None:
    async with Desk(tmp_path / "s.db", mode=TradingMode.LIVE).open() as desk:
        bought_at = opening(KR, THURSDAY)
        desk.price(KR, bought_at, "100")
        desk.price(KR, opening(KR, FRIDAY), "140", high="150")
        await desk.app.store.insert_order(stored("old", BUY, 9, bought_at, mode=mode))
        stock = desk.stock(KR)
        stock.quantity, stock.cost = Decimal(held), Decimal(cost)
        desk.price(KR, opening(KR, MONDAY), "134.9")
        summary = await desk.run(desk.broker.now)
        if reason is None:
            assert desk.held(KR) == 0  # 10.07% below 150
        else:
            assert desk.held(KR) == held
            assert f"trailing_stop_unknown:KRX:005930:{reason}" in summary.messages


@pytest.mark.parametrize(
    "trades",
    [
        [(BUY, 3)],
        [(SELL, 3)],
        [(SELL, 9), (BUY, 9)],  # the same number of shares, at another cost
    ],
)
async def test_shares_traded_elsewhere_make_the_peak_unknown(
    tmp_path: Path, trades: list[tuple[OrderSide, int]]
) -> None:
    async with Desk(tmp_path / "s.db").open() as desk:
        desk.price(KR, opening(KR, THURSDAY), "100")
        await desk.order(KR, BUY, 9)
        desk.price(KR, opening(KR, FRIDAY), "150")
        desk.price(KR, opening(KR, FRIDAY) + timedelta(hours=1), "134")
        for side, quantity in trades:
            desk.outside(KR, side, quantity)
        left = desk.held(KR)
        summary = await desk.run(desk.broker.now)
        assert desk.held(KR) == left
        assert summary.messages == (
            "trailing_stop_unknown:KRX:005930:holding_not_explained_by_orders",
        )


async def test_unconfirmed_sale_does_not_hide_an_outside_round_trip(tmp_path: Path) -> None:
    """Found by the simulation: today's open order explained the share count, not the cost."""
    async with Desk(tmp_path / "s.db").open() as desk:
        desk.price(KR, opening(KR, THURSDAY), "100")
        await desk.order(KR, BUY, 9)
        desk.price(KR, opening(KR, FRIDAY), "150")
        desk.price(KR, opening(KR, FRIDAY) + timedelta(hours=1), "134")
        desk.outside(KR, SELL, 9)
        desk.outside(KR, BUY, 9)
        desk.stock(KR).trade(SELL, Decimal(2), FRIDAY)
        await desk.app.store.insert_order(
            stored("open", SELL, 2, desk.broker.now, mode=TradingMode.PAPER, filled=0, before=9,
                   status=OrderStatus.SUBMITTED)
        )
        summary = await desk.run(desk.broker.now)
        assert desk.held(KR) == 7
        assert summary.messages == ("trailing_stop_unknown:KRX:005930:order_unconfirmed",)


@pytest.mark.parametrize("status", [OrderStatus.UNKNOWN_SUBMIT, OrderStatus.SUBMITTED])
async def test_unfilled_order_opens_no_position(tmp_path: Path, status: OrderStatus) -> None:
    async with Desk(tmp_path / "s.db").open() as desk:
        at = opening(KR, THURSDAY)
        desk.price(KR, at, "100")
        await desk.app.store.insert_order(
            stored("lost", BUY, 7, at, mode=TradingMode.PAPER, status=status, filled=0, before=0)
        )
        desk.price(KR, opening(KR, FRIDAY), "135", high="150")
        desk.outside(KR, BUY, 7)
        desk.price(KR, opening(KR, MONDAY), "134")
        summary = await desk.run(desk.broker.now)
        assert desk.held(KR) == 7
        assert summary.messages == ("trailing_stop_unknown:KRX:005930:order_unconfirmed",)


@pytest.mark.parametrize(
    ("mode", "counts"), [(TradingMode.LIVE, True), (None, True), (TradingMode.PAPER, False)]
)
async def test_other_modes_orders_do_not_restrain_the_live_account(
    tmp_path: Path, mode: TradingMode | None, counts: bool
) -> None:
    """Orders without a mode keep counting: they may belong to this account."""
    async with Desk(tmp_path / "s.db", mode=TradingMode.LIVE).open() as desk:
        at = opening(KR, FRIDAY)
        desk.price(KR, at, "100")
        store = desk.app.store
        portfolio = RecordedPortfolio(desk.broker, store, desk.app.history)
        await store.insert_order(stored("exit", SELL, 5, at, mode=mode))
        assert (await portfolio.last_exit_bar_utc(KR) is not None) is counts

        await store.insert_order(
            stored("lost", BUY, 5, at, mode=mode, status=OrderStatus.UNKNOWN_SUBMIT, filled=0)
        )
        exposure = await compute_open_order_exposure(store, mode=TradingMode.LIVE)
        assert exposure.reserved_buy_symbol(KR.canonical) == (500 if counts else 0)
        assert (await desk.app.execution.reconcile_open_orders(now_utc=at)).checked == int(counts)
        if counts:
            with pytest.raises(RiskRejectedError, match="unresolved_unknown_submit"):
                await desk.order(KR, BUY, 1)
        else:
            await desk.order(KR, BUY, 1)
            assert desk.held(KR) == 1


async def test_live_engine_refuses_to_act_on_a_paper_order(tmp_path: Path) -> None:
    async with Desk(tmp_path / "s.db", mode=TradingMode.LIVE).open() as desk:
        at = opening(KR, FRIDAY)
        desk.price(KR, at, "100")
        store, engine = desk.app.store, desk.app.execution
        paper = TradingMode.PAPER
        await store.insert_order(
            stored("open", BUY, 5, at, mode=paper, status=OrderStatus.SUBMITTED, filled=0)
            .model_copy(update={"broker_order_id": "1"})
        )
        with pytest.raises(BrokerRejectedError, match="another trading mode"):
            await engine.request_cancel("open")
        await store.insert_order(
            stored("lost", BUY, 5, at, mode=paper, status=OrderStatus.UNKNOWN_SUBMIT, filled=0)
        )
        with pytest.raises(OrderResolutionError) as refused:
            await engine.resolve_unknown_submit("lost", reason="x", now_utc=at + timedelta(days=1))
        assert refused.value.code == "order_of_other_trading_mode"

        intent = OrderIntent(
            strategy_id="s", run_id="r", symbol=KR, side=BUY, quantity=Decimal(5),
            spec=MarketOrderSpec(), reference_price=Decimal(100), created_at_utc=at,
        )
        await store.insert_order(stored(compute_idempotency_key(intent), BUY, 5, at, mode=paper))
        with pytest.raises(RiskRejectedError, match="other_trading_mode"):
            await engine.process_intent(intent, now_utc=at)
        assert desk.broker.submitted_orders == []


async def test_engine_stores_the_mode_of_every_order(tmp_path: Path) -> None:
    for mode in (TradingMode.PAPER, TradingMode.LIVE):
        async with Desk(tmp_path / f"{mode.value}.db", mode=mode).open() as desk:
            desk.price(KR, opening(KR, FRIDAY), "100")
            await desk.order(KR, BUY, 1)
            with pytest.raises(RiskRejectedError):
                await desk.order(KR, SELL, 50)
            assert {order.mode for order in await desk.app.store.list_orders()} == {mode}


# --- Found by the simulation ---------------------------------------------------------------------


async def test_history_restated_after_it_was_read_today(tmp_path: Path) -> None:
    """The new shares are still missing, so only a second read shows that prices were restated."""
    async with Desk(tmp_path / "s.db").open() as desk:
        desk.price(KR, opening(KR, FRIDAY), "100")
        await desk.order(KR, BUY, 10)
        ex_day = opening(KR, MONDAY)
        desk.broker.now = ex_day
        desk.stock(KR).move(MONDAY, Decimal(100), high=Decimal(100))
        await desk.run(ex_day)  # reads the history before the broker restates it
        desk.stock(KR).split(Decimal(2), ex_day + timedelta(minutes=5), credit_in=2)
        desk.price(KR, ex_day + timedelta(minutes=10), "50")
        await desk.run(desk.broker.now)
        assert desk.held(KR) == 10


async def test_stop_still_fires_when_the_second_read_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    read = BarHistoryService.load_range

    async def load_range(
        self: BarHistoryService, symbol: Symbol, start: date, end: date, *, refresh: bool = False
    ) -> object:
        if refresh:
            raise ConnectionError("no answer")
        return await read(self, symbol, start, end)

    monkeypatch.setattr(BarHistoryService, "load_range", load_range)
    async with Desk(tmp_path / "s.db").open() as desk:
        desk.price(KR, opening(KR, THURSDAY), "100")
        await desk.order(KR, BUY, 10)
        desk.price(KR, opening(KR, FRIDAY), "150")
        desk.price(KR, opening(KR, MONDAY), "134")
        await desk.run(desk.broker.now)
        assert desk.held(KR) == 0


async def test_price_paid_today_counts_without_a_quote(tmp_path: Path) -> None:
    """A purchase by hand between two runs is evidence of a price that no run read."""
    async with Desk(tmp_path / "s.db").open() as desk:
        desk.price(KR, opening(KR, FRIDAY), "100")
        await desk.order(KR, BUY, 5)
        desk.price(KR, opening(KR, MONDAY), "100")
        await desk.run(desk.broker.now)
        desk.price(KR, opening(KR, MONDAY) + timedelta(minutes=5), "120")
        await desk.order(KR, BUY, 5)
        desk.price(KR, opening(KR, MONDAY) + timedelta(minutes=10), "107")
        await desk.run(desk.broker.now)
        assert desk.held(KR) == 0
