"""Which shares of the account are a strategy's own (B.1).

The account has one position per stock, whoever trades it. A strategy bought what its stored orders
say. The broker's order list shows what everybody else traded, but not whose shares a sale took: the
other program's own, or the strategy's, sold by hand. So two counts are kept. `Part.shares` is what
the strategy may still have, and it decides what to buy. `Part.sure` is what no outside sale can have
taken, and nothing beyond it is sold. The owner can say which of the two is true.

A split changes the count too. Only a rebased price history proves one, and only the account shows
when its shares arrived.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from decimal import ROUND_DOWN, Decimal
from itertools import permutations

from app.db.share_records import AccountLook, ListedOrder, ShareEvent, ShareEventKind
from app.domain.models import OrderRecord, OrderSide, OrderStatus
from app.engine.market_hours import exchange_trading_date
from app.workflow.models import OHLCVBar
from app.workflow.registry import HoldingUnclear, StrategyHolding

_ZERO = Decimal("0")
_ONE = Decimal("1")
_CLOSED = (OrderStatus.FILLED, OrderStatus.CANCELLED, OrderStatus.REJECTED)

# A fill on another venue can lie just outside the day's bar, and KIS rounds adjusted prices.
PRICE_TOLERANCE = Decimal("1.05")
# New shares for each old one. Dividends and rights issues rebase prices by less than the smallest.
SPLIT_RATIOS = tuple(
    ratio
    for whole in ("1.5", "2", "3", "4", "5", "6", "7", "8", "10", "15", "20", "25", "30", "40", "50", "100")
    for ratio in (Decimal(whole), _ONE / Decimal(whole))
)
_SMALLEST_US_SPLIT = Decimal("2")
# KIS restarts its order numbers every day, so a number identifies an order only near its own time.
ORDER_NUMBER_REUSE = timedelta(hours=12)
# Between this computer's clock and the broker's order time.
_CLOCK_SLACK = timedelta(seconds=10)
# The US list does not say which timezone its times have. Until an order of our own shows it, they
# may be this much earlier than the truth.
_UNKNOWN_ZONE = timedelta(hours=14)
# How exactly the average cost must follow from the listed fills.
_COST_ROUNDING = Decimal("0.00002")
# The most that a purchase fee adds, if the broker counts it in the average cost.
PURCHASE_FEE = Decimal("0.003")
# With more trades between two looks, only the order in which they were sent is tried.
_MOST_TRADES_IN_ANY_ORDER = 5

# Side, shares, and price of what filled since the last look.
_Trade = tuple[OrderSide, Decimal, Decimal | None]


@dataclass
class Purchase:
    """One BUY with a confirmed fill."""

    at_utc: datetime
    trading_date: date
    paid: Decimal | None
    has_mode: bool
    # Shares held now for each share bought: 50 after a 50:1 split.
    split: Decimal = _ONE

    @property
    def paid_per_current_share(self) -> Decimal | None:
        return self.paid / self.split if self.paid is not None else None


@dataclass
class Part:
    """Some shares of a position, with their cost and the purchases since it last held none."""

    shares: Decimal = _ZERO
    # The shares among them that nobody else can have sold.
    sure: Decimal = _ZERO
    cost: Decimal | None = _ZERO
    purchases: list[Purchase] = field(default_factory=list)
    # The first purchase, or the owner's word about the count. Trades before it do not matter.
    since: datetime | None = None

    def clear(self) -> None:
        self.shares, self.sure, self.cost, self.purchases = _ZERO, _ZERO, _ZERO, []
        self.since = None

    def buy(self, order: OrderRecord, day: date) -> None:
        if self.shares == _ZERO:
            self.clear()
            self.since = order.created_at_utc
        paid = order.avg_fill_price
        self.purchases.append(
            Purchase(order.created_at_utc, day, paid, has_mode=order.mode is not None)
        )
        self.shares += order.filled_qty
        self.sure += order.filled_qty
        if self.cost is not None:
            self.cost = self.cost + order.filled_qty * paid if paid is not None else None

    def sell(self, quantity: Decimal, *, sure: bool = True) -> None:
        """With `sure=False` the shares are gone without a sale of this owner."""
        if quantity >= self.shares:
            self.clear()
            return
        self.sure = min(self.shares - quantity, max(_ZERO, self.sure - quantity) if sure else self.sure)
        if self.cost is not None:
            self.cost -= self.cost * quantity / self.shares
        self.shares -= quantity

    def state(self, event: ShareEvent) -> None:
        """The owner knows how many shares are left."""
        if not event.amount:
            self.clear()
            return
        if not self.shares:
            self.cost = None
        elif event.amount > self.shares:
            # Nothing but a split adds shares without an order, and it costs nothing.
            for purchase in self.purchases:
                purchase.split *= event.amount / self.shares
        elif self.cost is not None:
            self.cost *= event.amount / self.shares
        self.shares = self.sure = event.amount
        self.since = event.at_utc

    def split(self, ratio: Decimal) -> None:
        self.shares = (self.shares * ratio).to_integral_value(rounding=ROUND_DOWN)
        self.sure = (self.sure * ratio).to_integral_value(rounding=ROUND_DOWN)
        for purchase in self.purchases:
            purchase.split *= ratio

    @property
    def average(self) -> Decimal | None:
        return self.cost / self.shares if self.cost is not None and self.shares else None


def order_day(order: OrderRecord) -> date:
    return exchange_trading_date(order.symbol.exchange, order.created_at_utc)


def may_still_fill(order: OrderRecord) -> bool:
    """Whether the broker has not said the last word on this order."""
    return (order.status not in _CLOSED or order.final_fill_unknown) and (
        order.filled_qty < order.quantity
    )


def without_zeros(number: str) -> str:
    return number.strip().lstrip("0") or "0"


def _is_row_of(row: ListedOrder, order: OrderRecord) -> bool:
    return (
        order.broker_order_id is not None
        and without_zeros(order.broker_order_id) == row.number
        and order.side is row.side
        and abs(row.ordered_at_utc - order.created_at_utc) < ORDER_NUMBER_REUSE
    )


def split_by_sender(
    orders: Sequence[OrderRecord], listed: Sequence[ListedOrder]
) -> tuple[list[OrderRecord], list[ListedOrder], timedelta]:
    """This app's orders with every fill the list shows, the listed orders of all others, and how
    much later than listed those may really have been sent."""
    numbered = [order for order in orders if order.broker_order_id is not None]
    known: dict[str, ListedOrder] = {}
    outside: list[ListedOrder] = []
    zone_known = False
    for row in listed:
        mine = next((order for order in numbered if _is_row_of(row, order)), None)
        if mine is None:
            outside.append(row)
            continue
        known[mine.idempotency_key] = row
        sent = mine.submit_started_at_utc or mine.created_at_utc
        zone_known = zone_known or abs(row.ordered_at_utc - sent) < timedelta(minutes=5)
    completed = [
        order.model_copy(update={"filled_qty": row.filled, "avg_fill_price": row.price or order.avg_fill_price})
        if order.idempotency_key in known
        and (row := known[order.idempotency_key]).filled > order.filled_qty
        else order
        for order in orders
    ]
    domestic = all(order.symbol.exchange.is_domestic_kr for order in orders)
    slack = _CLOCK_SLACK if domestic or zone_known else _UNKNOWN_ZONE
    return completed, outside, slack


class ShareBook:
    """The shares of each strategy and person who ordered through this app, in today's count."""

    def __init__(
        self,
        orders: Sequence[OrderRecord],
        *,
        today: date,
        outside: Sequence[ListedOrder] = (),
        slack: timedelta = _CLOCK_SLACK,
        events: Sequence[ShareEvent] = (),
        bars: Mapping[date, OHLCVBar] | None = None,
        quotes: Mapping[date, tuple[Decimal, Decimal]] | None = None,
    ) -> None:
        """`orders` holds every order of one stock, oldest first, and `outside` everybody else's,
        which may have been sent up to `slack` later than listed.
        `bars` are the stock's days in today's price basis, `quotes` the lowest and highest price
        the app read on each day."""
        self._splits = _rebased_days(orders, bars or {}, quotes or {})
        self._rebased_for_dividends = any(not o.symbol.exchange.is_domestic_kr for o in orders)
        self._parts: dict[str, Part] = {}
        self._replay(orders, outside, slack, events)
        self.traded_today = any(order_day(o) == today and moves(o) for o in orders)
        # Something may still change the count, so a difference to the account proves nothing.
        self.settled = not self.traded_today and not any(may_still_fill(o) for o in orders)

    @property
    def total(self) -> Decimal:
        return sum((part.shares for part in self._parts.values()), _ZERO)

    @property
    def held_since(self) -> datetime | None:
        """Since when some strategy has shares. Every outside sale after that matters."""
        return min((p.since for p in self._parts.values() if p.shares and p.since), default=None)

    @property
    def first_day(self) -> date | None:
        """The oldest purchase whose shares a split may have changed."""
        return min((p.purchases[0].trading_date for p in self._parts.values() if p.purchases), default=None)

    def part(self, strategy_id: str) -> Part:
        return self._parts.get(strategy_id, Part())

    def exceeds(self, held: Decimal) -> bool:
        """Whether an account of `held` shares proves that some of these are gone."""
        parts = self._parts.values()
        return any(p.shares > held for p in parts) or sum((p.sure for p in parts), _ZERO) > held

    def others_sure(self, strategy_id: str) -> Decimal:
        return sum((p.sure for who, p in self._parts.items() if who != strategy_id), _ZERO)

    def splits_to_come(self) -> set[Decimal]:
        """Splits that the price history shows and the account has not shown yet."""
        return {self._not_arrived(purchase) for p in self._parts.values() for purchase in p.purchases} - {_ONE}

    def _not_arrived(self, purchase: Purchase) -> Decimal:
        ratio = self._splits.get(purchase.trading_date, purchase.split) / purchase.split
        if ratio not in SPLIT_RATIOS or (self._rebased_for_dividends and ratio < _SMALLEST_US_SPLIT and ratio > _ONE):
            # Years of dividends lower old US bars as well, and the price has not moved.
            return _ONE
        return ratio

    def average(self, strategy_id: str) -> Decimal | None:
        """What the strategy paid per share, in the basis of today's price."""
        part = self.part(strategy_id)
        found = part.average
        if found is None or not part.purchases:
            return found
        # The price can move before the new shares arrive, as with Korean bonus issues.
        return found / max(self._not_arrived(purchase) for purchase in part.purchases)

    def _replay(
        self, orders: Sequence[OrderRecord], outside: Sequence[ListedOrder], slack: timedelta,
        events: Sequence[ShareEvent],
    ) -> None:  # fmt: skip
        # An outside sale reserves shares that the account held when it was ordered. Shares that a
        # strategy ordered later are not among them.
        # A run looks at the account before it orders, at the same stored time.
        steps: list[tuple[datetime, int, OrderRecord | ListedOrder | ShareEvent]] = [
            *((event.at_utc, 0, event) for event in events),
            *((order.created_at_utc, 1, order) for order in orders),
            *(
                (row.ordered_at_utc + slack, 2, row)
                for row in outside
                if row.side is OrderSide.SELL and row.filled
            ),
        ]
        day: date | None = None
        # Fills of the same day may not have reached the account when a later order was sent.
        bought_today = _ZERO
        for _, _, step in sorted(steps, key=lambda item: item[:2]):
            if isinstance(step, ListedOrder):
                self._take(step.filled)
            elif isinstance(step, ShareEvent):
                self._change(step)
            else:
                if order_day(step) != day:
                    day, bought_today = order_day(step), _ZERO
                if step.held_qty_before is not None:
                    self._limit_to(step.held_qty_before + bought_today)
                if step.filled_qty == _ZERO:
                    continue
                part = self._parts.setdefault(step.strategy_id, Part())
                if step.side is OrderSide.BUY:
                    part.buy(step, day)
                    bought_today += step.filled_qty
                else:
                    not_own = max(_ZERO, step.filled_qty - part.sure)
                    part.sell(step.filled_qty)
                    self._take(not_own, but=part)

    def _take(self, quantity: Decimal, *, but: Part | None = None) -> None:
        """A sale that may have taken the shares of any strategy."""
        for part in self._parts.values():
            if part is not but:
                part.sure = max(_ZERO, part.sure - quantity)

    def _limit_to(self, held: Decimal) -> None:
        self._take(max(_ZERO, sum((p.sure for p in self._parts.values()), _ZERO) - held))
        for part in self._parts.values():
            if part.shares > held:
                part.sell(part.shares - held, sure=False)

    def _change(self, event: ShareEvent) -> None:
        if event.kind is ShareEventKind.SPLIT:
            for part in self._parts.values():
                part.split(event.amount)
        elif event.kind is ShareEventKind.LOST:
            self._take(event.amount)
        elif event.kind is ShareEventKind.UNKNOWN:
            self._take(self.total)
        elif event.kind is ShareEventKind.LIMIT:
            self._limit_to(event.amount)
        else:
            self._parts.setdefault(event.strategy_id, Part()).state(event)


@dataclass(frozen=True)
class Change:
    """How the account got from the last look to now, as far as the listed orders say."""

    explained: bool
    split: Decimal = _ONE
    # Shares that left without a listed order. None when unlisted trades may hide more sales.
    lost: Decimal | None = None


def expected_change(
    look: AccountLook, listed: Sequence[ListedOrder], *, held: Decimal, avg_cost: Decimal,
    splits: Iterable[Decimal], unit: Decimal, today_since: datetime, fee: Decimal = _ZERO,
) -> Change:  # fmt: skip
    """Whether the listed orders and the known splits explain the account's count and cost.

    A purchase always moves the average cost, so the cost reveals one that a sale of as many shares
    hides in the count. Only a purchase at exactly the average cost stays invisible. The broker
    divides an amount in whole `unit`s by the shares, and lists the price of an order that filled in
    parts in whole `unit`s too. `fee` is the most that a purchase fee may add. A split happens overnight, so it multiplies
    what was there and traded before `today_since`, and nothing after it.
    """
    trades: list[_Trade] = []
    earlier: list[bool] = []
    for row in listed:
        old = row.counted or _ZERO
        known = row.counted is not None and row.counted_price is not None
        if row.filled == old:
            continue
        if look.held and not look.explained and row.ordered_at_utc <= look.at_utc and not row.is_new:
            # That look did not check the list, so its shares may contain these fills already.
            continue
        price = row.price
        if price is not None and old and known and row.counted_price is not None:
            price = (row.filled * price - old * row.counted_price) / (row.filled - old)
        trades.append((row.side, row.filled - old, price))
        earlier.append(row.ordered_at_utc < today_since)
    paid = sum((q * p for side, q, p in trades if side is OrderSide.BUY and p is not None), _ZERO)
    slack = max(avg_cost * _COST_ROUNDING, unit if paid else unit / held) if held else _ZERO
    with_fee = slack + fee * paid / held if held else _ZERO

    def after(split: Decimal) -> tuple[Decimal, bool]:
        """The shares that there should be, and whether the cost fits."""
        start = replace(
            look, held=look.held * split, avg_cost=look.avg_cost / split if look.avg_cost is not None else None
        )
        since = [
            (side, q * split, p / split if p is not None else None) if old else (side, q, p)
            for (side, q, p), old in zip(trades, earlier, strict=True)
        ]
        shares = start.held + sum((q if side is OrderSide.BUY else -q for side, q, _ in since), _ZERO)
        fits = not held or any(
            cost is None or -slack <= avg_cost - cost <= with_fee for cost in _costs_after(start, since)
        )
        return shares, fits

    for split in (_ONE, *sorted(splits)):
        # A split changes both. If only the cost fell, half of the new shares may be sold already.
        shares, fits = after(split)
        if shares.to_integral_value(rounding=ROUND_DOWN) == held and fits:
            return Change(explained=True, split=split)
    shares, fits = after(_ONE)
    # Sales leave the cost as it is. So with no purchase in between, an equal cost proves that nobody
    # bought, and that no more was sold than is missing.
    bought = any(side is OrderSide.BUY for side, _, _ in trades)
    alone = shares > held and not bought and fits
    return Change(explained=False, lost=shares - held if alone else None)


def _costs_after(look: AccountLook, trades: Sequence[_Trade]) -> list[Decimal | None]:
    """The average cost that the trades can have led to. None stands for any.

    The list says when an order was sent and not when it filled, and a sale before a purchase gives
    another average than one after it.
    """
    if look.avg_cost is None or any(price is None for side, _, price in trades if side is OrderSide.BUY):
        return [None]
    if len({side for side, _, _ in trades}) < 2:
        orders: Iterable[Sequence[_Trade]] = [trades]
    elif len(trades) <= _MOST_TRADES_IN_ANY_ORDER:
        orders = permutations(trades)
    else:
        orders = [trades]  # As sent. True for market orders.
    found: list[Decimal | None] = []
    for order in orders:
        shares, cost = look.held, look.avg_cost
        for side, quantity, price in order:
            if side is OrderSide.BUY and price is not None:
                cost = (cost * shares + price * quantity) / (shares + quantity)
            shares = max(_ZERO, shares + (quantity if side is OrderSide.BUY else -quantity))
        found.append(cost)
    return found


def moves(order: OrderRecord) -> bool:
    """Whether it changed the share count, or still may."""
    return order.filled_qty > _ZERO or may_still_fill(order)


def _rebased_days(
    orders: Sequence[OrderRecord],
    bars: Mapping[date, OHLCVBar],
    quotes: Mapping[date, tuple[Decimal, Decimal]],
) -> dict[date, Decimal]:
    """The split since each order day: what was paid does not fit that day's bar any more."""
    found: dict[date, Decimal] = {}
    for order in orders:
        # An order that never filled still says what the account held on its day.
        day, paid = order_day(order), order.avg_fill_price or order.reference_price
        bar = bars.get(day)
        if bar is None or paid is None or paid <= _ZERO or bar.low <= _ZERO or day in found:
            continue
        low, high = bar.low, bar.high
        if low / PRICE_TOLERANCE <= paid <= high * PRICE_TOLERANCE:
            continue
        # A wide day can fit a price at 4:1 as well as at 5:1. The other prices of that day decide,
        # and if they do not, the smaller count: too few shares harm nobody else.
        seen = (paid, *quotes.get(day, ()))
        for prices, slack in ((seen, _ONE), (seen, PRICE_TOLERANCE), ((paid,), PRICE_TOLERANCE)):
            fitting = [
                r for r in SPLIT_RATIOS if all(low / slack <= price / r <= high * slack for price in prices)
            ]
            if fitting:
                found[day] = min(fitting)
                break
    return found


def strategy_holding(
    book: ShareBook, orders: Sequence[OrderRecord], *, strategy_id: str, held: Decimal, today: date,
    outside: Sequence[ListedOrder] = (), explained: bool = True,
) -> StrategyHolding:  # fmt: skip
    """What `strategy_id` may sell. An order whose outcome is open counts against it: a purchase as
    not bought, a sale as sold.

    `explained`: the broker's list accounts for every change of the position. If not, nothing may be
    sold, because the missing trade may be a sale of these shares.
    """
    own_orders = [order for order in orders if order.strategy_id == strategy_id]
    waiting = [order for order in orders if may_still_fill(order)]

    def rest(side: OrderSide, *, mine: bool, todays: bool) -> Decimal:
        return sum(
            (
                o.quantity - o.filled_qty
                for o in waiting
                if o.side is side
                and (o.strategy_id == strategy_id) is mine
                and (order_day(o) == today) is todays
                and (mine or not o.has_left_account(held))
            ),
            _ZERO,
        )

    part = book.part(strategy_id)
    # Orders of an earlier day that nobody has settled yet. The sale counts as filled and the
    # purchase as not. The account says so too, or the strategy waits.
    late_sale = rest(OrderSide.SELL, mine=True, todays=False)
    late_purchase = rest(OrderSide.BUY, mine=True, todays=False)
    own, possible = max(_ZERO, part.sure - late_sale), max(_ZERO, part.shares - late_sale)
    late = (late_sale > _ZERO or late_purchase > _ZERO) and held > book.total - late_sale
    if not book.traded_today:
        own = min(own, held)
    possible = max(own, min(possible, held))
    todays = [order for order in own_orders if order_day(order) == today and moves(order)]
    # The rest of an ended sale may be sold again today. Anything else waits: the account may show
    # today's fills late, and a second order could repeat the first.
    ended_sales = all(
        o.side is OrderSide.SELL and o.status is OrderStatus.CANCELLED and not may_still_fill(o)
        for o in todays
    )
    unclear = None
    if late or not ended_sales:
        unclear = HoldingUnclear.ORDER_OPEN
    if possible > own:
        unclear = HoldingUnclear.OUTSIDE_SALE
    if possible and not explained:
        unclear = HoldingUnclear.ACCOUNT_CHANGED
    return StrategyHolding(
        own,
        unclear,
        disputed=possible - own,
        unsettled=late,
        reserved=sum(
            (
                (o.quantity - o.filled_qty) * (o.reference_price or o.limit_price or _ZERO)
                for o in todays
                if o.side is OrderSide.BUY and may_still_fill(o)
            ),
            _ZERO,
        ),
        buying=rest(OrderSide.BUY, mine=True, todays=True),
        selling=rest(OrderSide.SELL, mine=True, todays=True),
        locked=rest(OrderSide.SELL, mine=False, todays=True)
        + sum(
            (
                row.quantity - row.filled
                for row in outside
                if row.is_open
                and row.side is OrderSide.SELL
                and exchange_trading_date(orders[0].symbol.exchange, row.ordered_at_utc) == today
            ),
            _ZERO,
        ),
        avg_cost=book.average(strategy_id),
    )
