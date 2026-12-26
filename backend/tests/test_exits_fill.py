"""Sales of a strategy fill: how they are priced, followed up and never sent twice."""

from __future__ import annotations

import asyncio
import contextlib
import random
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from app.backtest.engine import BacktestEngine
from app.db.store import StateStore
from app.domain.errors import BrokerRejectedError, BrokerUnavailableError
from app.domain.models import (
    AccountSnapshot,
    ApprovedOrder,
    BrokerOrderAck,
    BrokerOrderFill,
    LimitOrderSpec,
    MarketOrderSpec,
    OrderIntent,
    OrderRecord,
    OrderSide,
    OrderStatus,
    Position,
    Quote,
    Symbol,
    TradingMode,
)
from app.engine.execution import EXPIRED_WITH_SESSION, ExecutionEngine
from app.engine.order_pricing import order_for_exchange, to_price_step
from app.engine.risk import RiskManager
from app.scheduler.service import StrategyScheduler
from app.workflow.models import WorkflowGraph
from tests.test_formula_and_volatility_nodes import bars
from tests.test_scheduler import _FakePaperBroker, _RecordingNotifier, _risk_config

D = Decimal
NOTHING, TEN, HUNDRED = D(0), D(10), D(100)
KR, US = Symbol.parse("KRX:005930"), Symbol.parse("NASDAQ:AAPL")
BUY, SELL = OrderSide.BUY, OrderSide.SELL
# Wednesday 16 December 2026 at 10:00, in New York and in Seoul.
OPEN = {US: datetime(2026, 12, 16, 15, 0, tzinfo=UTC), KR: datetime(2026, 12, 16, 1, 0, tzinfo=UTC)}


# --- Prices -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("symbol", "price", "down", "up"),
    [
        (KR, "1999.4", "1999", "2000"), (KR, "4999", "4995", "5000"), (KR, "19999", "19990", "20000"),
        (KR, "23456", "23450", "23500"), (KR, "70123", "70100", "70200"),
        (KR, "200100", "200000", "200500"), (KR, "712345", "712000", "713000"),
        (US, "199.999", "199.99", "200.00"), (US, "0.12345", "0.1234", "0.1235"),
    ],
)  # fmt: skip
def test_prices_move_to_a_step_that_the_exchange_accepts(
    symbol: Symbol, price: str, down: str, up: str
) -> None:
    assert (to_price_step(symbol, D(price), "down"), to_price_step(symbol, D(price), "up")) == (D(down), D(up))


def intent(symbol: Symbol, side: OrderSide, quantity: int = 10, limit: str | None = None,
           price: str = "100", run: str = "sc-1") -> OrderIntent:
    return OrderIntent(
        strategy_id="wf", run_id=run, symbol=symbol, side=side, quantity=D(quantity),
        spec=LimitOrderSpec(limit_price=D(limit)) if limit else MarketOrderSpec(),
        reference_price=D(price), created_at_utc=OPEN[symbol],
    )


@pytest.mark.parametrize(
    ("order", "last", "cash", "limit"),
    [
        (intent(KR, SELL), "70000", None, None),
        (intent(US, SELL), "200", None, "194.00"),
        (intent(US, BUY), "200", "100000", "202.00"),
        # The limit never asks for more cash than there is, nor less than the last price.
        (intent(US, BUY), "200", "2010", "201.00"),
        (intent(US, BUY), "200", "1500", "200"),
        # KIS reserves a KR market buy at the upper price limit, up to 1.86 times the last price.
        (intent(KR, BUY), "70000", "1400000", None),
        (intent(KR, BUY), "70000", "900000", "70700"),
        (intent(KR, BUY, limit="70123"), "70000", None, "70100"),
        (intent(US, SELL, limit="70.123"), "70", None, "70.13"),
    ],
)
def test_an_order_is_what_its_exchange_takes(
    order: OrderIntent, last: str, cash: str | None, limit: str | None
) -> None:
    sent = order_for_exchange(order, last_price=D(last), cash=D(cash) if cash else None)
    found = sent.spec.limit_price if isinstance(sent.spec, LimitOrderSpec) else None
    assert found == (D(limit) if limit else None)


# --- A broker whose orders fill as told -------------------------------------


@dataclass
class Working:
    order: ApprovedOrder
    number: str
    at: datetime
    filled: Decimal = NOTHING
    cancelled: bool = False

    @property
    def rest(self) -> Decimal:
        return D(0) if self.cancelled else self.order.intent.quantity - self.filled


@dataclass
class Exchange(_FakePaperBroker):
    now: datetime
    price: Decimal = HUNDRED
    held: Decimal = TEN
    symbol: Symbol = US
    liquid: bool = False
    book: list[Working] = field(default_factory=list)
    fail: set[str] = field(default_factory=set)

    def match(self, most: Decimal | None = None) -> None:
        """Fill what the price allows, at most `most` shares."""
        for item in self.book:
            spec, side = item.order.intent.spec, item.order.intent.side
            if isinstance(spec, LimitOrderSpec) and (
                self.price < spec.limit_price if side is SELL else self.price > spec.limit_price
            ):
                continue
            size = item.rest if most is None else min(item.rest, most)
            item.filled += size
            self.held += size if side is BUY else -size
        assert self.held >= 0, "sold more than the account holds"

    async def get_quote(self, symbol: Symbol) -> Quote:
        return Quote(symbol=symbol, last_price=self.price, currency=symbol.exchange.currency,
                     volume=1, as_of_utc=self.now)

    async def get_account_snapshot(self) -> AccountSnapshot:
        account = await _FakePaperBroker(self.price).get_account_snapshot()
        position = Position(symbol=self.symbol, quantity=self.held, avg_cost=D(100),
                            last_price=self.price, currency=self.symbol.exchange.currency)
        return account.model_copy(update={"positions": (position,) if self.held else ()})

    async def submit_order(self, order: ApprovedOrder) -> BrokerOrderAck:
        if "crash" in self.fail:
            raise asyncio.CancelledError
        self.book.append(Working(order, str(100 + len(self.book)), self.now))
        if self.liquid:
            self.match()
        return BrokerOrderAck(broker_order_id=self.book[-1].number, status=OrderStatus.SUBMITTED,
                              submitted_at_utc=self.now)

    async def cancel_order(self, symbol: Symbol, broker_order_id: str) -> BrokerOrderAck:
        [item] = [w for w in self.book if w.number == broker_order_id]
        if "cancel" in self.fail or item.rest == 0:
            raise BrokerRejectedError("cannot cancel")
        item.cancelled = True
        if "cancel answer" in self.fail:
            raise BrokerUnavailableError("no answer")
        return BrokerOrderAck(broker_order_id="c", status=OrderStatus.CANCELLED, submitted_at_utc=self.now)

    async def list_order_fills(
        self, *, start_date_utc: datetime, end_date_utc: datetime, overseas: bool = False,
        require_complete: bool = False,
    ) -> tuple[BrokerOrderFill, ...]:
        if "list" in self.fail:
            raise BrokerUnavailableError("no list")
        status = {
            True: OrderStatus.CANCELLED, False: OrderStatus.SUBMITTED,
        }
        return tuple(
            BrokerOrderFill(
                broker_order_id=w.number, symbol=w.order.intent.symbol, side=w.order.intent.side,
                order_qty=w.order.intent.quantity, filled_qty=w.filled, remaining_qty=w.rest,
                avg_fill_price=self.price if w.filled else None, ordered_at_utc=w.at,
                status=OrderStatus.FILLED if w.filled == w.order.intent.quantity
                else OrderStatus.PARTIALLY_FILLED if w.filled and not w.cancelled else status[w.cancelled],
                as_of_utc=self.now,
            )
            for w in self.book
        )


class Desk:
    def __init__(self, store: StateStore, symbol: Symbol) -> None:
        self.store = store
        self.market = Exchange(OPEN[symbol], symbol=symbol)
        self.alerts = _RecordingNotifier()
        self.restart()

    def restart(self) -> None:
        self.engine = ExecutionEngine(
            self.market, RiskManager(_risk_config()), self.store, notifier=self.alerts
        )
        self.scheduler = StrategyScheduler(
            store=self.store, broker=self.market, execution=self.engine, notifier=self.alerts
        )

    async def sell(self, quantity: int = 10, run: str = "sc-1") -> OrderRecord:
        order = intent(self.market.symbol, SELL, quantity, price=str(self.market.price), run=run)
        return await self.engine.process_intent(order, now_utc=self.market.now)

    async def later(self, minutes: float = 2) -> int:
        """What the scheduler does between two runs. Returns the sales sent by it."""
        await self.wait(minutes)
        await self.engine.reconcile_open_orders(now_utc=self.market.now)
        await self.engine.follow_up_exits(now_utc=self.market.now)
        runs = await self.scheduler.finish_exits(now_utc=self.market.now)
        return sum(run.orders_submitted for run in runs)

    async def wait(self, minutes: float) -> None:
        self.market.now += timedelta(minutes=minutes)
        await self.store.execute_autocommit(
            "UPDATE orders SET submit_started_at_utc = created_at_utc"  # the engine used the real clock
        )

    def kinds(self) -> list[str]:
        return [event.kind for event in self.alerts.events]


@pytest.fixture
async def desks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[Any]:
    monkeypatch.setattr("app.engine.execution._FINAL_FILL_SECONDS", 0.2)
    monkeypatch.setattr("app.scheduler.service._LEASE_WAIT_SECONDS", 0)
    stores: list[StateStore] = []

    async def make(symbol: Symbol) -> Desk:
        stores.append(StateStore(tmp_path / f"{len(stores)}.db"))
        await stores[-1].open()
        desk = Desk(stores[-1], symbol)
        # "wf" sells the whole position. Without a stored strategy only its own purchases count.
        await desk.store.save_workflow(workflow_id="wf", name="wf", schema_version=1,
                                       graph_json=strategy(symbol, "bearish").model_dump_json())
        return desk

    yield make
    for store in stores:
        await store.close()


# --- Following up -----------------------------------------------------------


async def test_a_us_sale_goes_out_below_the_price_of_now(desks: Any) -> None:
    desk = await desks(US)
    order = intent(US, SELL, price="120")
    desk.market.price = D(100)
    record = await desk.engine.process_intent(order, now_utc=desk.market.now)
    assert (record.order_kind, record.limit_price) == ("limit", D("97.00"))
    assert desk.market.book[0].order.intent.spec == LimitOrderSpec(limit_price=D("97.00"))


async def selling(desk: Desk, quantity: int = 10) -> None:
    """The strategy "wf" holds the shares, wants out, and has sent its sale."""
    await schedule(desk, strategy(desk.market.symbol, "bearish"))
    await desk.sell(quantity)


async def test_a_sale_the_price_fell_through_ends_and_the_strategy_sells_the_rest(desks: Any) -> None:
    desk = await desks(US)
    await selling(desk)
    desk.market.match(D(3))
    desk.market.price = D(90)
    assert await desk.later() == 0
    [first] = desk.market.book
    assert first.cancelled
    # The list shows the cancellation at once. Its fills may still be on their way.
    assert await desk.later(0.5) == 0
    assert await desk.later(1) == 1
    second = desk.market.book[1]
    assert second.order.intent.quantity == 7
    assert second.order.intent.spec == LimitOrderSpec(limit_price=D("87.30"))
    assert await desk.later(0.1) == 0
    desk.market.match()
    assert await desk.later() == 0
    assert (desk.market.held, len(desk.market.book)) == (0, 2)


async def test_a_sale_that_can_still_fill_waits_with_one_alert(desks: Any) -> None:
    for symbol in (KR, US):
        desk = await desks(symbol)
        await desk.sell()
        for _ in range(3):
            assert await desk.later() == 0
        assert len(desk.market.book) == 1 and not desk.market.book[0].cancelled
        assert desk.kinds().count("exit_unfilled") == 1


async def test_nothing_new_is_sold_while_the_final_fill_is_unknown(desks: Any) -> None:
    desk = await desks(US)
    await selling(desk)
    desk.market.price = D(90)
    await desk.wait(2)
    desk.market.fail = {"list"}
    assert await desk.engine.follow_up_exits(now_utc=desk.market.now) == 1
    assert await desk.scheduler.finish_exits(now_utc=desk.market.now) == []
    # Nine of the ten had sold before the cancellation. The broker says so later.
    [item] = desk.market.book
    desk.market.fail = set()
    assert item.cancelled
    item.filled, desk.market.held = D(9), D(1)
    assert await desk.later() == 1
    assert desk.market.book[1].order.intent.quantity == 1


@pytest.mark.parametrize("failure", ["cancel", "cancel answer", "crash"])
async def test_a_failure_in_the_middle_neither_loses_nor_repeats_the_sale(
    desks: Any, failure: str
) -> None:
    desk = await desks(US)
    await selling(desk)
    desk.market.price = D(90)
    if failure == "crash":
        await desk.later()
        desk.market.fail = {failure}
        with pytest.raises(asyncio.CancelledError):
            await desk.later()
    else:
        desk.market.fail = {failure}
        assert await desk.later() == 0
    desk.market.fail = set()
    desk.restart()
    if failure == "crash":
        # Whether the new order reached the broker is unknown until its list has said no twice.
        await desk.scheduler.recover()
        assert "order_unknown_submit" in desk.kinds()
        await desk.later(1)
        assert [w for w in desk.market.book if not w.cancelled] == []
    for _ in range(6):
        await desk.later()
    sold = [w for w in desk.market.book if not w.cancelled]
    assert [w.order.intent.quantity for w in sold] == [10]


async def test_the_full_stop_leaves_an_open_sale_alone(desks: Any) -> None:
    desk = await desks(US)
    await desk.sell()
    desk.market.price = D(90)
    await desk.store.set_kill_switch(active=True, reason="test")
    assert await desk.later() == 0
    assert not desk.market.book[0].cancelled


async def test_a_sale_a_person_placed_or_cancelled_is_left_alone(desks: Any) -> None:
    desk = await desks(US)
    await schedule(desk, strategy(US, "bearish"))
    by_hand = intent(US, SELL, 5, run="manual-1").model_copy(update={"strategy_id": "manual"})
    await desk.engine.process_intent(by_hand, now_utc=desk.market.now)
    exit_order = await desk.sell(5)
    desk.market.price = D(90)
    desk.market.fail = {"cancel"}
    assert await desk.later() == 0
    desk.market.fail = set()
    await desk.store.execute_autocommit("UPDATE orders SET created_at_utc = created_at_utc")
    await desk.engine.request_cancel(exit_order.idempotency_key)
    assert await desk.later() == 0
    assert await desk.later() == 0
    assert "sale_withheld" in desk.kinds()
    assert [w.cancelled for w in desk.market.book] == [False, True]


async def test_yesterdays_unfilled_sale_ends_and_does_not_block_todays(desks: Any) -> None:
    desk = await desks(KR)
    order = await desk.sell()
    desk.market.now += timedelta(days=1)
    # Even before the broker's list is read.
    again = await desk.sell(run="sc-2")
    assert again.status is OrderStatus.SUBMITTED
    await desk.engine.reconcile_open_orders(now_utc=desk.market.now)
    ended = await desk.store.get_order(order.idempotency_key)
    assert (ended.status, ended.rejection_reason) == (OrderStatus.CANCELLED, EXPIRED_WITH_SESSION)
    assert "exit_expired_unfilled" in desk.kinds()


@pytest.mark.parametrize("seed", range(40))
async def test_random_failures_never_oversell_and_the_sale_completes(desks: Any, seed: int) -> None:
    rng = random.Random(seed)
    desk = await desks(US)
    desk.market.held = D(1000)
    # The strategy bought 100 of the 1000.
    graph = strategy(US, "bearish").model_dump(mode="json")
    graph["nodes"][2]["config"]["own_shares_only"] = True
    await schedule(desk, WorkflowGraph.model_validate(graph))
    yesterday = OPEN[US] - timedelta(days=1)
    await desk.store.insert_order(OrderRecord(
        idempotency_key="bought", strategy_id="wf", run_id="sc-0", symbol=US, side=BUY, quantity=D(100),
        order_kind="market", status=OrderStatus.FILLED, filled_qty=D(100), avg_fill_price=D(100),
        held_qty_before=D(900), broker_order_id="1", created_at_utc=yesterday, updated_at_utc=yesterday,
        mode=TradingMode.PAPER,
    ))  # fmt: skip
    await desk.sell(100)
    for _ in range(12):
        desk.market.price = max(D(20), desk.market.price * D(rng.choice(["0.9", "0.95", "1", "1.04"])))
        desk.market.fail = set(rng.sample(["cancel", "cancel answer", "list"], rng.choice([0, 0, 1])))
        if rng.random() < 0.5:
            desk.market.match(D(rng.randint(1, 30)))
        if rng.random() < 0.2:
            desk.restart()
        with contextlib.suppress(BrokerUnavailableError):
            await desk.later()
        assert desk.market.held >= 900
    desk.market.fail = set()
    for _ in range(8):
        await desk.later()
        desk.market.match()
    assert desk.market.held == 900


# --- The next run -----------------------------------------------------------


def strategy(symbol: Symbol, direction: str, order_kind: str = "market") -> WorkflowGraph:
    return WorkflowGraph.model_validate({
        "id": "wf", "name": "wf",
        "nodes": [
            {"id": "px", "type": "ohlcv_data", "config": {"symbol": symbol.model_dump(mode="json"), "lookback": 2}},
            {"id": "c", "type": "condition_filter", "config": {
                "left_node_id": "px", "left_field": "latest_close", "operator": "gt", "threshold": "1",
                "emit_direction": direction}},
            {"id": "s", "type": "position_sizer", "config": {
                "signal_node_id": "c", "sizing_mode": "fixed_qty", "fixed_quantity": "14",
                "own_shares_only": False}},
            {"id": "o", "type": "order_intent", "config": {"source_node_id": "s", "order_kind": order_kind}},
        ],
        "edges": [{"id": "a", "source": "px", "target": "c"}, {"id": "b", "source": "c", "target": "s"},
                  {"id": "d", "source": "s", "target": "o"}],
    })  # fmt: skip


async def schedule(desk: Desk, graph: WorkflowGraph, policy: str = "AUTO") -> None:
    await desk.store.save_workflow(workflow_id="wf", name="wf", schema_version=1,
                                   graph_json=graph.model_dump_json())
    await desk.store.upsert_schedule(schedule_id="s", workflow_id="wf", name="s", enabled=True,
                                     interval_seconds=60, market_hours_only=True, execution_policy=policy)


async def run(desk: Desk) -> int:
    desk.market.now += timedelta(minutes=1)
    summary = await desk.scheduler.execute_schedule("s", now_utc=desk.market.now)
    assert summary.halted_reason is None, summary.messages
    return summary.intents_emitted


@pytest.mark.parametrize("symbol", [KR, US])
async def test_an_open_order_is_neither_repeated_nor_bought_twice(desks: Any, symbol: Symbol) -> None:
    for direction, quantity in (("bearish", 10), ("bullish", 4)):
        desk = await desks(symbol)
        await schedule(desk, strategy(symbol, direction, "limit"))
        assert [await run(desk) for _ in range(3)] == [1, 0, 0]
        [sent] = desk.market.book
        assert sent.order.intent.quantity == quantity
        # Purchases keep the saved choice; a KR sale is a market order whatever was saved.
        assert isinstance(sent.order.intent.spec, LimitOrderSpec) is (symbol is US or direction == "bullish")


async def test_shares_in_another_sale_do_not_hold_up_the_rest(desks: Any) -> None:
    desk = await desks(KR)
    await desk.engine.process_intent(
        intent(KR, SELL, 4, limit="200", run="manual").model_copy(update={"strategy_id": "manual"}),
        now_utc=desk.market.now,
    )
    await schedule(desk, strategy(KR, "bearish"))
    assert await run(desk) == 1
    assert desk.market.book[-1].order.intent.quantity == 6
    assert await run(desk) == 0


async def test_an_exit_first_takes_back_the_open_purchase(desks: Any) -> None:
    desk = await desks(KR)
    await schedule(desk, strategy(KR, "bullish", "limit"))
    desk.market.price = D(100)
    await run(desk)
    await schedule(desk, strategy(KR, "bearish"))
    await run(desk)
    bought, sold = desk.market.book
    assert bought.cancelled and sold.order.intent.side is SELL and sold.order.intent.quantity == 10


async def test_a_rebalance_does_not_sell_the_same_drift_twice(desks: Any) -> None:
    desk = await desks(KR)
    desk.market.price, desk.market.held = D(100000), D(20)
    graph = WorkflowGraph.model_validate({
        "id": "wf", "name": "wf", "nodes": [{"id": "r", "type": "rebalance_allocator", "config": {
            "target_weights": {KR.canonical: "0.1"}, "order_kind": "limit", "own_shares_only": False}}],
    })  # fmt: skip
    await schedule(desk, graph)
    assert [await run(desk) for _ in range(3)] == [1, 0, 0]
    [sent] = desk.market.book
    assert (sent.order.intent.quantity, sent.order.intent.spec) == (10, MarketOrderSpec())


async def test_a_waiting_proposal_is_not_repeated_but_never_stops_an_automatic_exit(desks: Any) -> None:
    desk = await desks(KR)
    await schedule(desk, strategy(KR, "bearish"), "APPROVAL_REQUIRED")
    assert [await run(desk) for _ in range(2)] == [1, 0]
    await schedule(desk, strategy(KR, "bearish"))
    assert await run(desk) == 1
    assert len(desk.market.book) == 1


async def test_a_backtest_sells_at_the_next_open_as_a_scheduled_run_does() -> None:
    """The saved strategy asks for limit orders, and the price gaps down past the signal's close."""
    closes = [D(100), D(101), D(102), D(80), D(70), D(60)]
    graph = strategy(KR, "bullish", "limit").model_dump(mode="json")
    graph["nodes"][1]["config"] |= {"operator": "gt", "threshold": "90", "else_direction": "bearish"}
    result = await BacktestEngine().run(WorkflowGraph.model_validate(graph), bars(closes))
    assert [(f.side, f.fill_price.to_integral_value()) for f in result.fills][-1] == (SELL, D(70))
    assert [r for r in result.rejected_orders if r.side is SELL] == []
