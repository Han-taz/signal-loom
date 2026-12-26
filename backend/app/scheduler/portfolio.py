"""Broker account snapshot plus what stored orders and prices prove about it (B.1, B.2)."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from app.brokers.base import BrokerAdapter
from app.db.bar_history import BarCoverage
from app.db.share_records import (
    AccountLook,
    ListedOrder,
    ShareEvent,
    ShareEventKind,
    ShareRecords,
    ShareStatus,
)
from app.db.store import StateStore
from app.domain.models import (
    AccountSnapshot,
    ApprovalStatus,
    OrderRecord,
    OrderSide,
    Position,
    Symbol,
)
from app.engine.market_calendar import market_of, market_timezone
from app.engine.market_hours import (
    exchange_trading_date,
    latest_session_event_utc,
    session_close_utc,
    session_open_utc,
    session_started,
)
from app.market.bar_history import BarHistoryService
from app.scheduler.order_list import OrderList, Reach
from app.scheduler.position_ledger import purchases_of_position
from app.scheduler.strategy_shares import (
    PRICE_TOLERANCE,
    PURCHASE_FEE,
    SPLIT_RATIOS,
    Change,
    Purchase,
    ShareBook,
    expected_change,
    may_still_fill,
    moves,
    order_day,
    split_by_sender,
    strategy_holding,
    without_zeros,
)
from app.workflow.models import OHLCVBar
from app.workflow.registry import HoldingUnclear, PeakUnknown, StrategyHolding

ZERO = Decimal("0")
_ALL_APPROVALS = 1000

# How long the search for a split may hold up a sale. Without an answer the stored counts stand.
_SPLIT_CHECK_SECONDS = 4.0
# The same for the broker's order list. Without it, a changed account blocks the sale. A paper account
# reads nine pages in this time. The node that asks has twenty seconds in all.
_LIST_SECONDS = 12.0
# Two runs that look at the same moment. The second starts over with the look of the first.
_LOOKS_AT_ONCE = 3
# While the account does not change, a list this old still explains it.
_LIST_AGE = timedelta(minutes=4)

logger = logging.getLogger(__name__)


def _into(bar: OHLCVBar, price: Decimal) -> Decimal:
    return min(max(price, bar.low), bar.high)


def _distance(bar: OHLCVBar, price: Decimal) -> Decimal:
    nearest = _into(bar, price)
    return max(price / nearest, nearest / price)


def _entry_day_peak(bar: OHLCVBar, prices: Sequence[Decimal]) -> Decimal:
    """Highest of the close and the prices paid or read after the purchase.

    A rights issue, or a split whose new shares arrive days later, moves the bar and not the share
    count. Such a price has no known value in today's basis, and the day's high is no substitute
    because it may predate the purchase.
    """
    fitting = [_into(bar, price) for price in prices if _distance(bar, price) <= PRICE_TOLERANCE]
    return max([bar.close, *fitting])


def _same_basis(bar: OHLCVBar, purchase: Purchase) -> bool:
    """Whether the bar of a purchase counts in the shares held now."""
    paid, now = purchase.paid, purchase.paid_per_current_share
    if paid is None or now is None:
        return purchase.split == 1
    if now * PRICE_TOLERANCE < bar.low:
        # Dividends and rights issues only lower old bars, so a split is missing in these.
        return False
    if purchase.split == 1 or _distance(bar, now) <= PRICE_TOLERANCE:
        return True
    return _distance(bar, now) < _distance(bar, paid)


@dataclass(frozen=True)
class _Owners:
    """The records of one stock, and whose shares they make them."""

    orders: list[OrderRecord]
    # The broker's list, with this app's orders and without them.
    listed: list[ListedOrder]
    outside: list[ListedOrder]
    book: ShareBook
    # False while the account differs from what the list explains.
    explained: bool = True

    @property
    def alone(self) -> bool:
        """Whether the list shows no order of others on this stock."""
        return not self.outside


def _progress(owners: _Owners) -> str:
    """What the list says by now. While it does not change, waiting for it goes on."""
    return f"{len(owners.listed)}:{sum(row.filled for row in owners.listed)}"


def held_in(account: AccountSnapshot, symbol: Symbol) -> tuple[Decimal, Decimal]:
    """Shares and average cost of a stock on every venue of its market."""
    positions = [
        position
        for position in account.positions
        if position.symbol.ticker == symbol.ticker
        and position.symbol.exchange.currency == symbol.exchange.currency
    ]
    held = sum((position.quantity for position in positions), ZERO)
    paid = sum((item.quantity * item.avg_cost for item in positions), ZERO)
    return held, positions[0].avg_cost if len(positions) == 1 else paid / held if held else ZERO


def _look_of_last_order(orders: Sequence[OrderRecord]) -> AccountLook | None:
    """Before the first look, the newest order says what the account held when it was sent."""
    known = [order for order in orders if order.held_qty_before is not None]
    last = next((order for order in known if order.created_at_utc == known[-1].created_at_utc), None)
    if last is None or last.held_qty_before is None:
        return None
    return AccountLook(last.created_at_utc, last.held_qty_before, None, explained=False)


def _look_before_first_order(owners: _Owners) -> AccountLook | None:
    """An account without the stock, before the oldest purchase whose shares are still here. If the
    orders since then give the count and the cost of now, nobody has taken any of them."""
    since = owners.book.held_since
    first = next((o for o in owners.orders if since is not None and o.created_at_utc >= since), None)
    if first is None or first.held_qty_before:
        return None
    return AccountLook(first.created_at_utc, ZERO, ZERO, explained=False)


def _since_look(look: AccountLook, owners: _Owners) -> tuple[list[ListedOrder], bool]:
    """The list, with our own orders as far as this app knows better. The flag says that it does.

    A run looks before it orders, so an order stored later than the look counts from zero, whatever
    the broker's clock says. A fill that another reader saw may be missing in the stored list.
    """
    outside = {id(row) for row in owners.outside}
    # Sent after the look, and the answer with their number was lost. A listed twin may be one of them.
    lost = [
        (order.side, order.quantity)
        for order in owners.orders
        if order.broker_order_id is None and order.created_at_utc >= look.at_utc and may_still_fill(order)
    ]
    ours = {row.number: row for row in owners.listed if id(row) not in outside}
    since = look.at_utc.replace(microsecond=0)
    rows = [
        replace(row, counted=ZERO, is_new=True)
        if row.counted is None and row.ordered_at_utc >= since and (row.side, row.quantity) in lost
        else row
        for row in owners.outside
    ]
    ahead = False
    for order in owners.orders:
        number = without_zeros(order.broker_order_id) if order.broker_order_id is not None else ""
        row = ours.get(number)
        if row is None:
            row = ListedOrder(
                number, "", order.side, order.quantity, ZERO, order.avg_fill_price,
                order.created_at_utc, False, None, None,
            )  # fmt: skip
        if order.filled_qty > row.filled:
            ahead = True
            row = replace(row, filled=order.filled_qty, price=order.avg_fill_price)
        if row.counted is None and order.created_at_utc >= look.at_utc:
            row = replace(row, counted=ZERO, is_new=True)
        rows.append(row)
    return sorted(rows, key=lambda row: row.ordered_at_utc), ahead


def _list_is_behind(look: AccountLook, owners: _Owners) -> bool:
    """Whether the stored list lacks a fill of ours that came after the look."""
    listed = {row.number: row.filled for row in owners.listed}
    for order in owners.orders:
        number = without_zeros(order.broker_order_id) if order.broker_order_id is not None else ""
        # An order from before the look that is not listed can be older than the list goes back.
        if number not in listed and order.created_at_utc < look.at_utc:
            continue
        if order.filled_qty > listed.get(number, ZERO):
            return True
    return False


class RecordedPortfolio:
    """PortfolioView, ExitHistory, PeakHistory and StrategyHoldings for scheduled runs.

    The account holds one position per symbol whichever strategy or person opened it, so any
    recorded SELL counts as the exit. A SELL that is still unconfirmed counts too: the position
    can already be gone from the account. What others traded comes from the broker's order list.
    """

    def __init__(
        self,
        broker: BrokerAdapter,
        store: StateStore,
        history: BarHistoryService,
        *,
        sends_orders: bool = False,
        own_shares: bool = True,
    ) -> None:
        """`sends_orders`: this run places its orders itself, so a waiting sale holds nothing up.
        `own_shares`: the strategy sells only what it bought, so somebody has to prove what that is.
        """
        self._broker = broker
        self._store = store
        self._sends_orders = sends_orders
        self._own_shares = own_shares
        self._history = history
        self._bars: dict[Symbol, Mapping[date, OHLCVBar]] = {}
        self._records = ShareRecords(store, broker.mode)
        self._lists = OrderList(broker, self._records)
        # States of the account that this run already asked the list about.
        self._asked: set[tuple[Symbol, Decimal, Decimal]] = set()

    async def get_account_snapshot(self) -> AccountSnapshot:
        return await self._broker.get_account_snapshot()

    async def last_exit_bar_utc(self, symbol: Symbol) -> datetime | None:
        return self._exit_bar(await self._store.latest_exit_order(symbol, mode=self._broker.mode))

    async def last_protective_exit_bar_utc(
        self, symbol: Symbol, strategy_id: str
    ) -> datetime | None:
        return self._exit_bar(
            await self._store.latest_exit_order(
                symbol, mode=self._broker.mode, protective_of=strategy_id
            )
        )

    @staticmethod
    def _exit_bar(order: OrderRecord | None) -> datetime | None:
        if order is None:
            return None
        # KIS orders expire with their session, so the fill is on the day the order was created.
        return session_close_utc(
            order.symbol.exchange, order_day(order)
        )

    async def peak_since_entry(
        self,
        position: Position,
        *,
        as_of_utc: datetime,
        refresh: bool = False,
        strategy_id: str | None = None,
    ) -> Decimal | PeakUnknown:
        """The backtest's peak: the entry's fill and close, then the high of every later session.

        It is computed from stored orders and bars each time, so it survives a restart, ignores
        partial sales, starts over at a re-entry and follows a split. Prices that strategy runs
        read or paid after the last check of today's bar are added.
        """
        symbol = position.symbol
        today = exchange_trading_date(symbol.exchange, as_of_utc)
        orders = await self._store.list_position_orders(symbol, mode=self._broker.mode)
        held, avg_cost = position.quantity, position.avg_cost
        purchases: list[Purchase] | PeakUnknown
        if strategy_id is None:
            purchases = purchases_of_position(orders, held=held, avg_cost=avg_cost, today=today)
        else:
            book = (await self._load(symbol, today)).book
            purchases = book.part(strategy_id).purchases or PeakUnknown.NO_OPENING_ORDER
        if isinstance(purchases, PeakUnknown):
            return purchases
        entry = purchases[0]
        first_day = [p for p in purchases if p.trading_date == entry.trading_date]
        seen_at_entry = await self._store.highest_quote(
            symbol,
            since=entry.at_utc,
            until=min(as_of_utc, session_close_utc(symbol.exchange, entry.trading_date)),
        )
        prices = [p.paid_per_current_share for p in first_day]
        if seen_at_entry is not None:
            prices.append(seen_at_entry / entry.split)
        known = [price for price in prices if price is not None]
        if entry.trading_date == today:
            return max([position.last_price, *known])

        loaded = await self._history_since(symbol, first_day, as_of_utc, refresh=refresh)
        if loaded is None:
            return PeakUnknown.PRICE_HISTORY_UNAVAILABLE
        coverage, (entry_bar, *later) = loaded
        peaks = [_entry_day_peak(entry_bar, known), *(bar.high for bar in later)]
        peaks += [p.paid for p in purchases if p.trading_date == today and p.paid is not None]
        if session_started(symbol.exchange, as_of_utc):
            # A quote of an earlier day may be in the price basis from before a split. Today's bar
            # covers today's quotes up to the moment it was read.
            since = session_open_utc(symbol.exchange, today)
            if later and exchange_trading_date(symbol.exchange, later[-1].timestamp_utc) == today:
                since = max(since, coverage.checked_at_utc)
            seen_today = await self._store.highest_quote(
                symbol, since=since, until=min(as_of_utc, session_close_utc(symbol.exchange, today))
            )
            if seen_today is not None:
                peaks.append(seen_today)
        return max(peaks)

    async def _history_since(
        self, symbol: Symbol, first_day: Sequence[Purchase], as_of_utc: datetime, *, refresh: bool
    ) -> tuple[BarCoverage, tuple[OHLCVBar, ...]] | None:
        """Bars from the entry day to today in today's price basis, or None if that is unproven."""
        if not self._history.can_fetch():
            return None
        entry_day = first_day[0].trading_date
        today = exchange_trading_date(symbol.exchange, as_of_utc)
        needed = latest_session_event_utc(symbol.exchange, as_of_utc)
        # The broker can restate its history during the session, after it was read today.
        for again in (True,) if refresh else (False, True):
            loaded = await self._history.load_range(symbol, entry_day, today, refresh=again)
            if loaded is None:
                return None
            coverage, bars = loaded
            if (
                bars
                and coverage.checked_at_utc >= needed
                and exchange_trading_date(symbol.exchange, bars[0].timestamp_utc) == entry_day
                and all(_same_basis(bars[0], purchase) for purchase in first_day)
            ):
                return loaded
        return None

    async def _share_book(
        self, symbol: Symbol, orders: Sequence[OrderRecord], outside: Sequence[ListedOrder],
        slack: timedelta, today: date,
    ) -> ShareBook:  # fmt: skip
        events = await self._records.events(symbol)
        book = ShareBook(orders, today=today, outside=outside, slack=slack, events=events)
        bars = await self._bars_since(symbol, book.first_day, today)
        if not bars:
            return book
        # Runs of each trading date read these prices, in the basis of that day.
        quotes: dict[date, tuple[Decimal, Decimal]] = {}
        first = session_open_utc(symbol.exchange, min(bars))
        for at, low, high in await self._store.list_quotes(symbol, since=first):
            day = exchange_trading_date(symbol.exchange, at)
            lowest, highest = quotes.get(day, (low, high))
            quotes[day] = (min(lowest, low), max(highest, high))
        return ShareBook(
            orders, today=today, outside=outside, slack=slack, events=events, bars=bars, quotes=quotes
        )

    async def state_of(self, symbol: Symbol, outside: Sequence[ListedOrder], held: Decimal) -> str:
        """Another one after every outside sale and every change of the account."""
        return f"{await self._doubts(symbol, outside)}/{held.normalize():f}"

    async def _doubts(self, symbol: Symbol, outside: Sequence[ListedOrder]) -> str:
        sold = sum((row.filled for row in outside if row.side is OrderSide.SELL), ZERO)
        return f"{len(await self._records.events(symbol))}-{sold.normalize():f}"

    async def is_outdated(self, symbol: Symbol, state: str) -> bool:
        """Whether the list shows sales by others that a stored status does not know."""
        listed = await self._records.listed_orders(symbol=symbol)
        orders = await self._store.list_position_orders(symbol, mode=self._broker.mode)
        return state.split("/")[0] != await self._doubts(symbol, split_by_sender(orders, listed)[1])

    async def share_book(self, symbol: Symbol, now: datetime) -> ShareBook:
        return (await self._load(symbol, exchange_trading_date(symbol.exchange, now))).book

    async def _load(self, symbol: Symbol, today: date) -> _Owners:
        orders = await self._store.list_position_orders(symbol, mode=self._broker.mode)
        listed = await self._records.listed_orders(symbol=symbol)
        orders, outside, slack = split_by_sender(orders, listed)
        book = await self._share_book(symbol, orders, outside, slack, today)
        return _Owners(orders, listed, outside, book)

    async def _owners(
        self, symbol: Symbol, held: Decimal, avg_cost: Decimal, now: datetime, *, fresh: bool
    ) -> _Owners:
        """Who has the shares, after everything that changed the account since the last look."""
        for _ in range(_LOOKS_AT_ONCE):
            found = await self._look_again(symbol, held, avg_cost, now, fresh=fresh)
            if found is not None:
                return found
        return replace(await self._load(symbol, exchange_trading_date(symbol.exchange, now)), explained=False)

    async def _look_again(
        self, symbol: Symbol, held: Decimal, avg_cost: Decimal, now: datetime, *, fresh: bool
    ) -> _Owners | None:
        """None when somebody else stored a look at the same moment. The next try builds on it."""
        records, exchange = self._records, symbol.exchange
        today = exchange_trading_date(exchange, now)
        found = await self._load(symbol, today)
        stored = await records.look(symbol)
        seen = AccountLook(now, held, avg_cost, explained=False)
        if not found.book.total and not any(may_still_fill(order) for order in found.orders):
            # Nobody here has shares to lose. A look taken before the list has our last fills would
            # count them again at the next purchase, so the older look stays until then.
            if stored is None or (
                ((stored.held, stored.avg_cost) != (held, avg_cost) or stored.odd_since_utc)
                and not _list_is_behind(stored, found)
            ):
                await records.save_look(symbol, seen, listed=found.listed, instead_of=stored)
            return found

        market = market_of(exchange)
        away = stored is not None and (stored.held, stored.avg_cost) != (held, avg_cost)

        def compare(look: AccountLook | None, splits: Iterable[Decimal] | None = None) -> tuple[Change, bool]:
            if look is None:
                return Change(explained=self._lists.available), False
            rows, ahead = _since_look(look, found)
            look_day = exchange_trading_date(exchange, look.at_utc)
            rows = [
                row for row in rows
                # Orders end with their day, so the look had the older ones, also if they are new here.
                if row.counted is not None or exchange_trading_date(exchange, row.ordered_at_utc) >= look_day
            ]  # fmt: skip
            change = expected_change(
                look, rows, held=held, avg_cost=avg_cost,
                splits=found.book.splits_to_come() if splits is None else splits,
                unit=Decimal("1") if exchange.is_domestic_kr else Decimal("0.01"),
                today_since=datetime.combine(today, time(), market_timezone(market)),
                # On a stock that others trade, a hidden trade of theirs could look like a fee.
                fee=PURCHASE_FEE if found.alone else ZERO,
            )  # fmt: skip
            return change, ahead

        def returned(change: Change, patience: timedelta) -> bool:
            """The account was different, now it is as expected, and no order says why. Shares may
            have been sold and as many bought. Only a short delay of the account itself is harmless."""
            return (
                change.explained
                and stored is not None
                and stored.odd_since_utc is not None
                and stored.odd_listed == _progress(found)
                and (now - stored.odd_since_utc >= patience or (stored.odd_seen and not away))
            )

        patience = (await records.list_state(market, now=now)).patience
        look = stored or _look_before_first_order(found)
        change, ahead = compare(look)
        since = exchange_trading_date(exchange, stored.at_utc if stored is not None else found.book.held_since or now)
        reach = await self._lists.reach(market, symbol=symbol, since=since, now=now, max_age=_LIST_AGE)
        listed = reach is not Reach.NO_ANSWER
        # The account alone shows a sale by others, unless a purchase hides it exactly. So on a stock
        # that nobody else trades, nothing waits for the list. A sale asks for one that is old, and a
        # list that fails is asked for again only after a while.
        if self._lists.available and (
            look is None or not change.explained or returned(change, patience)
            or (fresh and not listed) or (not found.alone and (fresh or stored is None))
        ):  # fmt: skip
            asked = (symbol, held, avg_cost)
            reach = await self._lists.read(
                market,
                symbol=symbol,
                since=since,
                now=now,
                max_age=timedelta(0) if fresh or asked not in self._asked else _LIST_AGE,
                seconds=_LIST_SECONDS,
            )
            listed = listed or reach is not Reach.NO_ANSWER
            self._asked.add(asked)
            found = await self._load(symbol, today)
            change, ahead = compare(look)
            if stored is None and not (change.explained and (reach is Reach.COMPLETE or found.alone)):
                if reach is Reach.NO_ANSWER:
                    return replace(found, explained=False)
                look = _look_of_last_order(found.orders)
                if reach is Reach.TOO_SHORT:
                    # The list does not go back to the purchase, so nobody knows what was sold since.
                    await records.add_event(symbol, ShareEvent(now, ShareEventKind.UNKNOWN, ZERO))
                change, ahead = compare(look)
        if returned(change, patience) or (
            # An unread list explained nothing before. That it fits now can be two hidden trades.
            stored is not None and stored.odd_seen and stored.odd_listed == _progress(found) and not listed
        ):
            change = replace(change, explained=False)
        event: ShareEvent | None = None
        if change.explained:
            if change.split != 1:
                event = ShareEvent(now, ShareEventKind.SPLIT, change.split)
            elif look is not None and look.odd_since_utc is not None:
                await records.note_lag(market, now - look.odd_since_utc, now=now)
        elif self._lists.available:
            assert look is not None
            waited = look.odd_since_utc is not None and look.odd_listed == _progress(found)
            odd_since = look.odd_since_utc if waited and look.odd_since_utc is not None else now
            if reach is Reach.NO_ANSWER or now - odd_since < patience:
                odd = replace(
                    look, odd_since_utc=odd_since, odd_listed=_progress(found), odd_seen=away or look.odd_seen
                )
                if not await records.save_look(symbol, odd, instead_of=stored):
                    return None
                return replace(found, explained=False)
            # The list had long enough.
            if reach is Reach.COMPLETE and found.alone:
                # Nobody else trades this stock. New shares came without an order, for example as a
                # dividend, and belong to nobody. Missing ones are gone. Only a split adds to all.
                split = compare(look, SPLIT_RATIOS)[0].split
                for proven in found.book.splits_to_come() if split == 1 else ():
                    # The price history shows it, and the account got more shares than that besides.
                    split = proven if found.book.total * proven <= held else split
                event = ShareEvent(now, ShareEventKind.SPLIT, split) if split != 1 else None
            else:
                # Whatever it does not show may have been a sale of ours.
                kind = ShareEventKind.UNKNOWN if change.lost is None else ShareEventKind.LOST
                event = ShareEvent(now, kind, change.lost or ZERO)
        seen = replace(seen, explained=change.explained and look is not None and listed)
        unread = not listed and (stored is None or stored.odd_since_utc is None)
        if event is None and self._lists.available and (ahead or unread):
            # The next look counts this fill once the list has it, or it would count twice. And while
            # the list is not read, nobody knows which orders this account contains.
            return found
        changed = (
            stored is None
            or away
            or any(order.created_at_utc >= stored.at_utc and moves(order) for order in found.orders)
        )
        if (changed or event is not None or (stored is not None and stored.odd_since_utc)) and not (
            await records.save_look(symbol, seen, listed=found.listed, event=event, instead_of=stored)
        ):
            return None
        if event is not None or stored is None:
            found = await self._load(symbol, today)
        if found.book.settled and found.book.exceeds(held):
            # Shares that somebody sold elsewhere must not come back with the next outside purchase.
            await records.add_event(symbol, ShareEvent(now, ShareEventKind.LIMIT, held))
            found = await self._load(symbol, today)
        return found

    async def _bars_since(
        self, symbol: Symbol, first: date | None, today: date
    ) -> Mapping[date, OHLCVBar]:
        """The finished days since a purchase in today's price basis, or nothing if unproven."""
        if first is None or first >= today or not self._history.can_fetch():
            return {}
        if symbol not in self._bars:
            loaded = None
            try:
                async with asyncio.timeout(_SPLIT_CHECK_SECONDS):
                    loaded = await self._history.load_range(symbol, first, today)
            except Exception as exc:
                logger.warning("No price history to find a split of %s: %r", symbol.canonical, exc)
            current = loaded is not None and self._history.is_current(loaded[0])
            self._bars[symbol] = {
                exchange_trading_date(symbol.exchange, bar.timestamp_utc): bar
                for bar in (loaded[1] if loaded is not None and current else ())
            }
        return {day: bar for day, bar in self._bars[symbol].items() if day < today}

    async def strategy_holdings(
        self,
        strategy_id: str,
        symbols: Sequence[Symbol],
        account: AccountSnapshot,
        *,
        as_of_utc: datetime,
        fresh: bool = False,
    ) -> dict[Symbol, StrategyHolding]:
        """The shares this strategy's own orders bought, whatever else the account holds.

        `fresh` reads the broker's order list again, right before a sale.
        """
        waiting = [
            item.intent
            for item in await self._store.list_pending_approvals(
                status=ApprovalStatus.PENDING, limit=_ALL_APPROVALS
            )
            if item.intent.strategy_id == strategy_id and item.expires_at_utc > as_of_utc
        ]
        found: dict[Symbol, StrategyHolding] = {}
        for symbol in symbols:
            held, avg_cost = held_in(account, symbol)
            today = exchange_trading_date(symbol.exchange, as_of_utc)
            owners = (
                await self._owners(symbol, held, avg_cost, as_of_utc, fresh=fresh)
                if self._own_shares
                else await self._load(symbol, today)
            )
            holding = strategy_holding(
                owners.book, owners.orders, strategy_id=strategy_id, held=held, today=today,
                outside=owners.outside, explained=owners.explained,
            )  # fmt: skip
            reason = holding.unclear if holding.unclear is not HoldingUnclear.ORDER_OPEN else None
            if self._own_shares:
                await self._records.save_status(
                    ShareStatus(
                        strategy_id=strategy_id,
                        symbol=symbol.canonical,
                        bought=holding.quantity + holding.disputed,
                        guarded=holding.quantity,
                        avg_cost=holding.avg_cost,
                        reason=reason.value if reason is not None else "",
                        updated_at_utc=as_of_utc,
                        state=await self.state_of(symbol, owners.outside, held),
                    )
                )
            proposed = [intent for intent in waiting if intent.symbol == symbol]
            if proposed:
                buys = [intent for intent in proposed if intent.side is OrderSide.BUY]
                sells = [intent for intent in proposed if intent.side is OrderSide.SELL]
                holding = replace(
                    holding,
                    unclear=reason or HoldingUnclear.ORDER_OPEN,
                    reserved=holding.reserved + sum((i.estimated_notional for i in buys), ZERO),
                    buying=holding.buying + sum((i.quantity for i in buys), ZERO),
                    selling=(
                        holding.selling
                        if self._sends_orders
                        else holding.selling + sum((i.quantity for i in sells), ZERO)
                    ),
                )
            found[symbol] = holding
        return found
