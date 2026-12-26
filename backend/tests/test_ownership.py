"""Whose shares a strategy sells when others trade the account, and what the owner is told.

Each part is a finding of the second review. `tests/test_shared_account.py` has the first ones and the
random histories.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator, Callable
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.config import Settings
from app.db.share_records import ListState, ShareRecords
from app.db.store import StateStore
from app.domain.errors import (
    BrokerUnavailableError,
    OrderListTooLongError,
    OrderResolutionError,
    RiskRejectedError,
)
from app.domain.models import (
    AccountSnapshot,
    BrokerOrderFill,
    Currency,
    MarketOrderSpec,
    OrderIntent,
    OrderRecord,
    OrderSide,
    OrderStatus,
    Position,
    Symbol,
    TradingMode,
)
from app.main import create_app
from app.notifications.base import CompositeNotifier
from app.notifications.outbox import DurableOutboxNotifier
from app.scheduler.order_list import OrderList, Reach
from app.workflow.models import ExecutionPolicy, WorkflowGraph
from tests.shared_account import DAYS, KR, OTHER, US, Desk, Violation, state_shares, strategy
from tests.test_api import StubBroker
from tests.test_scheduler import _FakePaperBroker, _RecordingNotifier
from tests.test_shared_account import bought, desk, left, open_sale, wants_out

__all__ = ["desk"]  # the fixture

D = Decimal
BUY, SELL = OrderSide.BUY, OrderSide.SELL
STOP = {"stop_loss_pct": "0.05"}


async def approvals(desk: Desk) -> str:
    """The strategy wants out and proposes its sale."""
    await wants_out(desk)
    await desk.store.execute_autocommit("UPDATE strategy_schedules SET execution_policy = 'APPROVAL_REQUIRED'")
    desk.world.now += timedelta(minutes=5)
    await desk.run("wf")
    [proposal] = await desk.store.list_pending_approvals()
    return proposal.approval_id


async def status_of(desk: Desk) -> tuple[int, int, str]:
    [found] = await desk.scheduler.ownership.records.statuses("wf")
    return int(found.bought), int(found.guarded), found.reason


def told(desk: Desk, kind: str) -> list[str]:
    return [event.message for event in desk.alerts.events if event.kind == kind]


# --- 1. No split is guessed --------------------------------------------------


@pytest.mark.parametrize("desk", [KR, US], indirect=True)
@pytest.mark.parametrize("bars", [True, False])
@pytest.mark.parametrize(("fall", "others"), [("0.7", 5), ("0.82", 3), ("0.5", 10), ("0.34", 20)])
async def test_a_usual_multiple_and_a_matching_fall_are_no_split(
    desk: Desk, bars: bool, fall: str, others: int
) -> None:
    """Ten at 100, then the price falls by a third and somebody buys five more."""
    await bought(desk, guard=STOP)
    if not bars:
        desk.world.faults = {"bars"}
    desk.world.move(desk.world.price * D(fall))
    desk.world.outside_order(BUY, others)
    desk.world.liquid = False
    await desk.loop(300)
    desk.world.move(desk.world.price * D("0.9"))
    for _ in range(6):
        await desk.loop(61)
        desk.world.match()
    desk.world.next_day(DAYS[2])
    await desk.loop(300)
    assert left(desk) == (0, others)


# --- 2. Sold by hand -----------------------------------------------------------


@pytest.mark.parametrize("by_hand", [10, 4])
async def test_shares_sold_by_hand_are_not_taken_from_the_other_program(desk: Desk, by_hand: int) -> None:
    await bought(desk)
    desk.world.outside_order(BUY, 10)
    await desk.loop(300)
    desk.world.outside_order(SELL, by_hand, shares_of="wf")
    await wants_out(desk)
    for _ in range(4):
        await desk.loop(300)
    assert left(desk) == (0, 10)
    assert await status_of(desk) == (by_hand, 0, "outside_sale")
    assert len(told(desk, "shares_not_protected")) == 1, "once"


@pytest.mark.parametrize(("by_hand", "sold"), [(10, None), (4, 6)])
async def test_an_approval_sells_what_is_left_at_that_moment(
    desk: Desk, by_hand: int, sold: int | None
) -> None:
    await bought(desk)
    desk.world.outside_order(BUY, 10)
    await desk.loop(300)
    approval = await approvals(desk)
    desk.world.now += timedelta(minutes=2)
    desk.world.outside_order(SELL, by_hand, shares_of="wf")
    if sold is None:
        with pytest.raises(RiskRejectedError, match="holding_changed_since_proposal"):
            await desk.engine.approve_pending_order(approval, now_utc=desk.world.now)
    else:
        _, order = await desk.engine.approve_pending_order(approval, now_utc=desk.world.now)
        assert order.quantity == sold
    assert left(desk) == (0, 10)


async def test_an_approval_waits_while_the_list_does_not_explain_the_account(desk: Desk) -> None:
    await bought(desk)
    desk.world.outside_order(BUY, 10)
    await desk.loop(300)
    approval = await approvals(desk)
    desk.world.now += timedelta(minutes=2)
    desk.world.list_lag = timedelta(minutes=2)
    desk.world.outside_order(SELL, 10, shares_of="wf")
    with pytest.raises(RiskRejectedError, match="account_not_explained"):
        await desk.engine.approve_pending_order(approval, now_utc=desk.world.now)
    desk.world.now += timedelta(minutes=3)
    with pytest.raises(RiskRejectedError, match="holding_changed_since_proposal"):
        await desk.engine.approve_pending_order(approval, now_utc=desk.world.now)
    assert left(desk) == (0, 10)


async def test_an_open_sale_ends_when_its_shares_were_sold_by_hand(desk: Desk) -> None:
    await bought(desk)
    desk.world.outside_order(BUY, 10)
    await desk.loop(300)
    await wants_out(desk)
    desk.world.liquid = False
    await desk.loop(300)
    desk.world.outside_order(SELL, 10, shares_of="wf")
    await desk.loop(30)
    assert desk.world.ours[-1].cancelled_by == "app"
    desk.world.liquid = True
    for _ in range(4):
        await desk.loop(61)
        desk.world.match()
    assert left(desk) == (0, 10)


async def test_the_owner_can_say_whose_shares_were_sold(desk: Desk) -> None:
    """The other program sold its own ten. Only the owner knows, and then the stop works again."""
    await bought(desk, guard=STOP)
    desk.world.outside_order(BUY, 10)
    desk.world.outside_order(SELL, 10)
    await desk.loop(300)
    assert await status_of(desk) == (10, 0, "outside_sale")
    with pytest.raises(OrderResolutionError, match="계좌에 10주만"):
        await state_shares(desk, "wf", 11)
    await state_shares(desk, "wf", 10)
    assert await status_of(desk) == (10, 10, "")
    desk.world.move("90")
    await desk.loop(300)
    assert left(desk) == (0, 0)


async def test_a_disputed_holding_is_not_bought_again(desk: Desk) -> None:
    """The other program sells five every hour. The strategy must not buy ten more each time."""
    await bought(desk)
    desk.world.outside_order(BUY, 50)
    for _ in range(8):
        desk.world.outside_order(SELL, 5)
        await desk.loop(301)
    assert left(desk) == (10, 10) and await status_of(desk) == (10, 0, "outside_sale")


# --- 3. Cancelled by others: tests/test_shared_account.py ----------------------


# --- 4. The owner is told --------------------------------------------------------


async def test_a_part_of_the_position_is_guarded_and_the_schedule_says_so(desk: Desk) -> None:
    desk.world.outside_order(BUY, 9)
    await bought(desk, 1, guard=STOP)
    desk.world.move("60")
    await desk.loop(300)
    assert left(desk) == (0, 9)
    assert (await desk.store.get_schedule("wf") or {})["notices"] == ["partly_guarded:NASDAQ:AAPL"]
    assert len(told(desk, "partly_guarded")) == 1


async def test_the_owner_hears_between_two_daily_runs_that_a_stop_lost_its_shares(desk: Desk) -> None:
    await bought(desk, guard=STOP)
    await desk.use(strategy("wf", US, guard=STOP), interval=86400)
    desk.world.outside_order(BUY, 10)
    await desk.loop(300)
    desk.world.outside_order(SELL, 4)
    for _ in range(5):
        await desk.loop(61)
    [message] = told(desk, "shares_not_protected")
    assert "산 10주 중 6주만" in message


async def test_a_stop_that_has_to_wait_says_so_at_once_and_fires_when_the_list_explains(desk: Desk) -> None:
    """Also for a strategy that runs once a day."""
    await bought(desk, guard=STOP)
    desk.world.outside_order(BUY, 10)
    await desk.loop(300)
    await desk.use(strategy("wf", US, guard=STOP), interval=86400)
    desk.world.next_day(DAYS[2])
    desk.world.now += timedelta(hours=2)
    desk.world.list_lag = timedelta(seconds=150)
    desk.world.outside_order(BUY, 7)
    desk.world.move("80")
    await desk.loop(0)
    assert left(desk) == (10, 17)
    assert (await desk.store.get_schedule("wf") or {})["notices"][0] == "sale_waits:NASDAQ:AAPL"
    assert "잠시 팔 수 없음" in [e for e in desk.alerts.events if e.kind == "shares_not_protected"][-1].title
    for _ in range(6):
        await desk.loop(31)
    assert left(desk) == (0, 17)


class Channel(_RecordingNotifier):
    """A chat that can be down."""

    name = "chat"

    def __init__(self, *, down: bool = False) -> None:
        super().__init__()
        self.down = down

    async def send(self, event: Any) -> None:
        if self.down:
            raise BrokerUnavailableError("the chat is down")
        await super().send(event)


@pytest.mark.parametrize(("channels", "after"), [(0, {"wf": "wf"}), (1, {}), (2, {"wf": "wf"})])
async def test_the_upgrade_is_told_only_when_it_arrived(desk: Desk, channels: int, after: dict[str, str]) -> None:
    """With no channel, one that works, and one that is down."""
    await desk.use(strategy("wf", US, guard=STOP))
    await desk.store.execute_autocommit(
        "UPDATE workflows SET own_shares_json = json_set(own_shares_json, '$.by_upgrade', json('true'))"
    )
    chat = Channel(down=channels == 2)
    outbox = DurableOutboxNotifier(CompositeNotifier([chat] if channels else []), desk.store)
    desk.scheduler._notifier = outbox
    for _ in range(2):
        await desk.scheduler.recover()
    assert await desk.store.list_own_shares_upgrades(untold_only=True) == after
    alerts = await desk.store.list_alerts()
    assert [alert["kind"] for alert in alerts] == ["own_shares_turned_on"], "kept once"
    if channels == 2:
        chat.down = False
        await outbox.drain_due(desk.world.now + timedelta(minutes=5))
        await desk.scheduler.recover()
        assert await desk.store.list_own_shares_upgrades(untold_only=True) == {}


# --- 5. A slow list ----------------------------------------------------------------


@pytest.mark.parametrize("desk", [KR, US], indirect=True)
@pytest.mark.parametrize("lag", [30, 75, 200, 300])
@pytest.mark.parametrize("hidden_purchase", [False, True])
async def test_a_slow_list_neither_oversells_nor_strands_the_rest(
    desk: Desk, lag: int, hidden_purchase: bool
) -> None:
    """Five of ten sold before the cancellation. The account shows it at once, the list much later.
    With a purchase by the other program in the same minutes, the count alone looks unchanged."""
    if desk.world.symbol == KR:
        desk.world.move("70000")
    await bought(desk)
    desk.world.outside_order(BUY, 10)
    await desk.loop(300)
    await wants_out(desk)
    desk.world.liquid = False
    desk.world.list_lag = timedelta(seconds=lag)
    await desk.loop(300)
    sale = desk.world.ours[-1]
    desk.world.match(5)
    if hidden_purchase:
        desk.world.outside_order(BUY, 5, price=str(desk.world.visible_price(D(5))))
    if sale.rest:
        desk.world.cancel_outside(sale)
    desk.world.liquid = True
    for _ in range(30):
        await desk.loop(31)
    assert left(desk) == (0, 15 if hidden_purchase else 10)


@pytest.mark.parametrize("desk", [KR, US], indirect=True)
@pytest.mark.parametrize("lag", [150, 300])
async def test_an_order_is_not_declared_absent_while_the_list_may_be_late(desk: Desk, lag: int) -> None:
    """The sale arrived, its answer did not, and it rests. A second one would sell ten of others."""
    await bought(desk)
    desk.world.outside_order(BUY, 10)
    await desk.loop(300)
    await wants_out(desk)
    desk.world.liquid, desk.world.list_lag = False, timedelta(seconds=lag)
    desk.world.faults = {"submit answer"}
    await desk.loop(300)
    desk.world.faults = set()
    for _ in range(20):
        await desk.loop(31)
    desk.world.liquid = True
    for _ in range(6):
        await desk.loop(61)
        desk.world.match()
    assert left(desk) == (0, 10)


async def test_a_short_patience_sells_twice(monkeypatch: pytest.MonkeyPatch, desk: Desk) -> None:
    """The defect behind the test above, put back: two lists a minute apart settle it."""
    monkeypatch.setattr(ListState, "patience", timedelta(0))
    with pytest.raises((Violation, AssertionError)):
        await test_an_order_is_not_declared_absent_while_the_list_may_be_late(desk, 300)


async def test_the_waits_follow_the_slowest_list_of_the_last_days(desk: Desk) -> None:
    records = desk.scheduler.ownership.records
    now = desk.world.now
    assert (await records.list_state("us", now=now)).patience == timedelta(minutes=6)
    await records.note_lag("us", timedelta(minutes=5), now=now)
    await records.note_lag("us", timedelta(minutes=1), now=now)
    assert (await records.list_state("us", now=now)).patience == timedelta(minutes=11)
    assert (await records.list_state("us", now=now + timedelta(days=8))).patience == timedelta(minutes=6)


async def test_an_outside_order_that_the_list_never_shows_ends_the_guessing(desk: Desk) -> None:
    await bought(desk)
    desk.world.outside_order(BUY, 10)
    await desk.loop(300)
    desk.world.outside_order(SELL, 4, shares_of="wf", unlisted=True)
    for _ in range(5):
        await desk.loop(120)
    assert await status_of(desk) == (10, 6, "outside_sale"), "exactly four left, so four may be missing"
    desk.world.outside_order(BUY, 6, price="104", unlisted=True)
    for _ in range(5):
        await desk.loop(120)
    assert await status_of(desk) == (10, 0, "outside_sale"), "a hidden purchase may hide any sale"
    await wants_out(desk)
    await desk.loop(300)
    assert int(desk.world.owned["wf"]) == 6


# --- 8. A run that lost its lease ------------------------------------------------------


@pytest.mark.parametrize("guard", [True, False])
async def test_a_run_that_was_frozen_sells_nothing(desk: Desk, guard: bool) -> None:
    """The Mac slept in the middle of a run. Another process has sold the shares since."""
    await bought(desk)
    desk.world.outside_order(BUY, 10)
    await desk.loop(300)
    desk.world.now += timedelta(minutes=5)
    await wants_out(desk)
    other = Desk(desk.world, desk._store)
    real = desk.scheduler._without_cancelled_sales

    async def frozen(*args: Any) -> Any:
        found = await real(*args)
        desk.world.now += timedelta(minutes=10)
        await other.run("wf")
        return found

    desk.scheduler._without_cancelled_sales = frozen  # type: ignore[method-assign]
    if not guard:
        desk.engine.sale_guard = None  # the statement that stores the order is enough
    summary = await desk.run("wf")
    assert left(desk) == (0, 10) and summary.orders_submitted == 0
    assert len([p for p in desk.world.ours if p.side is SELL]) == 1


async def test_a_purchase_of_a_run_without_its_lease_is_refused(desk: Desk) -> None:
    intent = OrderIntent(
        strategy_id="wf", run_id="sc-1", symbol=US, side=BUY, quantity=D(1), spec=MarketOrderSpec(),
        reference_price=D(100), created_at_utc=desk.world.now,
    )  # fmt: skip
    assert await desk.store.take_lease("wf", "me", seconds=60)
    desk.world.now += timedelta(seconds=61)
    await desk.store.keep_lease("wf", "me", seconds=60)
    with pytest.raises(RiskRejectedError, match="strategy_lease_lost"):
        await desk.engine.process_intent(intent, now_utc=desk.world.now, lease_owner="me")
    assert desk.world.ours == []


# --- 9. A sale of the old version ---------------------------------------------------------


@pytest.mark.parametrize("by", ["this app", "somebody else"])
async def test_a_sale_of_the_old_version_that_ends_without_another_is_reported(desk: Desk, by: str) -> None:
    await bought(desk)
    await open_sale(desk)
    await desk.store.execute_autocommit("UPDATE orders SET mode = NULL")
    # The strategy no longer wants out when the sale ends.
    await desk.use(strategy("wf", US, hold_above="1"))
    if by == "somebody else":
        desk.world.cancel_outside(desk.world.ours[-1])
    for _ in range(4):
        await desk.loop(61)
    assert left(desk) == (10, 0)
    kinds = desk.kinds()
    assert ("exit_unfilled" if by == "this app" else "sale_cancelled_elsewhere") in kinds


# --- The broker's list -------------------------------------------------------------------------


def row(day: date, number: int, side: OrderSide = BUY, *, hour: int = 1) -> BrokerOrderFill:
    at = datetime(day.year, day.month, day.day, hour, tzinfo=UTC)
    return BrokerOrderFill(
        broker_order_id=str(number), symbol=KR, side=side, order_qty=D(5), filled_qty=D(5),
        remaining_qty=D(0), avg_fill_price=D(70000), ordered_at_utc=at, status=OrderStatus.FILLED,
    )  # fmt: skip


class Lister(_FakePaperBroker):
    """Lists at most `most` rows, like KIS with its pages."""

    def __init__(self, rows: list[BrokerOrderFill], most: int = 150) -> None:
        super().__init__()
        self.rows, self.most = rows, most
        self.asked: list[tuple[date, date]] = []

    async def list_order_fills(
        self, *, start_date_utc: datetime, end_date_utc: datetime, overseas: bool = False,
        require_complete: bool = False,
    ) -> tuple[BrokerOrderFill, ...]:
        first, last = start_date_utc.date(), end_date_utc.date()
        self.asked.append((first, last))
        assert require_complete
        found = [r for r in self.rows if r.ordered_at_utc and first <= r.ordered_at_utc.date() <= last]
        if len(found) > self.most:
            raise OrderListTooLongError("more pages")
        return tuple(found)


@pytest.fixture
async def store() -> AsyncIterator[StateStore]:
    found = StateStore(Path(":memory:"))
    await found.open()
    yield found
    await found.close()


NOW = datetime(2026, 12, 16, 2, tzinfo=UTC)


async def test_the_list_is_read_once_and_then_only_from_the_last_day(store: StateStore) -> None:
    broker = Lister([row(NOW.date() - timedelta(days=n), 100 + n) for n in range(60)])
    records = ShareRecords(store, TradingMode.PAPER)
    orders = OrderList(broker, records)
    since = NOW.date() - timedelta(days=30)
    assert await orders.read("kr", since=since, now=NOW) is Reach.COMPLETE
    assert len(await records.listed_orders(symbol=KR)) == 31
    soon = NOW + timedelta(minutes=3)
    assert await orders.read("kr", since=since, now=soon, max_age=timedelta(minutes=4)) is Reach.COMPLETE
    assert await orders.read("kr", since=since, now=soon) is Reach.COMPLETE
    assert broker.asked == [(since, NOW.date()), (NOW.date(), NOW.date())]
    tomorrow = NOW + timedelta(days=1)
    assert await orders.read("kr", since=since, now=tomorrow) is Reach.COMPLETE
    assert broker.asked[2:] == [(NOW.date(), tomorrow.date())], "today had not ended when it was read"


async def test_a_list_with_too_many_rows_is_read_in_parts(store: StateStore) -> None:
    broker = Lister([row(NOW.date() - timedelta(days=n), n) for n in range(30)], most=8)
    records = ShareRecords(store, TradingMode.PAPER)
    since = NOW.date() - timedelta(days=29)
    assert await OrderList(broker, records).read("kr", since=since, now=NOW) is Reach.COMPLETE
    assert len(await records.listed_orders(symbol=KR)) == 30
    # One day alone has more than KIS gives. Then the list proves nothing.
    broker.rows = [row(NOW.date(), n) for n in range(9)]
    assert await OrderList(broker, records).read("kr", since=since, now=NOW) is Reach.NO_ANSWER


async def test_a_purchase_older_than_the_list_is_not_vouched_for_beside_others(desk: Desk) -> None:
    """KIS lists three months. The owner is told, and can say how many shares are the strategy's.
    `tests/test_order_list_load.py` has the same without orders of others."""
    await bought(desk)
    desk.world.ours[0].at -= timedelta(days=120)
    old = desk.world.ours[0].at.isoformat()
    await desk.store.execute_autocommit("UPDATE orders SET created_at_utc = ?, submit_started_at_utc = ?", (old, old))
    for table in ("account_looks", "broker_lists", "broker_orders", "share_events"):
        await desk.store.execute_autocommit(f"DELETE FROM {table}")
    desk.world.outside_order(BUY, 5)
    await wants_out(desk)
    await desk.loop(300)
    assert left(desk) == (10, 5) and await status_of(desk) == (10, 0, "outside_sale")
    await state_shares(desk, "wf", 10)
    await desk.loop(300)
    assert left(desk) == (0, 5)


async def test_a_daily_exit_waits_for_yesterdays_lost_sale_and_goes_out_the_same_day(desk: Desk) -> None:
    await bought(desk)
    await desk.use(strategy("wf", US, hold_above="99999999"), interval=86400)
    desk.world.faults = {"submit lost"}
    with contextlib.suppress(BrokerUnavailableError):
        await desk.run("wf")
    desk.world.next_day(DAYS[2])
    desk.world.now += timedelta(hours=1)
    desk.world.faults = {"list"}
    await desk.loop()
    assert (await desk.store.get_schedule("wf") or {})["notices"] == ["sale_waits:NASDAQ:AAPL"]
    desk.world.faults = set()
    for _ in range(6):
        await desk.loop(61)
    assert left(desk) == (0, 0)


async def test_an_unreadable_list_does_not_hold_a_stop_while_the_account_is_unchanged(desk: Desk) -> None:
    """No change of the count or the cost means that nobody traded."""
    await bought(desk, guard=STOP)
    await desk.loop(300)
    desk.world.faults = {"list"}
    desk.world.move("90")
    await desk.loop(300)
    assert left(desk) == (0, 0)


async def test_a_reverse_split_beside_other_shares_sells_no_more_than_its_part(desk: Desk) -> None:
    """20 become 4. Without a price history the ten that the strategy bought would be all of them."""
    await bought(desk)
    desk.world.outside_order(BUY, 10)
    await desk.loop(300)
    desk.world.next_day(DAYS[2])
    desk.world.owned = {"wf": D(2), OTHER: D(2)}
    desk.world.cost *= 5
    desk.world.move("500")
    desk.world.seen = [(desk.world.now - timedelta(hours=1), D(4), desk.world.cost, dict(desk.world.owned))]
    desk.world.faults = {"bars"}
    await wants_out(desk)
    for _ in range(6):
        await desk.loop(120)
    assert left(desk) == (2, 2) and "shares_not_protected" in desk.kinds()


# --- The API ---------------------------------------------------------------------------------------


class SharedStub(StubBroker):
    """An account that another program trades too, with Samsung as on the real paper account."""

    def __init__(self) -> None:
        super().__init__()
        self.down = False
        day = datetime.now(UTC) - timedelta(days=2)
        self.rows = [
            row(day.date(), 1).model_copy(update={"ordered_at_utc": day}),
            row(day.date(), 2, SELL).model_copy(update={"ordered_at_utc": day + timedelta(hours=1)}),
            row(day.date(), 3).model_copy(update={"filled_qty": D(0), "is_amendment": True, "ordered_at_utc": day}),
        ]

    async def list_order_fills(self, *, overseas: bool = False, **_: Any) -> tuple[BrokerOrderFill, ...]:
        if self.down:
            raise BrokerUnavailableError("no list")
        return () if overseas else tuple(self.rows)

    async def get_account_snapshot(self) -> AccountSnapshot:
        account = await super().get_account_snapshot()
        held = Position(symbol=KR, quantity=D(10), avg_cost=D(70000), last_price=D(70000), currency=Currency.KRW)
        return account.model_copy(update={"positions": (held,)})


Client = tuple[httpx.AsyncClient, SharedStub, StateStore]


@pytest.fixture
async def client(tmp_path: Path) -> AsyncIterator[Client]:
    store = StateStore(tmp_path / "api.db")
    await store.open()
    broker = SharedStub()
    settings = Settings(_env_file=None, trading_mode=TradingMode.PAPER, risk_enforce_market_hours=False)
    app = create_app(settings=settings, store=store, broker=broker, start_scheduler=False)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test/api/v1") as found:
            for name, symbol in (("shared", KR), ("alone", Symbol.parse("KRX:000660"))):
                graph = strategy(name, symbol)
                assert (await found.post("/workflows", json=graph.model_dump(mode="json"))).status_code < 300
            yield found, broker, store
    await store.close()


def schedule(workflow: str, **options: Any) -> dict[str, Any]:
    return {"schedule_id": f"s-{workflow}", "workflow_id": workflow, "name": workflow, "enabled": True,
            "execution_policy": "AUTO", **options}  # fmt: skip


async def test_a_strategy_on_a_shared_stock_starts_only_after_a_confirmation(client: Client) -> None:
    http, _, _ = client
    found = (await http.get("/workflows/shared/outside-trading")).json()
    assert found["checked"] and "앱 밖에서도 거래되고 있습니다" in found["message_ko"] and "계좌" in found["message_ko"]
    [stock] = found["stocks"]
    assert (stock["symbol"], stock["orders"]) == ("KRX:005930", 2), "a cancellation is no trade"

    refused = await http.post("/schedules", json=schedule("shared"))
    assert (refused.status_code, refused.json()["code"]) == (409, "outside_trading_unconfirmed")
    assert refused.json()["detail"] == found["stocks"] and refused.json()["message"] == found["message_ko"]
    assert (await http.get("/schedules")).json() == []

    # A dry run and a stopped schedule send nothing. Starting them later is the same question.
    assert (await http.post("/schedules", json=schedule("shared", execution_policy="DRY_RUN"))).status_code == 201
    assert (await http.post("/schedules", json=schedule("shared"))).status_code == 409
    assert (await http.post("/schedules", json=schedule("shared", enabled=False))).status_code == 201
    for path, body in (("toggle", {"enabled": True}), ("run-now", {"force_market_hours": True})):
        assert (await http.post(f"/schedules/s-shared/{path}", json=body)).status_code == 409
    confirmed = {"enabled": True, "confirm_outside_trading": True}
    started = await http.post("/schedules/s-shared/toggle", json=confirmed)
    assert started.json()["enabled"] and started.json()["outside_trading"] == found["stocks"]
    # It runs already, so changing its interval asks nothing.
    assert (await http.post("/schedules", json=schedule("shared", interval_seconds=600))).status_code == 201


@pytest.mark.parametrize("change", ["orders", "all shares", "another stock"])
async def test_a_running_rule_is_paused_before_it_starts_to_trade_a_shared_stock(client: Client, change: str) -> None:
    http, _, store = client

    async def save(graph: WorkflowGraph) -> httpx.Response:
        return await http.post("/workflows", json=graph.model_dump(mode="json"))

    after = strategy("shared", KR)
    before = after
    if change == "orders":
        before = after.model_copy(update={"execution_policy": ExecutionPolicy.DRY_RUN})
    elif change == "another stock":
        before = strategy("shared", Symbol.parse("KRX:000660"))
    else:
        after = after.model_copy(update={"nodes": tuple([
            node.model_copy(update={"config": {**node.config, "own_shares_only": False}})
            if node.type == "position_sizer" else node for node in after.nodes
        ])})  # fmt: skip
    assert (await save(before)).status_code == 201
    assert (await http.post("/schedules", json=schedule("shared", confirm_outside_trading=True))).status_code == 201

    refused = await save(after)
    assert (refused.status_code, refused.json()["code"]) == (409, "pause_before_change")
    assert await store.get_workflow_json("shared") == before.model_dump_json()
    # An edit that starts nothing is saved at once, and so is this one while the strategy is paused.
    assert (await save(before)).status_code == 201
    assert (await http.post("/schedules/s-shared/toggle", json={"enabled": False})).status_code == 200
    assert (await save(after)).status_code == 201
    assert (await http.post("/schedules/s-shared/toggle", json={"enabled": True})).status_code == 409


async def test_a_strategy_on_a_stock_of_its_own_starts_without_a_question(client: Client) -> None:
    http, broker, _ = client
    assert (await http.get("/workflows/alone/outside-trading")).json() == {
        "checked": True, "stocks": [], "message_ko": "",
    }  # fmt: skip
    assert (await http.post("/schedules", json=schedule("alone"))).status_code == 201
    assert (await http.post("/schedules/s-alone/toggle", json={"enabled": False})).status_code == 200
    # Nobody can tell while the broker does not answer, so the owner has to accept that.
    broker.down = True
    await http.post("/workflows", json=strategy("us", US).model_dump(mode="json"))
    unknown = await http.post("/schedules", json=schedule("us"))
    assert unknown.status_code == 409 and "확인하지 못했습니다" in unknown.json()["message"]
    assert (await http.post("/schedules", json=schedule("us", confirm_outside_trading=True))).status_code == 201


async def test_the_app_shows_what_no_channel_delivered(client: Client) -> None:
    http, _, store = client
    await store.execute_autocommit(
        "UPDATE workflows SET own_shares_json = json_set(own_shares_json, '$.by_upgrade', json('true')) WHERE id = 'shared'"
    )
    await store.insert_order(OrderRecord(
        idempotency_key="b", strategy_id="shared", run_id="sc-1", symbol=KR, side=BUY, quantity=D(10),
        order_kind="market", status=OrderStatus.FILLED, filled_qty=D(10), avg_fill_price=D(70000),
        held_qty_before=D(0), created_at_utc=datetime.now(UTC) - timedelta(days=3),
        updated_at_utc=datetime.now(UTC), mode=TradingMode.PAPER,
    ))  # fmt: skip
    app = http._transport.app  # type: ignore[attr-defined]
    scheduler = app.state.container.scheduler
    await scheduler.recover()
    account = await app.state.container.broker.get_account_snapshot()
    portfolio_now = datetime.now(UTC)
    await scheduler.ownership._holding("shared", KR, account, portfolio_now, fresh=True)
    await scheduler.ownership.report("shared", "shared", portfolio_now)

    shown = (await http.get("/owner-notices")).json()
    assert {n["kind"] for n in shown["notices"]} == {"own_shares_turned_on", "shares_not_protected"}
    assert all(n["delivery"] == "no_channel" and not n["seen"] for n in shown["notices"])
    assert shown["order_lists_down"] == {}
    assert shown["changed_strategies"] == [{"workflow_id": "shared", "name": "shared"}]
    [holding] = shown["not_protected"]
    assert (holding["bought"], holding["guarded"], holding["reason"]) == ("10", "5", "outside_sale")

    assert await store.list_own_shares_upgrades(untold_only=True) == {"shared": "shared"}
    seen = await http.post("/owner-notices/seen", json={"notice_ids": [n["notice_id"] for n in shown["notices"]]})
    assert all(n["seen"] for n in seen.json()["notices"])
    assert await store.list_own_shares_upgrades(untold_only=True) == {}

    await http.post("/schedules", json=schedule("shared", confirm_outside_trading=True))
    [saved] = (await http.get("/schedules")).json()
    assert saved["changed_by_upgrade"] and saved["holdings"] == shown["not_protected"]
    body = {"symbol": {"exchange": "KRX", "ticker": "005930"}, "shares": "10", "state": holding["state"]}
    stale = await http.post("/workflows/shared/own-shares", json={**body, "state": "0-0/10"})
    assert (stale.status_code, stale.json()["code"]) == (409, "changed_since_shown")
    unbound = {key: value for key, value in body.items() if key != "state"}
    assert (await http.post("/workflows/shared/own-shares", json=unbound)).status_code == 422
    [stated] = (await http.post("/workflows/shared/own-shares", json=body)).json()
    assert (stated["guarded"], stated["reason"], stated["avg_cost"]) == ("10", None, "70000")
    too_many = await http.post("/workflows/shared/own-shares", json={**body, "shares": "11"})
    assert (too_many.status_code, too_many.json()["code"]) == (409, "more_than_held")
    assert (await http.post("/workflows/shared/own-shares", json={**body, "shares": "1.5"})).status_code == 422


async def test_a_running_strategy_is_told_once_a_day_about_outside_orders(desk: Desk) -> None:
    desk.world.outside_order(BUY, 5)
    await desk.use(strategy("wf", US))
    check: Callable[[], Any] = desk.scheduler.check_shares
    for _ in range(3):
        desk.world.now += timedelta(minutes=5)
        await check(now_utc=desk.world.now)
    assert len(told(desk, "outside_trading")) == 1
    desk.world.next_day(DAYS[1])
    desk.world.faults = {"list"}
    await check(now_utc=desk.world.now)
    assert len(told(desk, "outside_trading")) == 1
    desk.world.faults = set()
    desk.world.now += timedelta(seconds=31)  # a list that failed is left alone for so long
    await asyncio.gather(check(now_utc=desk.world.now), check(now_utc=desk.world.now))
    assert len(told(desk, "outside_trading")) == 2
