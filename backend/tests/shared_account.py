"""One account traded by this app, another program and a person: a broker that knows whose shares moved.

`World` is the broker and the truth. `Process` is one run of the app on it, which can die between any
two database statements or broker calls and be started again. `play` runs one random history and
raises `Violation` when one of these rules is broken:

1. Ownership. A sale of a strategy is never larger than the shares that were really its own at the
   app's last reading of the account before the order. Trades in the second between that reading and
   the order are not covered, nor is a sale by hand while the strategy's own order is open.
2. No doubles. A strategy never has two open sales of a stock, never repeats a sale that a person
   cancelled in this app that day, and never buys back on the day of its stop. A sale that anybody
   else cancelled is decided again.
3. Honest status. Whenever the app calls shares guarded, they are the strategy's. It never shows less
   than what the strategy may have bought, unless a split is not proven yet.
4. Nothing is silent. On a last quiet day every strategy wants out. Shares that are left are shown as
   not guarded and an alert has said so, or an order is unconfirmed and an alert has said that.
5. An account of its own. Where nobody else trades, the last day leaves no share of a strategy, whatever
   fee is in the average cost and whatever shares a dividend added.

The order list may be up to 300 seconds late, cut off, unreadable, or miss outside orders for good. The
rules hold then too. Three things stay invisible, so the world avoids them: a purchase that moves the
average cost by less than the broker rounds, unlisted at the same time as an outside sale; an outside
order of the same size and side within seconds of an order of ours whose answer was lost, or within 40
seconds of one that a crash cut off; and an outside order that the list never shows, on a stock of
which it has shown no other. There the app takes the list's word that nobody else trades.

Many histories:  uv --directory backend run python -m tests.shared_account --seeds 3000
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import logging
import random
import sys
from collections import Counter
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal
from importlib import import_module
from itertools import pairwise
from pathlib import Path
from typing import Any
from unittest.mock import patch

from app.db.share_records import ShareRecords
from app.db.store import StateStore
from app.domain.errors import (
    BrokerRejectedError,
    BrokerUnavailableError,
    KillSwitchActiveError,
    OrderListTooLongError,
    RiskRejectedError,
)
from app.domain.models import (
    AccountSnapshot,
    ApprovalStatus,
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
)
from app.engine.execution import ExecutionEngine
from app.engine.market_hours import exchange_trading_date, session_close_utc, session_open_utc
from app.engine.risk import RiskManager
from app.scheduler.models import StrategyRunSummary
from app.scheduler.service import StrategyBusyError, StrategyScheduler
from app.workflow.exit_signal import ExitUrgency, exit_urgency
from app.workflow.models import OHLCVBar, WorkflowGraph
from tests.test_scheduler import _FakePaperBroker, _RecordingNotifier, _risk_config

D = Decimal
ZERO = D(0)
KR, US = Symbol.parse("KRX:005930"), Symbol.parse("NASDAQ:AAPL")
BUY, SELL = OrderSide.BUY, OrderSide.SELL
OTHER = "other"
OUTSIDE = "outside:"
# Wednesday to Tuesday, without holidays.
DAYS = [date(2026, 12, day) for day in (2, 3, 4, 7, 8, 9)]
_CLOCKED = ("app.engine.execution", "app.db.store", "app.scheduler.service", "app.engine.risk_state",
            "app.market.bar_history", "app.db.bar_history", "app.engine.sleep_mode", "app.notifications.outbox")  # fmt: skip


class Violation(AssertionError):
    """The app did something that must never happen."""


class Died(BaseException):
    """The process ends here. Nothing after it runs, not even its clean-up."""


class Life:
    """Counts the steps of one process and ends it at the wanted one."""

    def __init__(self) -> None:
        self.left: int | None = None
        self.dead = False

    def step(self) -> None:
        if self.left is not None and not self.dead:
            self.left -= 1
            self.dead = self.left <= 0
        if self.dead:
            raise Died


class MortalConnection:
    def __init__(self, conn: Any, life: Life) -> None:
        self._conn, self._life = conn, life

    def execute(self, *args: Any) -> Any:
        self._life.step()
        return self._conn.execute(*args)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._conn, name)


@dataclass
class Placed:
    """An order at the broker, with the time of every fill."""

    order: ApprovedOrder
    number: str
    at: datetime
    fills: list[tuple[datetime, Decimal, Decimal]] = field(default_factory=list)
    cancelled_by: str | None = None
    cancelled_at: datetime | None = None
    expired: bool = False
    # The list never shows it.
    unlisted: bool = False
    # Shares of the seller at the app's last reading of the account.
    seen_owned: Decimal = ZERO

    @property
    def owner(self) -> str:
        return self.order.intent.strategy_id

    @property
    def side(self) -> OrderSide:
        return self.order.intent.side

    @property
    def quantity(self) -> Decimal:
        return self.order.intent.quantity

    def filled(self, until: datetime | None = None) -> Decimal:
        return sum((q for at, q, _ in self.fills if until is None or at <= until), ZERO)

    def average(self, until: datetime) -> Decimal:
        return sum((q * price for at, q, price in self.fills if at <= until), ZERO) / self.filled(until)

    @property
    def rest(self) -> Decimal:
        over = self.cancelled_by is not None or self.expired
        return ZERO if over else self.quantity - self.filled()


Action = Callable[[], Awaitable[None]]


class World(_FakePaperBroker):
    """The broker. Whoever trades, the account has one position and one moving average cost."""

    def __init__(self, symbol: Symbol, price: str = "100") -> None:
        super().__init__()
        self.symbol, self.price = symbol, D(price)
        self.now = session_open_utc(symbol.exchange, DAYS[0]) + timedelta(minutes=5)
        self.owned: dict[str, Decimal] = {OTHER: ZERO}
        self.cost = ZERO
        # A purchase fee, as a part of the price, that the average cost contains.
        self.fee = ZERO
        self.book: list[Placed] = []
        self.bars: dict[date, tuple[Decimal, Decimal, Decimal]] = {}
        # The list shows orders and fills this late, and the account shows trades this late.
        self.list_lag = self.account_lag = timedelta(0)
        self.seen: list[tuple[datetime, Decimal, Decimal, dict[str, Decimal]]] = [(self.now, ZERO, ZERO, {})]
        # What each reader of the account last saw, with the truth about the owners at that time.
        self.views: dict[Any, dict[str, Decimal]] = {}
        self.liquid = True
        self.faults: set[str] = set()
        self.meanwhile: dict[str, Action] = {}
        self.life = Life()
        self.log: list[str] = []
        self.violations: list[str] = []
        # The last sale of each strategy that a person cancelled in this app today, by how urgent it was.
        self.withheld: dict[str, tuple[date, int]] = {}
        self.was_split = False
        self.answer_lost_at = self.now - timedelta(days=1)
        # The last day on which a stop or target of a strategy sold something.
        self.stopped: dict[str, date] = {}
        for back in range(12, 0, -1):
            self.bars[DAYS[0] - timedelta(days=back)] = (self.price, self.price, self.price)
        self.quote_seen()

    # -- What happens outside the app

    @property
    def today(self) -> date:
        return exchange_trading_date(self.symbol.exchange, self.now)

    @property
    def held(self) -> Decimal:
        return sum(self.owned.values(), ZERO)

    def say(self, what: str) -> None:
        self.log.append(f"{self.now:%d %H:%M:%S} {what}")

    def violated(self, what: str) -> None:
        # Not raised here, because the app would take it for a failure of the broker.
        self.say(f"VIOLATION {what}")
        self.violations.append(what)

    def quote_seen(self) -> None:
        low, high, _ = self.bars.get(self.today, (self.price, self.price, self.price))
        self.bars[self.today] = (min(low, self.price), max(high, self.price), self.price)

    def move(self, price: Decimal | str) -> None:
        step = D(100) if D(price) > 5000 else D("0.01")
        self.price = max(step, (D(price) / step).quantize(D(1)) * step)
        self.quote_seen()

    def trade(self, who: str, side: OrderSide, quantity: Decimal | int, price: str | None = None) -> None:
        """A fill at the broker, without an order. `who` is whose shares it really moves."""
        shares, paid = D(quantity), D(price) if price is not None else self.price
        if side is BUY:
            self.cost = (self.cost * self.held + paid * (1 + self.fee) * shares) / (self.held + shares)
            self.owned[who] = self.owned.get(who, ZERO) + shares
        else:
            self.owned[who] = self.owned.get(who, ZERO) - shares
        self.seen.append((self.now, self.held, self.cost, dict(self.owned)))

    def outside_order(
        self, side: OrderSide, quantity: Decimal | int, *, price: str | None = None, limit: str | None = None,
        shares_of: str = OTHER, unlisted: bool = False,
    ) -> Placed:  # fmt: skip
        """An order from outside the app, which fills now unless its limit does not allow that."""
        paid = D(price) if price is not None else self.price
        intent = OrderIntent(
            strategy_id=OUTSIDE + shares_of, run_id="outside", symbol=self.symbol, side=side, quantity=D(quantity),
            spec=LimitOrderSpec(limit_price=D(limit)) if limit else MarketOrderSpec(), reference_price=paid,
            created_at_utc=self.now,
        )  # fmt: skip
        placed = Placed(ApprovedOrder(intent=intent, idempotency_key="outside-order-000"),
                        str(100 + len(self.book)), self.now, unlisted=unlisted)  # fmt: skip
        self.book.append(placed)
        if limit is None:
            self._fill(placed, placed.quantity, paid)
        return placed

    def visible_price(self, quantity: Decimal, *, ours: bool = False) -> Decimal:
        """A price for a purchase that moves the average cost by more than rounding. An order of this
        app may have a limit, so it fills lower."""
        price, step = self.price, D(100) if self.price > 5000 else D("0.05")
        while price == self.cost or (self.held and (
            abs(price - self.cost) * quantity / (self.held + quantity)
            <= 2 * max(self.cost / 20000, D(1) if step == 100 else D("0.01"))
        )):
            price += -step if ours else step
        return price

    def _fill(self, placed: Placed, shares: Decimal, price: Decimal) -> None:
        placed.fills.append((self.now, shares, price))
        self.say(f"filled {placed.number} {placed.owner} {placed.side.value} {shares} at {price}")
        who = placed.owner.removeprefix(OUTSIDE)
        if who != placed.owner and who != OTHER:
            # A person sells the strategy's shares by hand. What it has no more comes from the rest.
            own = min(shares, max(ZERO, self.owned.get(who, ZERO)))
            if own:
                self.trade(who, SELL, own, str(price))
            if shares > own:
                self.trade(OTHER, SELL, shares - own, str(price))
            return
        own = min(shares, self.owned.get(who, ZERO)) if placed.side is SELL else shares
        if own:
            self.trade(who, placed.side, own, str(price))
        if own < shares:
            # Sold by hand while this order was open, so the hand sale took them and this one takes
            # what the person thought to keep. Rule 1 says when that is not the app's fault.
            self.trade(OTHER, SELL, shares - own, str(price))
        if placed.side is SELL and who != OTHER:
            if placed.filled() > placed.seen_owned:
                self.violated(f"{who} sold {placed.filled() - placed.seen_owned} shares that it did not own")
            if exit_urgency(placed.order.intent.rationale) > ExitUrgency.RULE:
                self.stopped[who] = self.today

    def match(self, most: Decimal | int | None = None) -> None:
        """Fill what the price allows, at most `most` shares of each order."""
        for placed in self.book:
            spec = placed.order.intent.spec
            if isinstance(spec, LimitOrderSpec) and (
                self.price < spec.limit_price if placed.side is SELL else self.price > spec.limit_price
            ):
                continue
            shares = placed.rest if most is None else min(placed.rest, D(most))
            if shares:
                ours = not placed.owner.startswith(OUTSIDE)
                price = self.visible_price(shares, ours=ours) if placed.side is BUY else self.price
                self._fill(placed, shares, price)

    @property
    def ours(self) -> list[Placed]:
        """The orders of this app."""
        return [placed for placed in self.book if not placed.owner.startswith(OUTSIDE)]

    @property
    def free(self) -> Decimal:
        """Shares that are in no open sale."""
        return self.held - sum((p.rest for p in self.book if p.side is SELL), ZERO)

    def open_sale(self, owner: str) -> Placed | None:
        return next((p for p in self.book if p.owner == owner and p.side is SELL and p.rest), None)

    def cancel_outside(self, placed: Placed, who: str = "a person in the broker's app") -> None:
        self.say(f"{who} cancels {placed.number}")
        placed.cancelled_by, placed.cancelled_at = who, self.now

    def person_cancelled(self, placed: Placed) -> None:
        if placed.side is SELL:
            self.withheld[placed.owner] = (self.today, exit_urgency(placed.order.intent.rationale))

    @property
    def others_known(self) -> bool:
        """Whether the list has shown an order from outside the app."""
        return any(
            p.owner.startswith(OUTSIDE) and not p.unlisted and p.at < self.now - self.list_lag for p in self.book
        )

    def dividend(self, shares: int) -> None:
        """New shares for nothing, fewer than a split gives. They are no strategy's."""
        self.say(f"a dividend of {shares} shares")
        self.cost = self.cost * self.held / (self.held + shares)
        self.owned[OTHER] += shares
        self.seen.append((self.now, self.held, self.cost, dict(self.owned)))

    def next_day(self, day: date, split: int = 1) -> None:
        for placed in self.book:
            placed.expired = placed.expired or placed.rest > 0
        self.now = session_open_utc(self.symbol.exchange, day) + timedelta(minutes=1)
        if split != 1:
            self.was_split = True
            self.say(f"split {split}:1")
            self.price /= split
            self.cost /= split
            self.owned = {who: shares * split for who, shares in self.owned.items()}
            self.bars = {d: (a / split, b / split, c / split) for d, (a, b, c) in self.bars.items()}
        self.seen = [(self.now - timedelta(hours=1), self.held, self.cost, dict(self.owned))]
        self.quote_seen()

    # -- What the app asks

    async def _asked(self, what: str) -> None:
        self.life.step()
        if (action := self.meanwhile.pop(what, None)) is not None:
            await action()
        if what in self.faults:
            raise BrokerUnavailableError(f"no answer to {what}")

    async def get_quote(self, symbol: Symbol) -> Quote:
        await self._asked("quote")
        return Quote(symbol=symbol, last_price=self.price, currency=symbol.exchange.currency,
                     volume=1, as_of_utc=self.now)  # fmt: skip

    async def get_daily_bars(
        self, symbol: Symbol, *, limit: int = 120, end_date_utc: datetime | None = None
    ) -> tuple[OHLCVBar, ...]:
        if "bars" in self.faults:
            raise BrokerUnavailableError("no answer to bars")
        until = min(self.now, end_date_utc or self.now)
        return tuple(
            OHLCVBar(symbol=symbol, timestamp_utc=min(until, session_close_utc(symbol.exchange, day)),
                     open=close, high=high, low=low, close=close, volume=1000)
            for day, (low, high, close) in sorted(self.bars.items())
            if session_open_utc(symbol.exchange, day) <= until
        )[-limit:]  # fmt: skip

    async def get_account_snapshot(self) -> AccountSnapshot:
        await self._asked("account")
        account = await _FakePaperBroker().get_account_snapshot()
        shown = [row for row in self.seen if row[0] <= self.now - self.account_lag] or self.seen[:1]
        _, held, cost, owned = shown[-1]
        self.views[asyncio.current_task()] = owned
        position = Position(symbol=self.symbol, quantity=held, avg_cost=cost, last_price=self.price,
                            currency=self.symbol.exchange.currency)  # fmt: skip
        return account.model_copy(update={"positions": (position,) if held else ()})

    async def submit_order(self, order: ApprovedOrder) -> BrokerOrderAck:
        await self._asked("submit")
        intent = order.intent
        if "refuse" in self.faults:
            raise BrokerRejectedError("refused")
        if intent.side is BUY and self.stopped.get(intent.strategy_id) == self.today:
            self.violated(f"{intent.strategy_id} buys back on the day of its stop")
        if intent.side is SELL:
            if (rival := self.open_sale(intent.strategy_id)) is not None:
                self.violated(f"{intent.strategy_id} has two open sales: {rival.number} and a new one")
            if self.free < intent.quantity:
                raise BrokerRejectedError("not enough shares")
            day, urgency = self.withheld.get(intent.strategy_id, (None, 0))
            if day == self.today and exit_urgency(intent.rationale) <= urgency:
                self.violated(f"{intent.strategy_id} repeats a sale that a person cancelled")
        twin = any(
            p.side is intent.side and p.quantity == intent.quantity and self.now - p.at < timedelta(seconds=20)
            for p in self.book
        )
        if "submit lost" not in self.faults or twin:
            owned = self.views.get(asyncio.current_task(), {}).get(intent.strategy_id, ZERO)
            self.book.append(Placed(order, str(100 + len(self.book)), self.now, seen_owned=owned))
            if intent.side is SELL and intent.quantity > owned:
                self.violated(f"{intent.strategy_id} offers {intent.quantity} shares and owns {owned}")
            price = getattr(intent.spec, "limit_price", "market")
            self.say(f"order {self.book[-1].number} {intent.strategy_id} {intent.side.value} "
                     f"{intent.quantity} at {price} ({intent.run_id})")  # fmt: skip
            if self.liquid:
                self.match()
        self.life.step()
        if self.faults & {"submit lost", "submit answer"}:
            self.say("the answer is lost")
            self.answer_lost_at = self.now
            raise BrokerUnavailableError("no answer to submit")
        return BrokerOrderAck(broker_order_id=self.book[-1].number, status=OrderStatus.SUBMITTED,
                              submitted_at_utc=self.now)  # fmt: skip

    async def cancel_order(self, symbol: Symbol, broker_order_id: str) -> BrokerOrderAck:
        await self._asked("cancel")
        [placed] = [p for p in self.book if p.number == broker_order_id]
        if "cancel refused" in self.faults or placed.rest == 0:
            raise BrokerRejectedError("cannot cancel")
        placed.cancelled_by = "app"
        self.say(f"cancelled {placed.number}")
        self.life.step()
        if "cancel answer" in self.faults:
            raise BrokerUnavailableError("no answer to cancel")
        return BrokerOrderAck(broker_order_id="c", status=OrderStatus.CANCELLED, submitted_at_utc=self.now)

    def lists_one_stock(self, *, overseas: bool) -> bool:
        return not overseas

    async def list_order_fills(
        self, *, start_date_utc: datetime, end_date_utc: datetime, overseas: bool = False,
        require_complete: bool = False, symbol: Symbol | None = None,
    ) -> tuple[BrokerOrderFill, ...]:
        assert symbol is None or self.lists_one_stock(overseas=overseas)
        await self._asked("list")
        shown = [
            p for p in self.book
            if not p.unlisted and p.at <= self.now - self.list_lag and p.at.date() >= start_date_utc.date()
        ]  # fmt: skip
        if "cut off" in self.faults:
            if require_complete:
                raise OrderListTooLongError("more pages")
            shown = shown[len(shown) // 2 :]
        rows = []
        for placed in shown:
            filled = placed.filled(self.now - self.list_lag)
            status = (
                OrderStatus.FILLED if filled == placed.quantity
                else OrderStatus.CANCELLED if placed.cancelled_by is not None
                else OrderStatus.PARTIALLY_FILLED if filled else OrderStatus.SUBMITTED
            )  # fmt: skip
            intent = placed.order.intent
            rows.append(BrokerOrderFill(
                broker_order_id=placed.number, symbol=intent.symbol, side=placed.side,
                order_qty=placed.quantity, filled_qty=filled,
                remaining_qty=ZERO if placed.cancelled_by or placed.expired else placed.quantity - filled,
                avg_fill_price=placed.average(self.now - self.list_lag) if filled else None, status=status,
                limit_price=getattr(intent.spec, "limit_price", None), ordered_at_utc=placed.at,
                as_of_utc=self.now,
            ))  # fmt: skip
        return tuple(rows)


async def state_shares(desk: Desk, name: str, shares: int) -> None:
    """The owner looks at the holding and says how many shares the strategy has."""
    [shown] = await desk.scheduler.ownership.records.statuses(name)
    await desk.scheduler.state_own_shares(name, desk.world.symbol, D(shares), seen=shown.state)


def strategy(
    name: str, symbol: Symbol, *, quantity: int = 10, hold_above: str = "1",
    guard: dict[str, Any] | None = None, own: bool | None = True, order_kind: str = "market",
) -> WorkflowGraph:
    """Holds `quantity` shares while the price is above `hold_above`, and wants out below it."""
    nodes: list[tuple[str, str, dict[str, Any]]] = [
        ("px", "ohlcv_data", {"symbol": symbol.model_dump(mode="json"), "lookback": 2}),
        ("rule", "condition_filter", {"left_node_id": "px", "left_field": "latest_close", "operator": "gt",
                                      "threshold": hold_above, "else_direction": "bearish"}),
    ]  # fmt: skip
    if guard is not None:
        nodes.append(("guard", "position_guard", {"source_node_id": "rule", **guard}))
    sizing: dict[str, Any] = {"sizing_mode": "fixed_qty", "fixed_quantity": str(quantity)}
    if own is not None:
        sizing["own_shares_only"] = own
    nodes.append(("size", "position_sizer", {"signal_node_id": nodes[-1][0], **sizing}))
    nodes.append(("order", "order_intent", {"source_node_id": "size", "order_kind": order_kind}))
    return WorkflowGraph.model_validate({
        "id": name, "name": name,
        "nodes": [{"id": i, "type": t, "config": c} for i, t, c in nodes],
        "edges": [{"id": b[0], "source": a[0], "target": b[0]}
                  for a, b in pairwise(nodes)],
    })  # fmt: skip


class Desk:
    """The world, its database, and the app process that runs now."""

    def __init__(self, world: World, store: StateStore) -> None:
        self.world, self._store, self.life = world, store, world.life
        self.alerts = _RecordingNotifier()
        self.start()

    def start(self) -> None:
        """A new process on the same database. The old one is gone."""
        self.life = self.world.life = Life()
        self.store = StateStore(Path(":memory:"))
        self.store._conn = MortalConnection(self._store._conn, self.world.life)  # type: ignore[assignment]
        # One connection stands for the file, so its transactions exclude each other here.
        self.store._write_lock = self._store._write_lock
        self.engine = ExecutionEngine(
            self.world, RiskManager(_risk_config()), self.store, notifier=self.alerts
        )
        self.scheduler = StrategyScheduler(
            store=self.store, broker=self.world, execution=self.engine, notifier=self.alerts
        )

    async def use(self, graph: WorkflowGraph, *, interval: int = 300, schedule: str = "") -> None:
        await self.store.save_workflow(
            workflow_id=graph.id, name=graph.id, schema_version=1, graph_json=graph.model_dump_json()
        )
        name = schedule or graph.id
        await self.store.upsert_schedule(
            schedule_id=name, workflow_id=graph.id, name=name, enabled=True, interval_seconds=interval,
            market_hours_only=True, execution_policy="AUTO",
        )

    async def loop(self, seconds: float = 0) -> None:
        """One turn of the scheduler's loop, as `StrategyScheduler._loop` runs it."""
        self.world.now += timedelta(seconds=seconds)
        self.world.quote_seen()
        now = self.world.now
        self.check()
        for work in (self.engine.reconcile_open_orders, self.engine.follow_up_exits,
                     self.scheduler.finish_exits, self.scheduler.tick_due_schedules,
                     self.scheduler.check_shares):  # fmt: skip
            try:
                await work(now_utc=now)
            except Exception as exc:
                self.world.say(f"{work.__name__} failed: {exc!r}")
        await self.check_status(now)
        self.check()

    async def check_status(self, now: datetime) -> None:
        """What the app says about shares in this turn, against the truth that it could see."""
        records = ShareRecords(StateStore(Path(":memory:")), self.world.mode)
        records._store = self._store
        for status in await records.statuses():
            if status.updated_at_utc != now or status.reason == "account_changed":
                continue
            seen = [row for row in self.world.seen if row[0] <= now - self.world.account_lag] or self.world.seen[:1]
            # Trades of other tasks in this very turn may be before or after the app's reading.
            truth = [seen[-1][3], *(row[3] for row in self.world.seen if row[0] >= now)]
            truth += [row[3] for row in self.world.seen if row[0] < now][-1:]
            owned = [row.get(status.strategy_id, ZERO) for row in truth]
            if status.guarded > max(owned):
                self.world.violated(f"{status.strategy_id} calls {status.guarded} guarded and owns {owned}")

    def check(self) -> None:
        if self.world.violations:
            raise Violation("; ".join(self.world.violations))

    async def run(self, name: str, *, by_hand: bool = False) -> StrategyRunSummary:
        return await self.scheduler.execute_schedule(name, now_utc=self.world.now, by_hand=by_hand)

    async def sale(self, owner: str) -> OrderRecord:
        """The newest sale of a strategy in the app's records."""
        return next(
            order for order in await self.store.list_orders() if (order.strategy_id, order.side) == (owner, SELL)
        )

    def kinds(self) -> set[str]:
        return {event.kind for event in self.alerts.events}


@contextlib.contextmanager
def clock_of(world: World) -> Iterator[None]:
    """The app reads the world's time, so stored times and broker times are one clock."""

    class WorldTime(datetime):
        @classmethod
        def now(cls, tz: Any = None) -> datetime:  # type: ignore[override]
            return world.now

    with contextlib.ExitStack() as stack:
        for name in _CLOCKED:
            if hasattr(import_module(name), "datetime"):
                stack.enter_context(patch(f"{name}.datetime", WorldTime))
        stack.enter_context(patch("app.engine.execution._FINAL_FILL_SECONDS", 1.0))
        stack.enter_context(patch("app.scheduler.service._LEASE_WAIT_SECONDS", 0))
        yield


@asynccontextmanager
async def desk_at(symbol: Symbol, price: str = "100") -> AsyncIterator[Desk]:
    world = World(symbol, price)
    store = StateStore(Path(":memory:"))
    with clock_of(world):
        await store.open()
        try:
            yield Desk(world, store)
        finally:
            await store.close()


# --- One random history -----------------------------------------------------


class Play:
    def __init__(self, desk: Desk, rng: random.Random) -> None:
        self.desk, self.world, self.rng = desk, desk.world, rng
        # How often the owner sells a strategy's shares by hand, and the list loses an order.
        self.by_hand = rng.choice([0, 0, 0.04, 0.1])
        self.lost_rows = rng.choice([0, 0, 0, 0.1])
        self.wild = rng.random() < 0.3
        self.alone = rng.random() < 0.3
        # Nobody but the app trades here at all.
        self.own_account = self.alone and not self.by_hand

    async def something_outside(self) -> None:
        """The market, the other program, the person, or the full stop."""
        world, rng = self.world, self.rng
        what = rng.random()
        if what < 0.28:
            _, _, start = world.bars[max(day for day in world.bars if day < world.today)]
            steps = ["0.7", "0.85", "0.95", "1.1", "1.3"] if self.wild else ["0.93", "0.96", "0.99", "1", "1.02", "1.05"]
            low, high = ("0.5", "1.5") if self.wild else ("0.88", "1.1")
            world.move(min(max(world.price * D(rng.choice(steps)), start * D(low)), start * D(high)))
        elif what < 0.55:
            if not self.alone:
                self.other_program()
        elif what < 0.55 + self.by_hand:
            name = rng.choice(["a", "b"])
            open_ = world.open_sale(name)
            own = world.owned.get(name, ZERO) - (open_.rest if open_ else ZERO)
            shares = own if rng.random() < 0.6 else min(own, D(rng.randint(1, 5)))
            if 0 < shares <= world.free:
                lost = world.others_known and rng.random() < self.lost_rows
                world.outside_order(SELL, shares, shares_of=name, unlisted=lost)
        elif what < 0.80:
            world.match(rng.choice([1, 3, 7, None]))
        elif what < 0.86:
            await self.cancel_outside([p for p in world.book if p.rest], rng.random() < 0.4)
        elif what < 0.90:
            active = not (await self.desk._store.get_kill_switch()).active
            world.say("full stop" if active else "full stop released")
            await self.desk._store.set_kill_switch(active=active, reason="user")

    def other_program(self) -> None:
        """Any size, at market or with a limit, and sometimes everything it has.

        But not the twin of an order of this app whose answer was lost, within the same 20 seconds.
        """
        world, rng = self.world, self.rng
        if world.now - world.answer_lost_at < timedelta(seconds=20):
            return
        mine = [p for p in world.book if p.rest and p.owner == OUTSIDE + OTHER and p.side is SELL]
        has = min(world.free, world.owned[OTHER] - sum((p.rest for p in mine), ZERO))
        lost = world.others_known and rng.random() < self.lost_rows
        if has > 0 and rng.random() < 0.5:
            shares = has if rng.random() < 0.3 else min(has, D(rng.choice([1, 3, 5, 10])))
            limit = str(world.price * D("1.01")) if rng.random() < 0.3 else None
            world.outside_order(SELL, shares, limit=limit, unlisted=lost)
        else:
            shares = D(rng.choice([1, 5, 10, 25]))
            limit = str(world.price * D("0.99")) if rng.random() < 0.3 else None
            world.outside_order(BUY, shares, limit=limit, price=str(world.visible_price(shares)), unlisted=lost)

    async def cancel_outside(self, open_: list[Placed], every: bool) -> None:
        """The exchange or a person cancels one order, or the other program cancels every order."""
        for placed in open_ if every else open_[:1]:
            stored = await self.desk._store.get_order(placed.order.idempotency_key)
            if stored is not None and stored.cancel_requested_by is not None:
                continue  # This app asked at the same moment. Nobody can tell the two apart.
            self.world.cancel_outside(placed, "the other program" if every else "the exchange")

    async def person_uses_the_app(self) -> None:
        """Cancel a sale, answer a proposal, or run a strategy now."""
        world, desk, rng = self.world, self.desk, self.rng
        if (proposals := await desk._store.list_pending_approvals(status=ApprovalStatus.PENDING)) and rng.random() < 0.7:
            proposal = rng.choice(proposals)
            name = proposal.workflow_id
            if proposal.intent.side is SELL and 0 < world.owned.get(name, ZERO) <= world.free and rng.random() < 0.3:
                # The person had sold them already.
                shares = world.owned[name] if rng.random() < 0.6 else D(1)
                if not self.own_account:
                    world.outside_order(SELL, shares, shares_of=name)
            world.say(f"person approves {proposal.intent.side.value} {proposal.intent.quantity} of {name}")
            world.withheld.pop(name, None)
            with contextlib.suppress(BrokerRejectedError, BrokerUnavailableError, RiskRejectedError, KillSwitchActiveError):
                await desk.engine.approve_pending_order(proposal.approval_id, now_utc=world.now)
            return
        if rng.random() < 0.6:
            sales = [p for p in world.book if p.rest and p.side is SELL and not p.owner.startswith(OUTSIDE)]
            if sales:
                placed = rng.choice(sales)
                world.say(f"person cancels {placed.number} in this app")
                with contextlib.suppress(BrokerRejectedError, BrokerUnavailableError, ValueError, KeyError):
                    await desk.engine.request_cancel(placed.order.idempotency_key, now_utc=world.now)
                    world.person_cancelled(placed)
            return
        name = rng.choice(["a", "b"])
        world.say(f"person runs {name}")
        world.withheld.pop(name, None)
        with contextlib.suppress(BrokerUnavailableError, StrategyBusyError):
            await desk.run(name, by_hand=True)

    async def turn(self) -> None:
        world, rng, desk = self.world, self.rng, self.desk
        world.faults = set(rng.sample(
            ["quote", "account", "list", "cut off", "bars", "submit lost", "submit answer", "refuse",
             "cancel refused", "cancel answer"], rng.choice([0, 0, 0, 0, 1, 1, 2]),
        ))  # fmt: skip
        if world.faults:
            world.say(f"faults {sorted(world.faults)}")
        world.liquid = rng.random() < 0.4
        world.meanwhile = {
            what: self.something_outside
            for what in ("submit", "cancel", "list", "account") if rng.random() < 0.15
        }  # fmt: skip
        if rng.random() < 0.12:
            world.life.left = rng.randint(1, 200)
        try:
            for _ in range(rng.choice([0, 1, 1, 2])):
                await self.something_outside()
            if rng.random() < 0.18:
                await self.person_uses_the_app()
            wait = rng.choice([5, 20, 30, 60, 90, 300])
            if rng.random() < 0.5 and any(world.open_sale(name) for name in ("a", "b")):
                # The moment that a sale is ended in: part of it fills, then the price falls away.
                world.say("a sudden fall")
                world.match(rng.randint(1, 4))
                world.move(world.price * D("0.94"))
                wait = rng.choice([5, 20])
            if world.life.left is None and rng.random() < 0.1:
                await self.two_at_once(wait)
            else:
                await desk.loop(wait)
        except Died:
            world.say("the app died and starts again")
            world.answer_lost_at = world.now + timedelta(seconds=25)
        if world.life.dead:
            world.faults, world.meanwhile = set(), {}
            desk.start()
            await desk.scheduler.recover()
        world.life.left = None

    async def two_at_once(self, seconds: int) -> None:
        """A run by hand in the middle of the loop, in this process or in an older one."""
        name, now = self.rng.choice(["a", "b"]), self.world.now + timedelta(seconds=seconds)
        old = Desk(self.world, self.desk._store) if self.rng.random() < 0.5 else self.desk
        self.world.life, old.alerts.events = self.desk.life, self.desk.alerts.events
        self.world.say(f"person runs {name} at the same time")
        self.world.withheld.pop(name, None)

        async def by_hand() -> None:
            with contextlib.suppress(BrokerUnavailableError, StrategyBusyError):
                await old.scheduler.execute_schedule(name, now_utc=now, by_hand=True)

        await asyncio.gather(self.desk.loop(seconds), by_hand())

    async def calm_hour(self) -> None:
        """Everything works again. No sale that the engine ended may stay unfinished."""
        world, desk = self.world, self.desk
        world.faults, world.meanwhile = set(), {}
        await desk._store.set_kill_switch(active=False)
        # A list that was five minutes late makes the app wait longer than that for the last fills.
        for _ in range(16):
            await desk.loop(61)
        for order in await desk._store.list_unfinished_exits(
            mode=world.mode, since=world.now - timedelta(hours=12)
        ):
            schedule = await desk._store.get_schedule(order.strategy_id) or {}
            waits = f"sale_waits:{order.symbol.canonical}" in str(schedule.get("notices"))
            just_now = world.now - (order.cancelled_at_utc or world.now) < timedelta(minutes=8)
            if order.status is OrderStatus.CANCELLED and not (waits or just_now):
                raise Violation(f"{order.strategy_id} does not finish its sale {order.broker_order_id}")
        for name in ("a", "b"):
            sales = [p for p in world.ours if p.owner == name and p.side is SELL and p.at.date() == world.now.date()]
            if (
                not sales or sales[-1].cancelled_by in (None, "app") or sales[-1].filled() == sales[-1].quantity
                or not world.owned.get(name) or world.withheld.get(name, (None,))[0] == world.today
            ):  # fmt: skip
                continue
            # Somebody else cancelled it, so the strategy decided again, and the owner can see what.
            since = sales[-1].cancelled_at or world.now
            proposals = await desk._store.list_pending_approvals(limit=1000)
            told = [e for e in desk.alerts.events if e.occurred_at_utc >= since and e.severity == "critical"]
            if not told and not any(p.workflow_id == name and p.created_at_utc >= since for p in proposals):
                schedule = await desk._store.get_schedule(name) or {}
                if "sale_waits:" in str(schedule.get("notices")):
                    continue  # The owner sees that it wants to sell, and what it waits for.
                newest = await desk.sale(name)
                if newest.broker_order_id != sales[-1].number:
                    continue  # It sent another one, which the broker refused or did not answer.
                raise Violation(f"{name} gives up its sale {sales[-1].number}, which it did not cancel")

    async def whole(self) -> None:
        world, rng, desk = self.world, self.rng, self.desk
        world.list_lag = timedelta(seconds=rng.choice([0, 0, 20, 60, 120, 200, 300]))
        world.account_lag = timedelta(seconds=rng.choice([0, 0, 10]))
        for name in ("a", "b"):
            guard = rng.choice([None, {"stop_loss_pct": "0.05", "reentry_cooldown_bars": rng.choice([0, 3])}])
            sizes = [5, 10, 70] if world.symbol == KR else [5, 10]
            graph = strategy(name, world.symbol, quantity=rng.choice(sizes), guard=guard,
                             hold_above=str(world.price * rng.randint(85, 101) / 100),
                             order_kind=rng.choice(["market", "limit"]))  # fmt: skip
            await desk.use(graph, interval=rng.choice([300, 300, 86400]))
            if rng.random() < 0.35:
                await desk._store.execute_autocommit(
                    "UPDATE strategy_schedules SET execution_policy = 'APPROVAL_REQUIRED' WHERE schedule_id = ?",
                    (name,),
                )
        extra = random.Random(rng.random())  # new choices, which leave the old histories as they were
        if self.own_account:
            world.fee = extra.choice([ZERO, D("0.00015"), D("0.0025")])
        elif rng.random() < 0.7:
            world.outside_order(BUY, rng.choice([5, 10, 40]))
            world.now += timedelta(minutes=2)
        days = DAYS[: rng.choice([2, 3])]
        splits, paid = [1, 1, 1, 2, 5], False
        for day in days:
            if day != days[0]:
                split = rng.choice(splits)
                splits = splits if split == 1 else [1]
                world.next_day(day, split)
                if self.own_account and split == 1 and world.held >= 10 and extra.random() < 0.3 and not paid:
                    # Once, because two together can be the shares of a 3:2 split.
                    paid = True
                    world.dividend(extra.randint(1, 3))
            for _ in range(rng.randint(8, 18)):
                await self.turn()
            if rng.random() < 0.4:
                world.say("a calm hour")
                await self.calm_hour()
        # A quiet day on which every strategy wants out and everything works again.
        world.next_day(DAYS[len(days)])
        world.faults, world.meanwhile, world.liquid = set(), {}, True
        await desk._store.set_kill_switch(active=False)
        await desk._store.execute_autocommit("UPDATE strategy_schedules SET execution_policy = 'AUTO'")
        world.move(world.price * D("0.08"))
        world.say("a quiet day")
        for hour in range(2):  # A daily strategy may be due only some hours later.
            world.now += timedelta(hours=2 * hour)
            for _ in range(14):
                await desk.loop(61)
        await self.check_the_end()

    async def check_the_end(self) -> None:
        orders = await self.desk._store.list_orders(limit=1000)
        for name in ("a", "b"):
            # Sales by hand can take more than the person and the other program have.
            left = min(self.world.owned.get(name, ZERO), self.world.held)
            unconfirmed = [
                o for o in orders if o.strategy_id == name and o.status is OrderStatus.UNKNOWN_SUBMIT
            ]
            if left and self.own_account and not unconfirmed:
                raise Violation(f"{name} still holds {left} shares of an account that nobody else trades")
            for sale in unconfirmed:
                # Another sale of as many shares at the same time leaves it to the operator.
                if sale.side is SELL and not any(
                    p.side is SELL and p.quantity == sale.quantity
                    # The timezone of the US list is not confirmed, so there every order counts.
                    and abs(p.at - sale.created_at_utc)
                    < (timedelta(minutes=12) if self.world.symbol == KR else timedelta(days=3))
                    for p in self.world.book
                ):  # fmt: skip
                    raise Violation(f"{name} never learns that a sale did not arrive")
            if not left or (unconfirmed and "order_unknown_submit" in self.desk.kinds()):
                continue
            records = self.desk.scheduler.ownership.records
            shown = next((s for s in await records.statuses(name)), None)
            told = [e for e in self.desk.alerts.events
                    if e.kind == "shares_not_protected" and e.details["strategy_id"] == name]  # fmt: skip
            if self.world.was_split and "order_unknown_submit" in self.desk.kinds():
                # A split before the app learned that its purchase had filled. The owner knew of that.
                continue
            if shown is None or not shown.reason or not told:
                raise Violation(f"{name} still holds {left} shares, and nobody was told ({shown})")
            if shown.bought < left and not self.world.was_split:
                raise Violation(f"{name} has {left} shares and the app shows {shown.bought}")


async def play(seed: int) -> Counter[str]:
    """One history. Returns how often things happened that make it worth playing."""
    rng = random.Random(seed)
    symbol = rng.choice([KR, US])
    async with desk_at(symbol, "70000" if symbol == KR else "100") as desk:
        try:
            await Play(desk, rng).whole()
        except Exception as exc:
            exc.add_note("\n".join([f"seed {seed} on {desk.world.symbol.canonical}", *desk.world.log[-60:]]))
            raise
        book = desk.world.book
        sales = [p for p in book if p.side is SELL and p.filled() and not p.owner.startswith(OUTSIDE)]
        by_hand = [p for p in book if p.filled() and p.owner in (OUTSIDE + "a", OUTSIDE + "b")]
        left = [name for name in ("a", "b") if desk.world.owned.get(name)]
        return Counter({
            "sales of strategies": len(sales), "sales by hand": len(by_hand),
            "orders of the other program": sum(p.owner == OUTSIDE + OTHER for p in book),
            "strategies that bought": len({p.owner for p in book if p.side is BUY and p.filled()} & {"a", "b"}),
            "strategies with shares left, and told": len(left),
        })  # fmt: skip


def _result(seed: int) -> str | Counter[str]:
    logging.disable(logging.CRITICAL)
    try:
        return asyncio.run(play(seed))
    except Exception as exc:
        notes = "\n".join(getattr(exc, "__notes__", ()))
        return f"{type(exc).__name__}: {exc}\n{notes}"


def main() -> int:
    from concurrent.futures import ProcessPoolExecutor

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seeds", type=int, default=3000)
    parser.add_argument("--first", type=int, default=0)
    parser.add_argument("--processes", type=int, default=5)
    args = parser.parse_args()
    seeds = range(args.first, args.first + args.seeds)
    failed: list[tuple[int, str]] = []
    happened: Counter[str] = Counter()
    with ProcessPoolExecutor(args.processes) as pool:
        for seed, result in zip(seeds, pool.map(_result, seeds, chunksize=10), strict=True):
            if isinstance(result, str):
                failed.append((seed, result))
            else:
                happened += result
    for seed, failure in failed[:3]:
        print(f"--- {seed}\n{failure}")
    print(dict(happened))
    print(f"{len(seeds)} histories, {len(failed)} failed: {[seed for seed, _ in failed[:30]]}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
