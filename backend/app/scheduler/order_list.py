"""Keeps the stored copy of the broker's order list complete (B.2).

KIS gives the last three months, 15 rows a page on paper accounts. The stored part grows in both
directions from the first day read, and each part is saved as soon as it is complete. So a read that
was cut off continues where it stopped, and a day that has ended is never read again.
"""

from __future__ import annotations

import asyncio
import logging
import time as clock
from datetime import date, datetime, time, timedelta
from enum import Enum, auto

from app.brokers.base import (
    BrokerAdapter,
    OrderFillProvider,
    StockOrderProvider,
    yield_to_foreground,
)
from app.db.share_records import ListState, ShareRecords
from app.domain.errors import OrderListTooLongError
from app.domain.models import BrokerOrderFill, Symbol
from app.engine.market_calendar import Market, market_timezone

logger = logging.getLogger(__name__)

_LOOK_BACK = timedelta(days=89)
_ONE_DAY = timedelta(days=1)
# One call reads the pages of a busy day at most. A broker that never answers must not hold the reader.
_CALL_SECONDS = 300.0
_ANSWERED_LATELY = timedelta(minutes=10)


class Reach(Enum):
    """What the stored list can prove."""

    NO_ANSWER = auto()
    TOO_SHORT = auto()  # KIS no longer lists the first of the days
    COMPLETE = auto()


class OrderList:
    def __init__(self, broker: BrokerAdapter, records: ShareRecords) -> None:
        self._broker = broker
        self._records = records
        # How many days one call may ask for, once a call was too long.
        self._days_at_once: dict[tuple[Market, Symbol | None], int] = {}
        # Lists of which one day alone is longer than a call may read.
        self._too_long: set[tuple[Market, Symbol | None]] = set()

    @property
    def available(self) -> bool:
        return isinstance(self._broker, OrderFillProvider)

    def one_stock(self, market: Market) -> bool:
        """Whether the broker lists one stock alone, which takes a page where the market takes ten."""
        return isinstance(self._broker, StockOrderProvider) and self._broker.lists_one_stock(
            overseas=market != "kr"
        )

    def is_busy(self, market: Market) -> bool:
        """Whether a part of the market's list was too long for one call."""
        return (market, None) in self._days_at_once

    async def reach(
        self, market: Market, *, since: date, now: datetime, max_age: timedelta,
        symbol: Symbol | None = None,
    ) -> Reach:  # fmt: skip
        """What the stored list proves, without asking the broker."""
        state = await self._records.list_state(market, now=now, symbol=symbol)
        return self._reach(market, state, since, now, max_age)

    def _reach(self, market: Market, state: ListState, since: date, now: datetime, max_age: timedelta) -> Reach:
        first = max(since, _today(market, now) - _LOOK_BACK)
        if (
            state.covered_from is None
            or state.read_at_utc is None
            or state.covered_from > first
            or now - state.read_at_utc > max_age
        ):
            return Reach.NO_ANSWER
        return Reach.COMPLETE if first <= since else Reach.TOO_SHORT

    async def read(
        self, market: Market, *, since: date, now: datetime, max_age: timedelta = timedelta(0),
        symbol: Symbol | None = None, seconds: float | None = None, pause_after: float | None = None,
    ) -> Reach:  # fmt: skip
        """Make the stored list complete from `since` to now, of one stock alone where that is possible.

        A stored list younger than `max_age` is good enough. After `seconds` the read is cut off, and
        after `pause_after` it starts no further part. Every order, quote and reading of the account
        goes first. After a failure the broker is left alone for a while.
        """
        if not self.available:
            return Reach.NO_ANSWER
        only = symbol if self.one_stock(market) else None
        state = await self._records.list_state(market, now=now, symbol=symbol)
        found = self._reach(market, state, since, now, max_age)
        if max_age and found is not Reach.NO_ANSWER:
            return found
        if (state.retry_at_utc is not None and now < state.retry_at_utc) or (market, only) in self._too_long:
            return Reach.NO_ANSWER
        progress = [False]
        try:
            async with asyncio.timeout(seconds):
                with yield_to_foreground():
                    done = await self._extend(market, only, state, since, now, pause_after, progress)
        except OrderListTooLongError:
            if only is not None or not self.one_stock(market):
                await self._records.note_failure(market, now=now)
            else:
                # Each stock alone is still readable.
                self._too_long.add((market, None))
            logger.warning("One day of the %s order list has too many orders", market)
            return Reach.NO_ANSWER
        except Exception as exc:
            logger.warning("The %s order list could not be read: %r", market, exc)
            # A long list needs more than `seconds`, and that is no failure of the broker. Its reader
            # beside the loop must not have to wait then.
            answers = progress[0] or (
                state.failed_since_utc is None
                and state.read_at_utc is not None
                and now - state.read_at_utc <= _ANSWERED_LATELY
            )
            if not (isinstance(exc, TimeoutError) and answers):
                await self._records.note_failure(market, now=now)
            return Reach.NO_ANSWER
        if not done:
            return Reach.NO_ANSWER
        state = await self._records.list_state(market, now=now, symbol=symbol)
        return self._reach(market, state, since, now, max_age)

    async def _extend(
        self, market: Market, symbol: Symbol | None, state: ListState, since: date, now: datetime,
        pause_after: float | None, progress: list[bool],
    ) -> bool:  # fmt: skip
        """Read what is missing: first up to now, then back to `since`. False when it paused."""
        zone, today = market_timezone(market), _today(market, now)
        oldest = today - _LOOK_BACK
        started = clock.monotonic()
        # Complete from `covered` up to the start of `next_day`.
        nothing_yet = True
        if state.read_at_utc is not None and state.covered_from is not None and (
            state.read_at_utc.astimezone(zone).date() > oldest
        ):
            covered, next_day = state.covered_from, state.read_at_utc.astimezone(zone).date()
            nothing_yet = False
        elif (market, symbol) in self._days_at_once:
            covered = next_day = today
        else:
            covered = next_day = max(since, oldest)
        until_now = False
        while not until_now or covered > max(since, oldest):
            if pause_after is not None and progress[0] and clock.monotonic() - started >= pause_after:
                return False
            most = self._days_at_once.get((market, symbol))
            if not until_now:
                first = next_day
                last = today if most is None else min(today, first + timedelta(days=most - 1))
            else:
                last = covered - _ONE_DAY
                first = max(since, oldest)
                if most is not None:
                    first = max(first, last - timedelta(days=most - 1))
            rows, complete = await self._call(market, symbol, first, last)
            if complete is None or (nothing_yet and complete[1] != today):
                # Too long, and nothing to build on. Start over with today, and go back from there.
                if nothing_yet:
                    covered = next_day = today
                continue
            if nothing_yet:
                covered, next_day, until_now, nothing_yet = complete[0], today + _ONE_DAY, True, False
            elif not until_now:
                if complete[0] != first:
                    continue
                next_day = complete[1] + _ONE_DAY
                until_now = next_day > today
            else:
                if complete[1] != last:
                    continue
                covered = complete[0]
            read_at = now if until_now else datetime.combine(next_day, time(), zone)
            await self._records.save_list(market, rows, covered_from=covered, read_at=read_at, symbol=symbol)
            progress[0] = True
        return True

    async def _call(
        self, market: Market, symbol: Symbol | None, first: date, last: date
    ) -> tuple[tuple[BrokerOrderFill, ...], tuple[date, date] | None]:
        """The orders of some days, and which of these days are complete."""
        assert isinstance(self._broker, OrderFillProvider)
        zone = market_timezone(market)
        # Older adapters do not know the parameter.
        only = {"symbol": symbol} if symbol is not None else {}
        try:
            async with asyncio.timeout(_CALL_SECONDS):
                rows = await self._broker.list_order_fills(
                    start_date_utc=datetime.combine(first, time(12), zone),
                    end_date_utc=datetime.combine(last, time(12), zone),
                    overseas=market != "kr",
                    require_complete=True,
                    **only,
                )
            return rows, (first, last)
        except OrderListTooLongError as exc:
            asked = (last - first).days + 1
            if asked == 1:
                raise
            days = [row.ordered_at_utc.astimezone(zone).date() for row in exc.fills if row.ordered_at_utc]
            if not days or days[0] == days[-1]:
                self._days_at_once[market, symbol] = max(1, asked // 2 if not days else 1)
                return (), None
            seen = abs((days[0] - days[-1]).days) + 1
            self._days_at_once[market, symbol] = min(max(1, seen - 1), asked - 1)
            # KIS lists the newest first, but US orders of paper accounts the oldest first.
            complete = (days[-1] + _ONE_DAY, last) if days[0] > days[-1] else (first, days[-1] - _ONE_DAY)
            return exc.fills, complete


def _today(market: Market, now: datetime) -> date:
    return now.astimezone(market_timezone(market)).date()
