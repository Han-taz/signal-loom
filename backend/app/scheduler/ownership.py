"""Tells the engine what a strategy may sell now, and the owner what no strategy can sell (B.1)."""

from __future__ import annotations

import asyncio
import contextlib
import time
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal

from app.brokers.base import BrokerAdapter
from app.db.rows import readable
from app.db.share_records import (
    AccountLook,
    ShareEvent,
    ShareEventKind,
    ShareRecords,
    ShareStatus,
)
from app.db.store import StateStore
from app.domain.errors import OrderResolutionError, RiskRejectedError
from app.domain.models import AccountSnapshot, OrderIntent, OrderRecord, OrderSide, Symbol
from app.engine.market_calendar import MARKETS, Market, market_of
from app.engine.market_hours import exchange_trading_date, is_regular_market_open
from app.market.bar_history import BarHistoryService
from app.notifications.base import AlertEvent, AlertSeverity, Notifier
from app.notifications.wording import (
    CHANGED_SINCE_SHOWN_KO,
    ORDER_OPEN_KO,
    SHARES_IN_USE_KO,
    account_changed_words,
    more_than_held_words,
    order_list_unreadable_words,
    outside_trading_words,
    shares_disputed_words,
)
from app.scheduler.order_list import OrderList, Reach
from app.scheduler.portfolio import RecordedPortfolio, held_in
from app.scheduler.strategy_shares import may_still_fill, split_by_sender
from app.workflow.models import WorkflowGraph
from app.workflow.registry import HoldingUnclear, StrategyHolding
from app.workflow.requirements import referenced_symbols, sells_only_own_shares

OUTSIDE_DAYS = timedelta(days=30)
_CHECK_AGAIN = timedelta(minutes=4)
# What a list of the last 30 days may lack: the newest orders, while a busy one is read again.
_OUTSIDE_AGE = timedelta(minutes=30)
# The owner waits this long for the list of the last 30 days before a strategy starts.
_START_SECONDS = 20.0
# One turn of reading the list starts no part after this long. The next turn goes on.
_TURN_SECONDS = 30.0
# So long without an answer is no short disturbance.
_LIST_DOWN = timedelta(minutes=10)
# The list normally explains a change in seconds. Later than this the owner hears about it.
_USUAL_DELAY = timedelta(minutes=2)


class SaleWaitsError(RiskRejectedError):
    """The account changed and the broker's list does not say why yet. The sale is tried again."""


@dataclass(frozen=True)
class OutsideStock:
    """Orders of the last 30 days that this app did not send."""

    symbol: Symbol
    orders: int
    last_order_at_utc: datetime


class OwnershipService:
    """`SaleGuard` of the execution engine, and the source of what the app shows about shares."""

    def __init__(
        self, store: StateStore, broker: BrokerAdapter, history: BarHistoryService, notifier: Notifier
    ) -> None:
        self._store, self._broker, self._history = store, broker, history
        self._notifier = notifier
        self.records = ShareRecords(store, broker.mode)
        self._lists = OrderList(broker, self.records)
        # The failures of the list that the owner was told about.
        self._told_down: set[tuple[Market, datetime]] = set()

    async def _holding(
        self, strategy_id: str, symbol: Symbol, account: AccountSnapshot, now: datetime, *, fresh: bool
    ) -> StrategyHolding:
        portfolio = RecordedPortfolio(self._broker, self._store, self._history, sends_orders=True)
        found = await portfolio.strategy_holdings(
            strategy_id, [symbol], account, as_of_utc=now, fresh=fresh
        )
        return found[symbol]

    async def _own_only(self, strategy_id: str) -> bool:
        raw = await self._store.get_workflow_json(strategy_id)
        graphs = readable([raw] if raw is not None else [], WorkflowGraph.model_validate_json, "workflow")
        # A strategy that nobody can read any more gets the safe answer.
        return not graphs or sells_only_own_shares(graphs[0])

    async def limit(self, intent: OrderIntent, account: AccountSnapshot, *, now: datetime) -> Decimal:
        held, _ = held_in(account, intent.symbol)
        if not await self._own_only(intent.strategy_id):
            return min(held, intent.quantity)
        holding = await self._holding(intent.strategy_id, intent.symbol, account, now, fresh=True)
        if holding.unclear is HoldingUnclear.ACCOUNT_CHANGED:
            raise SaleWaitsError(["account_not_explained"])
        if holding.selling and not holding.sellable(held):
            raise RiskRejectedError(["sale_already_open"])
        return min(intent.quantity, holding.sellable(held))

    async def covers(self, order: OrderRecord, *, now: datetime) -> bool:
        if not await self._own_only(order.strategy_id):
            return True
        account = await self._broker.get_account_snapshot()
        holding = await self._holding(order.strategy_id, order.symbol, account, now, fresh=True)
        # An unexplained change may be the fill of this very sale.
        return holding.unclear is HoldingUnclear.ACCOUNT_CHANGED or holding.quantity >= holding.selling

    # -- What the owner has to know

    async def report(
        self, strategy_id: str, name: str, now: datetime, *, waiting: Collection[str] = ()
    ) -> None:
        """Send an alert for each stock whose stop cannot sell every share, once for each reason."""
        for status in await self.records.statuses(strategy_id):
            if status.reason == status.told_reason:
                continue
            if status.reason == HoldingUnclear.OUTSIDE_SALE:
                severity = AlertSeverity.CRITICAL
                symbol = Symbol.parse(status.symbol)
                _, outside, _ = split_by_sender(
                    await self._orders(symbol), await self.records.listed_orders(symbol=symbol)
                )
                title, message = shares_disputed_words(
                    name, status.symbol, status.bought, status.guarded,
                    sold_outside=any(row.side is OrderSide.SELL and row.filled for row in outside),
                )  # fmt: skip
            elif status.reason == HoldingUnclear.ACCOUNT_CHANGED:
                look = await self.records.look(Symbol.parse(status.symbol))
                since = look.odd_since_utc if look is not None else None
                if status.symbol not in waiting and since is not None and now - since < _USUAL_DELAY:
                    continue
                severity = AlertSeverity.WARNING
                title, message = account_changed_words(name, status.symbol)
            else:
                await self.records.mark_told(status)
                continue
            await self._send("shares_not_protected", severity, title, message, status, now)
            await self.records.mark_told(status)

    async def _send(
        self, kind: str, severity: AlertSeverity, title: str, message: str, status: ShareStatus, now: datetime
    ) -> None:
        await self._notifier.send(
            AlertEvent(
                kind=kind,
                severity=severity,
                title=title,
                message=message,
                details={
                    "strategy_id": status.strategy_id, "symbol": status.symbol,
                    "bought": str(status.bought), "guarded": str(status.guarded),
                },
                occurred_at_utc=now,
            )
        )  # fmt: skip

    async def check(self, schedule_id: str, name: str, graph: WorkflowGraph, now: datetime) -> None:
        """Between two runs of a strategy: are its shares still its own, and who else trades them?"""
        if not sells_only_own_shares(graph):
            return
        symbols = [s for s in referenced_symbols(graph) if is_regular_market_open(s.exchange, now)]
        if not symbols:
            return
        portfolio = RecordedPortfolio(self._broker, self._store, self._history, sends_orders=True)
        seen = {status.symbol: status for status in await self.records.statuses(graph.id)}
        due = [
            symbol
            for symbol in symbols
            if (
                now - seen[symbol.canonical].updated_at_utc >= _CHECK_AGAIN
                or await portfolio.is_outdated(symbol, seen[symbol.canonical].state)
                if symbol.canonical in seen
                else any(o.strategy_id == graph.id and o.filled_qty for o in await self._orders(symbol))
            )
        ]
        if due:
            account = await self._broker.get_account_snapshot()
            await portfolio.strategy_holdings(graph.id, due, account, as_of_utc=now)
            await self.report(graph.id, name, now)
        day = exchange_trading_date(symbols[0].exchange, now).isoformat()
        if not await self._store.outside_notice_due(schedule_id, day):
            return
        # `read_lists` reads it. Until it is complete the notice waits.
        outside = await self.outside_trading(graph, now, stored_only=True)
        if any([
            await self._lists.reach(
                market_of(s.exchange), symbol=s, since=(now - OUTSIDE_DAYS).date(), now=now, max_age=_OUTSIDE_AGE
            ) is Reach.NO_ANSWER
            for s in referenced_symbols(graph)
        ]) or outside is None or not await self._store.claim_outside_notice(schedule_id, day) or not outside:
            return
        title, message = outside_trading_words(
            name, ((item.symbol.canonical, item.orders) for item in outside)
        )
        await self._notifier.send(
            AlertEvent(
                kind="outside_trading",
                severity=AlertSeverity.WARNING,
                title=title,
                message=message,
                details={"schedule_id": schedule_id, "strategy_id": graph.id},
                occurred_at_utc=now,
            )
        )

    async def _orders(self, symbol: Symbol) -> list[OrderRecord]:
        return await self._store.list_position_orders(symbol, mode=self._broker.mode)

    async def outside_trading(
        self, graph: WorkflowGraph, now: datetime, *, stored_only: bool = False
    ) -> list[OutsideStock] | None:
        """Stocks of a strategy that somebody else ordered in the last 30 days, as far as known.

        None when no such order is known and the broker's list could not be read to the end in time.
        `stored_only` asks the broker nothing.
        """
        symbols = referenced_symbols(graph)
        since = now - OUTSIDE_DAYS
        unread = False
        if self._lists.available and not stored_only:
            with contextlib.suppress(TimeoutError):
                async with asyncio.timeout(_START_SECONDS):
                    unread = True
                    unread = not await self.read_lists(symbols, now)
        found: list[OutsideStock] = []
        for symbol in symbols:
            listed = await self.records.listed_orders(symbol=symbol, since=since)
            _, outside, _ = split_by_sender(await self._orders(symbol), listed)
            if outside:
                found.append(OutsideStock(symbol, len(outside), outside[-1].ordered_at_utc))
        return None if unread and not found else found

    async def read_lists(self, symbols: Collection[Symbol], now: datetime) -> bool:
        """Read what is missing of the last 30 days of these stocks. False when a part is still missing.

        Everything read is stored, so the next call goes on from there. A quiet market takes one or two
        requests for all its stocks. In a busy one each stock is asked for alone.
        """
        complete, since = True, (now - OUTSIDE_DAYS).date()
        started = time.monotonic()
        for market in sorted({market_of(symbol.exchange) for symbol in symbols}):
            stocks = sorted({s for s in symbols if market_of(s.exchange) == market}, key=str)
            alone = self._lists.one_stock(market)
            if not alone or (len(stocks) > 1 and not self._lists.is_busy(market)):
                reach = await self._lists.read(
                    market, since=since, now=now, max_age=_CHECK_AGAIN, pause_after=0 if alone else _TURN_SECONDS
                )
                if reach is not Reach.NO_ANSWER:
                    continue
                if not (alone and self._lists.is_busy(market)):
                    complete = False
                    continue
            # The new orders of all stocks, unless each stock takes no more requests.
            today = exchange_trading_date(stocks[0].exchange, now)
            if len(stocks) > 1:
                await self._lists.read(market, since=today, now=now, max_age=_CHECK_AGAIN, pause_after=_TURN_SECONDS)
            for symbol in stocks:
                if time.monotonic() - started >= _TURN_SECONDS:
                    return False
                complete = Reach.NO_ANSWER is not await self._lists.read(
                    market, symbol=symbol, since=since, now=now, max_age=_CHECK_AGAIN, pause_after=_TURN_SECONDS
                ) and complete
        return complete

    async def report_lists(self, now: datetime) -> None:
        """Tell the owner once that the broker's order list cannot be read, and what that means."""
        for market, failed in (await self.lists_down(now)).items():
            if (market, failed) in self._told_down:
                continue
            self._told_down.add((market, failed))
            title, message = order_list_unreadable_words(market, failed)
            await self._notifier.send(
                AlertEvent(
                    kind="order_list_unreadable",
                    severity=AlertSeverity.WARNING,
                    title=title,
                    message=message,
                    details={"market": market, "since": failed.isoformat()},
                    occurred_at_utc=now,
                )
            )

    async def lists_down(self, now: datetime) -> dict[Market, datetime]:
        """The markets whose order list has not been readable for a while, and since when."""
        states = {market: await self.records.list_state(market, now=now) for market in MARKETS}
        return {
            market: state.failed_since_utc
            for market, state in states.items()
            if state.failed_since_utc is not None and now - state.failed_since_utc >= _LIST_DOWN
        }

    async def state_shares(
        self, strategy_id: str, symbol: Symbol, shares: Decimal, now: datetime, *, seen: str
    ) -> Sequence[ShareStatus]:
        """The owner says how many shares of a stock this strategy has. That ends every doubt about
        the state with the key `seen`, which was on the screen, and about no later sale."""
        orders = await self._orders(symbol)
        if any(may_still_fill(order) for order in orders):
            raise OrderResolutionError("order_open", ORDER_OPEN_KO)
        invalidate = getattr(self._broker, "invalidate_account_cache", None)
        if callable(invalidate):
            invalidate()
        account = await self._broker.get_account_snapshot()
        held, avg_cost = held_in(account, symbol)
        portfolio = RecordedPortfolio(self._broker, self._store, self._history)
        others = (await portfolio.share_book(symbol, now)).others_sure(strategy_id)
        if shares > held - others:
            raise OrderResolutionError("more_than_held", more_than_held_words(held, others))
        await self._lists.read(
            market_of(symbol.exchange), symbol=symbol, since=exchange_trading_date(symbol.exchange, now),
            now=now, seconds=_START_SECONDS,
        )  # fmt: skip
        look = await self.records.look(symbol)
        _, outside, _ = split_by_sender(orders, await self.records.listed_orders(symbol=symbol))
        if seen != await portfolio.state_of(symbol, outside, held):
            await self._holding(strategy_id, symbol, account, now, fresh=False)
            raise OrderResolutionError(
                "changed_since_shown", CHANGED_SINCE_SHOWN_KO
            )
        saved = await self.records.save_look(
            symbol,
            AccountLook(now, held, avg_cost, explained=False),
            listed=await self.records.listed_orders(symbol=symbol),
            event=ShareEvent(now, ShareEventKind.STATED, shares, strategy_id),
            instead_of=look,
        )
        if not saved:
            raise OrderResolutionError("try_again", SHARES_IN_USE_KO)
        await self._holding(strategy_id, symbol, account, now, fresh=False)
        return await self.records.statuses(strategy_id)
