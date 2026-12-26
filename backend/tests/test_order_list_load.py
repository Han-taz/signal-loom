"""Stops beside the broker's order list: it is long, slow or down, and none of that may hold a stop up.

Each part is a finding of the third review. The real `KISAdapter` reads a server that pages and filters
like KIS on a paper account.
"""

from __future__ import annotations

import asyncio
from collections import Counter
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.brokers.base import is_yielding_to_foreground
from app.brokers.kis.adapter import KISAdapter, KISCredentials
from app.db.share_records import ShareRecords
from app.db.store import StateStore
from app.domain.errors import BrokerRejectedError, OrderResolutionError
from app.domain.models import MarketOrderSpec, OrderIntent, OrderSide, Symbol, TradingMode
from app.engine.execution import ExecutionEngine
from app.engine.risk import RiskManager
from app.market.bar_history import BarHistoryService
from app.scheduler import service
from app.scheduler.order_list import OrderList, Reach
from app.scheduler.ownership import OwnershipService
from app.scheduler.service import StrategyScheduler
from tests.shared_account import DAYS, KR, US, Desk, state_shares, strategy
from tests.test_scheduler import _FakePaperBroker, _RecordingNotifier, _risk_config
from tests.test_shared_account import bought, desk, left, open_sale

__all__ = ["desk"]  # the fixture

D = Decimal
BUY, SELL = OrderSide.BUY, OrderSide.SELL
STOP = {"stop_loss_pct": "0.05"}
NOW = datetime(2026, 12, 16, 5, tzinfo=UTC)
WATCHED = [Symbol.parse(f"KRX:{number:06d}") for number in range(100, 120)]
MINUTE = timedelta(minutes=1)


@pytest.fixture
async def store() -> AsyncIterator[StateStore]:
    found = StateStore(Path(":memory:"))
    await found.open()
    yield found
    await found.close()


def told(desk: Desk, kind: str) -> list[str]:
    return [event.message for event in desk.alerts.events if event.kind == kind]


async def status_of(desk: Desk) -> tuple[int, int, str]:
    [found] = await desk.scheduler.ownership.records.statuses("wf")
    return int(found.bought), int(found.guarded), found.reason


# --- 1. A long list ----------------------------------------------------------------


class KisServer:
    """`per_day` orders of other programs on every weekday, 15 on a page, newest first."""

    def __init__(self, per_day: int, stocks: list[str]) -> None:
        self.per_day, self.stocks = per_day, stocks
        self.requests: list[tuple[str, date, date]] = []
        self.fails_after: int | None = None

    def _rows(self, first: date, last: date, stock: str) -> list[dict[str, str]]:
        days = [first + timedelta(days=n) for n in range((last - first).days + 1)]
        return [
            {
                "odno": f"{n + 1:010d}", "ord_dt": f"{day:%Y%m%d}", "ord_tmd": "100000", "pdno": name,
                "sll_buy_dvsn_cd": "02", "ord_qty": "1", "tot_ccld_qty": "1", "rmn_qty": "0", "avg_prvs": "1000",
            }
            for day in reversed(days) if day.weekday() < 5
            for n in reversed(range(self.per_day))
            if (name := self.stocks[n % len(self.stocks)]) and stock in ("", name)
        ]  # fmt: skip

    async def answer(self, request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("tokenP"):
            return httpx.Response(200, json={"access_token": "t", "expires_in": 86400})
        if self.fails_after is not None and len(self.requests) >= self.fails_after:
            return httpx.Response(200, json={"rt_cd": "1", "msg_cd": "X", "msg1": "down"})
        asked = request.url.params
        first, last = (
            datetime.strptime(asked[key], "%Y%m%d").replace(tzinfo=UTC).date()
            for key in ("INQR_STRT_DT", "INQR_END_DT")
        )
        self.requests.append((asked["PDNO"], first, last))
        rows, at = self._rows(first, last, asked["PDNO"]), int(asked["CTX_AREA_FK100"] or 0)
        body = {"rt_cd": "0", "output1": rows[at : at + 15], "ctx_area_fk100": str(at + 15),
                "ctx_area_nk100": str(at + 15)}  # fmt: skip
        return httpx.Response(200, headers={"tr_cont": "M" if at + 15 < len(rows) else "D"}, json=body)


def kis(server: KisServer, store: StateStore) -> KISAdapter:
    return KISAdapter(
        mode=TradingMode.PAPER, store=store, rate_limit_tps=100000,
        credentials=KISCredentials(app_key="k", app_secret="s", account_no="12345678"),
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(server.answer)),
    )  # fmt: skip


def ownership(broker: KISAdapter, store: StateStore) -> OwnershipService:
    return OwnershipService(store, broker, BarHistoryService(broker, store), _RecordingNotifier())


@pytest.mark.parametrize(
    ("elsewhere", "first", "again"),
    [(["900001", "900002", "900003"], 80, 7), ([WATCHED[0].ticker], 250, 7)],
    ids=["on other stocks", "on a watched stock"],
)
async def test_a_hundred_outside_orders_a_day_stay_readable(
    store: StateStore, elsewhere: list[str], first: int, again: int
) -> None:
    """At 0.8 requests a second with twenty stocks. 250 requests are five minutes, once."""
    server = KisServer(100, elsewhere)
    service_ = ownership(kis(server, store), store)
    while not await service_.read_lists(WATCHED, NOW):
        assert len(server.requests) <= first
    assert len(server.requests) <= first
    known = await ShareRecords(store, TradingMode.PAPER).listed_orders(symbol=WATCHED[0], since=NOW - timedelta(days=30))
    assert len(known) == (0 if len(elsewhere) == 3 else 22 * 100)
    server.requests.clear()
    assert await service_.read_lists(WATCHED, NOW + 5 * MINUTE)
    assert len(server.requests) <= again
    assert {since for _, since, _ in server.requests} == {NOW.date()}, "no day that has ended is read again"


@pytest.mark.parametrize("fails_after", [13, 40, 100])
async def test_a_read_that_was_cut_off_goes_on_where_it_stopped(store: StateStore, fails_after: int) -> None:
    server = KisServer(100, [KR.ticker])
    lists = OrderList(kis(server, store), ShareRecords(store, TradingMode.PAPER))
    since = NOW.date() - timedelta(days=30)
    server.fails_after = fails_after
    assert await lists.read("kr", symbol=KR, since=since, now=NOW) is Reach.NO_ANSWER
    # A new process, half a minute later.
    server.fails_after = None
    lists = OrderList(kis(server, store), ShareRecords(store, TradingMode.PAPER))
    assert await lists.read("kr", symbol=KR, since=since, now=NOW + MINUTE) is Reach.COMPLETE
    assert len(server.requests) <= 200, "160 for the pages and the weekends, and one part twice"
    assert len(await ShareRecords(store, TradingMode.PAPER).listed_orders(symbol=KR)) == 2200 + 100


async def test_a_sale_that_cannot_wait_for_a_long_list_does_not_stop_its_reader(
    store: StateStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every half minute the sale gives up on a list that takes longer. The reader beside the loop
    must still get through, or the sale would wait for ever."""
    server = KisServer(300, [KR.ticker])
    broker = kis(server, store)
    records = ShareRecords(store, TradingMode.PAPER)
    today = NOW.date()
    assert await OrderList(broker, records).read("kr", symbol=KR, since=today, now=NOW) is Reach.COMPLETE
    real = server.answer

    async def slow(request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(0.01)
        return await real(request)

    monkeypatch.setattr(server, "answer", slow)
    broker = kis(server, store)
    for turn in range(1, 4):
        now = NOW + turn * timedelta(seconds=30)
        assert await OrderList(broker, records).read("kr", symbol=KR, since=today, now=now, seconds=0.05) is Reach.NO_ANSWER
    assert await OrderList(broker, records).read("kr", symbol=KR, since=today, now=now) is Reach.COMPLETE


async def test_two_readers_keep_what_the_other_one_read(store: StateStore) -> None:
    """A sale asks for today while the older days are read beside the loop."""
    server = KisServer(100, [KR.ticker])
    records = ShareRecords(store, TradingMode.PAPER)
    beside, sale = (OrderList(kis(server, store), records) for _ in range(2))
    since = NOW.date() - timedelta(days=9)
    assert await sale.read("kr", symbol=KR, since=NOW.date(), now=NOW) is Reach.COMPLETE
    await asyncio.gather(*(
        lists.read("kr", symbol=KR, since=first, now=NOW + MINUTE)
        for lists, first in ((beside, since), (sale, NOW.date()), (sale, NOW.date()))
    ))
    state = await records.list_state("kr", symbol=KR, now=NOW + MINUTE)
    assert (state.covered_from, state.read_at_utc) == (since, NOW + MINUTE)


async def test_a_sale_asks_for_its_own_stock_only(store: StateStore) -> None:
    server = KisServer(1000, ["900001"])
    lists = OrderList(kis(server, store), ShareRecords(store, TradingMode.PAPER))
    assert await lists.read("kr", symbol=KR, since=NOW.date(), now=NOW) is Reach.COMPLETE
    assert [stock for stock, _, _ in server.requests] == [KR.ticker]


async def test_a_paper_account_cannot_ask_for_one_us_stock(store: StateStore) -> None:
    broker = kis(KisServer(0, []), store)
    assert broker.lists_one_stock(overseas=False) and not broker.lists_one_stock(overseas=True)
    with pytest.raises(ValueError, match="all stocks only"):
        await broker.list_order_fills(start_date_utc=NOW, end_date_utc=NOW, overseas=True, symbol=US)


async def test_a_day_that_is_too_long_for_one_call_leaves_the_single_stocks(store: StateStore) -> None:
    server = KisServer(1600, ["900001"])
    service_ = ownership(kis(server, store), store)
    assert await service_.read_lists(WATCHED, NOW)
    server.requests.clear()
    assert await service_.read_lists(WATCHED, NOW + 5 * MINUTE)
    assert len(server.requests) == len(WATCHED) and not await service_.lists_down(NOW + timedelta(hours=1))


async def test_the_open_orders_are_found_without_reading_the_orders_of_others(desk: Desk) -> None:
    """Reconciliation runs in the loop of the stops, every 30 seconds while an order is open."""
    asked: list[dict[str, Any]] = []
    real = desk.world.list_order_fills

    async def listed(**options: Any) -> Any:
        asked.append(options)
        return await real(**options)

    desk.world.symbol = KR
    desk.world.move("70000")
    desk.world.now = datetime(2026, 12, 2, 1, tzinfo=UTC)
    await desk.use(strategy("wf", KR))
    desk.world.liquid = False
    await desk.run("wf")
    desk.world.list_order_fills = listed  # type: ignore[method-assign]
    await desk.engine.reconcile_open_orders(now_utc=desk.world.now)
    [only] = asked
    assert (only["symbol"], only["start_date_utc"].date()) == (KR, desk.world.now.date())


# --- 2. A list that fails ------------------------------------------------------------


class ManyStocks(_FakePaperBroker):
    """Twenty stocks of an account that nobody else trades. Every request takes 1.25 seconds."""

    def __init__(self) -> None:
        super().__init__(D(100))
        self.now = datetime(2026, 12, 16, 1, tzinfo=UTC)
        self.asked: Counter[str] = Counter()
        self.price = {symbol: D(100) for symbol in WATCHED}
        self.held = {symbol: D(0) for symbol in WATCHED}
        self.sold: dict[Symbol, datetime] = {}
        self.list_is_low_priority = True

    def _takes(self, what: str, requests: int) -> None:
        self.asked[what] += requests
        self.now += requests * timedelta(seconds=1.25)

    async def get_quote(self, symbol: Symbol) -> Any:
        self._takes("quote", 1)
        found = await super().get_quote(symbol)
        return found.model_copy(update={"last_price": self.price[symbol]})

    async def get_account_snapshot(self) -> Any:
        account = await _FakePaperBroker().get_account_snapshot()
        self._takes("account", 2)
        from app.domain.models import Position

        return account.model_copy(update={"positions": tuple(
            Position(symbol=s, quantity=q, avg_cost=D(100), last_price=self.price[s], currency=s.exchange.currency)
            for s, q in self.held.items() if q
        )})  # fmt: skip

    async def submit_order(self, order: Any) -> Any:
        self._takes("order", 1)
        intent = order.intent
        self.held[intent.symbol] += intent.quantity if intent.side is BUY else -intent.quantity
        if intent.side is SELL:
            self.sold[intent.symbol] = self.now
        ack = await super().submit_order(order)
        return ack.model_copy(update={"broker_order_id": f"9{self.asked['order']}"})

    async def list_order_fills(self, **_: Any) -> Any:
        self.list_is_low_priority = self.list_is_low_priority and is_yielding_to_foreground()
        self._takes("list", 8)
        raise BrokerRejectedError("the list is down")


async def test_a_list_that_fails_delays_no_stop_of_an_account_of_its_own(store: StateStore) -> None:
    broker, alerts = ManyStocks(), _RecordingNotifier()
    engine = ExecutionEngine(broker, RiskManager(_risk_config()), store, notifier=alerts)
    scheduler = StrategyScheduler(store=store, broker=broker, execution=engine, notifier=alerts)
    for symbol in WATCHED:
        graph = strategy(symbol.ticker, symbol, guard=STOP)
        await store.save_workflow(
            workflow_id=graph.id, name=graph.id, schema_version=1, graph_json=graph.model_dump_json()
        )
        await store.upsert_schedule(
            schedule_id=graph.id, workflow_id=graph.id, name=graph.id, enabled=True, interval_seconds=300,
            market_hours_only=True, execution_policy="AUTO",
        )  # fmt: skip
        await scheduler.execute_schedule(graph.id, now_utc=broker.now)
    await store.execute_autocommit("UPDATE orders SET status = 'filled', filled_qty = quantity, avg_fill_price = '100'")
    assert set(broker.held.values()) == {D(10)}
    broker.now += timedelta(days=1)

    async def turns(until: Callable[[], bool], most: timedelta) -> timedelta:
        start, checked = broker.now, broker.now
        while not until() and broker.now - start < most:
            await scheduler.finish_exits(now_utc=broker.now)
            await scheduler.tick_due_schedules(now_utc=broker.now)
            if broker.now - checked >= MINUTE:
                checked = broker.now
                await scheduler.check_shares(now_utc=broker.now)
            broker.now += timedelta(seconds=5)
        return broker.now - start

    broker.asked.clear()
    await turns(lambda: False, timedelta(minutes=20))
    assert broker.asked["list"] <= 8 * 8, "eight failed reads in twenty minutes, not one for each run"
    assert broker.list_is_low_priority
    victim = WATCHED[7]
    broker.price[victim] = D(80)
    # One interval until the run comes, and as long as all twenty runs take.
    assert await turns(lambda: victim in broker.sold, timedelta(hours=1)) <= timedelta(seconds=300 + 60)
    assert not broker.held[victim]
    down = [event for event in alerts.events if event.kind == "order_list_unreadable"]
    assert len(down) == 1 and "손절이 그대로 팝니다" in down[0].message
    assert set(await scheduler.ownership.lists_down(broker.now)) == {"kr"}


async def test_a_failed_list_is_left_alone_for_longer_each_time(desk: Desk) -> None:
    await bought(desk, guard=STOP)
    desk.world.outside_order(BUY, 5)
    desk.world.faults = {"list"}
    asked = 0
    real = desk.world.list_order_fills

    async def count(**options: Any) -> Any:
        nonlocal asked
        asked += 1
        return await real(**options)

    desk.world.list_order_fills = count  # type: ignore[method-assign]
    for _ in range(60):
        await desk.loop(30)
    assert 6 <= asked <= 12, "at most every five minutes in the end"
    assert len(told(desk, "order_list_unreadable")) == 1
    # Others did trade here, so nothing is sold until the list says what.
    desk.world.move("80")
    await desk.loop(300)
    assert left(desk) == (10, 5)
    desk.world.faults = set()
    for _ in range(11):
        await desk.loop(31)
    assert left(desk) == (0, 5)
    assert not await desk.scheduler.ownership.lists_down(desk.world.now)


# --- 3. A purchase older than the list ---------------------------------------------------


async def aged(desk: Desk, days: int) -> None:
    """The first start after the upgrade, with a purchase from `days` ago."""
    placed = desk.world.ours[0]
    placed.at -= timedelta(days=days)
    at = placed.at.isoformat()
    await desk.store.execute_autocommit(
        "UPDATE orders SET created_at_utc = ?, submit_started_at_utc = ?, held_qty_before = NULL", (at, at)
    )
    for table in ("account_looks", "broker_lists", "broker_orders", "share_events", "share_status"):
        await desk.store.execute_autocommit(f"DELETE FROM {table}")
    desk.start()
    await desk.scheduler.recover()


@pytest.mark.parametrize("desk", [KR, US], indirect=True)
@pytest.mark.parametrize("days", [30, 100, 400])
@pytest.mark.parametrize("list_works", [True, False])
async def test_an_old_position_keeps_its_stop_after_the_upgrade(desk: Desk, days: int, list_works: bool) -> None:
    desk.world.move("70000" if desk.world.symbol == KR else "100")
    await bought(desk, guard=STOP)
    await aged(desk, days)
    desk.world.faults = {"bars"} if list_works else {"bars", "list"}
    await desk.loop(60)
    assert "shares_not_protected" not in desk.kinds()
    desk.world.move(desk.world.price * D("0.8"))
    await desk.loop(300)
    assert left(desk) == (0, 0)


async def test_an_old_position_whose_cost_does_not_fit_is_doubtful_and_the_text_says_why(desk: Desk) -> None:
    """All ten may have been sold and others bought, longer ago than the list goes back."""
    await bought(desk, guard=STOP)
    await aged(desk, 100)
    desk.world.cost = D("93")
    desk.world.seen = [(desk.world.now - MINUTE, D(10), D(93), dict(desk.world.owned))]
    await desk.loop(60)
    assert await status_of(desk) == (10, 0, "outside_sale")
    [message] = told(desk, "shares_not_protected")
    assert "앱 밖에서 팔렸는데" not in message and "석 달" in message


# --- 4. An own account with fees, rounding and dividends -----------------------------------


@pytest.mark.parametrize("fee", ["0.00015", "0.0025"])
async def test_a_fee_in_the_average_cost_is_no_trade_of_others(desk: Desk, fee: str) -> None:
    desk.world.fee = D(fee)
    for name in ("wf", "two"):
        await desk.use(strategy(name, US, guard=STOP))
        await desk.loop(120)
        await desk.loop(301)
        statuses = await desk.scheduler.ownership.records.statuses()
        assert {status.reason for status in statuses} == {""}, "not even for the first minutes"
    desk.world.next_day(DAYS[1])
    await desk.loop(300)
    assert "shares_not_protected" not in desk.kinds()
    desk.world.move("80")
    for _ in range(6):
        await desk.loop(61)
    assert left(desk) == (0, 0) and not desk.world.owned["two"]


@pytest.mark.parametrize("desk", [KR], indirect=True)
@pytest.mark.parametrize("fills", [[(3, "5000"), (4, "5010")], [(1, "1000"), (2, "1001")], [(6, "2000"), (7, "2005")]])
async def test_an_average_price_in_whole_won_is_no_trade_of_others(
    desk: Desk, fills: list[tuple[int, str]]
) -> None:
    desk.world.move(fills[0][1])
    real = desk.world.list_order_fills

    async def rounded(**options: Any) -> Any:
        return tuple(
            row.model_copy(update={"avg_fill_price": row.avg_fill_price and row.avg_fill_price.quantize(D(1))})
            for row in await real(**options)
        )

    desk.world.list_order_fills = rounded  # type: ignore[method-assign]
    desk.world.liquid = False
    await desk.use(strategy("wf", KR, quantity=sum(q for q, _ in fills), guard=STOP))
    await desk.run("wf")
    for quantity, price in fills:
        desk.world._fill(desk.world.ours[0], D(quantity), D(price))
        await desk.loop(61)
    await desk.loop(600)
    assert "shares_not_protected" not in desk.kinds()
    desk.world.liquid = True
    desk.world.next_day(DAYS[1])
    desk.world.move(D(fills[0][1]) * D("0.8"))
    await desk.loop(300)
    assert left(desk) == (0, 0)


@pytest.mark.parametrize("extra", [1, 3])
async def test_a_stock_dividend_leaves_the_stop_of_the_shares_that_were_bought(desk: Desk, extra: int) -> None:
    await bought(desk, 20, guard=STOP)
    await desk.loop(300)
    desk.world.dividend(extra)
    for _ in range(15):
        await desk.loop(61)
    assert await status_of(desk) == (20, 20, "")
    assert "critical" not in {e.severity for e in desk.alerts.events if e.kind == "shares_not_protected"}
    desk.world.move("80")
    await desk.loop(300)
    assert left(desk) == (0, extra)


async def test_shares_that_left_without_an_order_are_no_doubt_about_the_others(desk: Desk) -> None:
    """For example moved to another broker."""
    await bought(desk, guard=STOP)
    await desk.loop(300)
    desk.world.trade("wf", SELL, 4)
    for _ in range(15):
        await desk.loop(61)
    # The rule still wants ten, so it bought four again.
    assert await status_of(desk) == (10, 10, "") and [int(p.quantity) for p in desk.world.ours] == [10, 4]
    desk.world.move("80")
    await desk.loop(300)
    assert left(desk) == (0, 0)


@pytest.mark.parametrize("ratio", [2, 5])
async def test_a_split_without_a_price_history_is_no_loss(desk: Desk, ratio: int) -> None:
    """On an account of its own the free shares prove it. The stop must not see an 80% fall."""
    await bought(desk, guard=STOP)
    await desk.loop(300)
    desk.world.faults = {"bars"}
    desk.world.next_day(DAYS[2], split=ratio)
    for _ in range(12):
        await desk.loop(61)
    assert left(desk) == (10 * ratio, 0) and await status_of(desk) == (10 * ratio, 10 * ratio, "")
    desk.world.move(desk.world.price * D("0.8"))
    await desk.loop(300)
    assert left(desk) == (0, 0)


async def test_extra_shares_beside_known_orders_of_others_stay_doubtful(desk: Desk) -> None:
    """The rule for an own account must not reach a shared one: the list may miss a pair."""
    await bought(desk, guard=STOP)
    desk.world.outside_order(BUY, 10)
    await desk.loop(300)
    desk.world.outside_order(SELL, 10, shares_of="wf", unlisted=True)
    desk.world.outside_order(BUY, 12, price="104", unlisted=True)
    for _ in range(15):
        await desk.loop(61)
    assert await status_of(desk) == (10, 0, "outside_sale")
    desk.world.move("80")
    await desk.loop(300)
    assert left(desk) == (0, 22)


async def test_a_check_beside_a_run_does_not_count_its_order_twice(desk: Desk) -> None:
    """The run sells between the start of the check and its reading of the account."""
    await bought(desk, guard=STOP)
    await desk.loop(300)
    await desk.use(strategy("wf", US, quantity=4, guard=STOP))
    started = desk.world.now + timedelta(minutes=5)
    desk.world.now = started
    real = desk.world.get_account_snapshot

    async def later() -> Any:
        desk.world.get_account_snapshot = real  # type: ignore[method-assign]
        desk.world.now += timedelta(seconds=3)
        intent = OrderIntent(
            strategy_id="wf", run_id="sc-1", symbol=US, side=SELL, quantity=D(6), spec=MarketOrderSpec(),
            reference_price=desk.world.price, created_at_utc=started - timedelta(seconds=9),
        )  # fmt: skip
        await desk.engine.process_intent(intent, now_utc=desk.world.now)
        return await real()

    desk.world.get_account_snapshot = later  # type: ignore[method-assign]
    await desk.scheduler.check_shares(now_utc=started)
    for _ in range(3):
        await desk.loop(61)
    assert await status_of(desk) == (4, 4, "")
    assert "shares_not_protected" not in desk.kinds()


# --- 5. Nothing holds the loop up --------------------------------------------------------------


class Forever:
    """Every method waits for ever."""

    def __init__(self, waits: list[str]) -> None:
        self._waits = waits

    def __getattr__(self, name: str) -> Callable[..., Awaitable[None]]:
        async def never(*_: Any, **__: Any) -> None:
            if name == "stop":
                return
            self._waits.append(name)
            await asyncio.Event().wait()

        return never


async def test_work_that_never_ends_stops_no_strategy(store: StateStore, monkeypatch: pytest.MonkeyPatch) -> None:
    """The broker's list, a model, a chat or a website may take minutes. The loop still turns."""

    class Broker(_FakePaperBroker):
        """A class of its own: Python remembers for a class that it can list orders."""

    broker = Broker()
    engine = ExecutionEngine(broker, RiskManager(_risk_config()), store)
    waits: list[str] = []
    never: Any = Forever(waits)
    scheduler = StrategyScheduler(
        store=store, broker=broker, execution=engine, radar=never, shadow_service=never, sleep_digest=never,
        outbox_notifier=never, account_history=never, watches=never, heartbeat_ping_url="http://x",
        tick_seconds=0.05,
    )  # fmt: skip
    monkeypatch.setattr(scheduler._ownership, "read_lists", never.read_lists)
    monkeypatch.setattr(scheduler, "_ping", never.ping)
    monkeypatch.setattr(store, "prune_receipts", never.prune)
    monkeypatch.setattr(engine, "reconcile_open_orders", never.reconcile)
    monkeypatch.setattr(service, "_RECONCILE_SECONDS", 0.05)
    turns = 0

    async def turn(**_: Any) -> list[Any]:
        nonlocal turns
        turns += 1
        return []

    monkeypatch.setattr(scheduler, "tick_due_schedules", turn)
    monkeypatch.setattr(service, "is_regular_market_open", lambda *_: True)
    monkeypatch.setattr(Broker, "list_order_fills", never.list_order_fills, raising=False)
    await store.save_workflow(
        workflow_id="wf", name="wf", schema_version=1, graph_json=strategy("wf", US).model_dump_json()
    )
    await store.upsert_schedule(
        schedule_id="wf", workflow_id="wf", name="wf", enabled=True, interval_seconds=300,
        market_hours_only=True, execution_policy="AUTO",
    )  # fmt: skip
    await scheduler.start()
    await asyncio.sleep(1)
    await scheduler.stop(drain_timeout_seconds=0.5)
    assert turns >= 5
    assert set(waits) >= {
        "read_lists", "reconcile", "ping", "prune", "drain_due", "tick", "maybe_record", "tick_scheduled_work",
        "list_arenas", "maybe_run_morning_digest",
    }  # fmt: skip


async def test_a_sale_waits_a_limited_time_for_a_list_that_never_answers(
    desk: Desk, monkeypatch: pytest.MonkeyPatch
) -> None:
    await bought(desk, guard=STOP)
    desk.world.outside_order(BUY, 5)
    await desk.loop(300)
    monkeypatch.setattr("app.scheduler.portfolio._LIST_SECONDS", 0.05)

    async def never(**_: Any) -> Any:
        await asyncio.Event().wait()

    monkeypatch.setattr(desk.world, "list_order_fills", never)
    desk.world.move("80")
    desk.world.now += 5 * MINUTE
    async with asyncio.timeout(5):
        await desk.scheduler.tick_due_schedules(now_utc=desk.world.now)
    assert left(desk) == (0, 5), "the account did not change, so nobody has traded since"


async def test_an_answer_that_trickles_in_ends_after_a_while(
    store: StateStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def never(request: httpx.Request) -> httpx.Response:
        if not request.url.path.endswith("tokenP"):
            await asyncio.Event().wait()
        return httpx.Response(200, json={"access_token": "t", "expires_in": 86400})

    monkeypatch.setattr("app.brokers.kis.adapter._REQUEST_SECONDS", 0.02)
    server = KisServer(0, [])
    monkeypatch.setattr(server, "answer", never)
    broker = kis(server, store)
    broker._backoff_base = 0
    async with asyncio.timeout(2):
        with pytest.raises(Exception, match="TimeoutError"):
            await broker.get_quote(KR)


# --- 6. The owner's word, and a falling market -------------------------------------------------


async def test_the_word_of_the_owner_is_about_what_the_screen_showed(desk: Desk) -> None:
    desk.world.outside_order(BUY, 20)
    await bought(desk, guard=STOP)
    await desk.loop(300)
    desk.world.outside_order(SELL, 5)
    await desk.loop(300)
    [shown] = await desk.scheduler.ownership.records.statuses("wf")
    assert (shown.guarded, shown.reason) == (5, "outside_sale")
    # Meanwhile ten of the strategy's shares are sold by hand.
    desk.world.outside_order(SELL, 10, shares_of="wf")
    desk.world.now += timedelta(seconds=30)
    with pytest.raises(OrderResolutionError) as refused:
        await desk.scheduler.state_own_shares("wf", US, D(10), seen=shown.state)
    assert refused.value.code == "changed_since_shown"
    assert await status_of(desk) == (10, 0, "outside_sale"), "and the screen can show it at once"
    # Also when the app had noticed the sale before the owner answered.
    with pytest.raises(OrderResolutionError):
        await desk.scheduler.state_own_shares("wf", US, D(10), seen=shown.state)
    desk.world.move("80")
    await desk.loop(300)
    assert left(desk)[1] == 15
    await state_shares(desk, "wf", 0)


async def test_a_market_that_falls_without_buyers_gets_fewer_orders_and_an_alarm(desk: Desk) -> None:
    await bought(desk)
    await open_sale(desk)
    for _ in range(40):
        desk.world.move(desk.world.price * D("0.95"))
        await desk.loop(61)
    sales = [placed for placed in desk.world.ours if placed.side is SELL]
    assert 6 <= len(sales) <= 12
    alarms = [e for e in desk.alerts.events if e.kind == "exit_unfilled" and e.severity == "critical"]
    assert len(alarms) == 1 and "체결되지 않았습니다" in alarms[0].message
    # The first ones follow each other as fast as before.
    assert sales[2].at - sales[0].at < 7 * MINUTE
    desk.world.liquid = True
    for _ in range(12):
        await desk.loop(61)
    assert left(desk) == (0, 0)


@pytest.mark.parametrize("desk", [KR, US], indirect=True)
@pytest.mark.parametrize("in_parts", [False, True])
async def test_an_old_sale_does_not_hold_up_the_stop_of_the_next_purchase(desk: Desk, in_parts: bool) -> None:
    world, rule = desk.world, strategy("wf", desk.world.symbol, guard={**STOP, "reentry_cooldown_bars": 0})

    async def minutes(count: int) -> None:
        for _ in range(count):
            await desk.loop(60)
            await desk.run("wf")
            await desk.scheduler.check_shares(now_utc=world.now)

    await desk.use(rule, interval=60)
    await desk.run("wf")
    await desk.loop()
    world.next_day(DAYS[1])
    await desk.loop()
    world.move("90")
    world.liquid = not in_parts
    await minutes(1)
    if in_parts:
        world.match(4)
        await minutes(1)
        world.match()
        world.liquid = True
    await minutes(3)
    assert left(desk) == (0, 0)

    world.next_day(DAYS[2])
    world.move("100")
    for _ in range(60):
        await minutes(1)
        if left(desk) == (10, 0):
            break
    await minutes(1)
    assert left(desk) == (10, 0), "bought again"
    world.move("70")
    await minutes(2)
    assert left(desk) == (0, 0)
    assert "shares_not_protected" not in desk.kinds()
