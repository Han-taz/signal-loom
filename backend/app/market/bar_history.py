"""BarHistoryService: the one path from broker daily bars to the stored history (B.2)."""

from __future__ import annotations

import asyncio
import logging
from collections import Counter
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime, timedelta
from enum import StrEnum

from app.brokers.base import (
    BrokerAdapter,
    HistoricalBarProvider,
    is_yielding_to_foreground,
    yield_to_foreground,
)
from app.db.bar_history import BarCoverage, BarHistoryStore, MergeOutcome
from app.db.store import StateStore
from app.domain.errors import BrokerError, BrokerUnavailableError, HistoryNotLoadedError
from app.domain.models import Symbol
from app.engine.market_hours import (
    exchange_trading_date,
    latest_session_event_utc,
    session_close_utc,
)
from app.workflow.models import OHLCVBar

MAX_HISTORY_YEARS = 10
# Ten years of US sessions (about 252 a year) with room for the current one.
MAX_DAILY_BARS = 2600
DEFAULT_CACHE_TTL = timedelta(hours=6)

# KIS returns at most 100 bars, and a KR page covers 150 calendar days, which hold 96 to 103
# sessions. Asking for 95 keeps every page to one request.
PAGE_BARS = 95
# Each older page repeats this many stored days, which proves that both share a price basis.
_OVERLAP_BARS = 3
_MAX_BASIS_RESTARTS = 2
_CALENDAR_DAYS_PER_PAGE = (PAGE_BARS - _OVERLAP_BARS) * 365 // 252

# A page read since the open is still good, so nobody waits long for its replacement.
_OPTIONAL_REFRESH_SECONDS = 5.0

logger = logging.getLogger(__name__)

Enough = Callable[[BarCoverage], Awaitable[bool]]
BeforeRequest = Callable[[], Awaitable[None]]


async def _no_gate() -> None:
    return None


def pages_between(start: date, end: date) -> int:
    """Estimated broker requests to load start..end."""
    return max(0, -(-(end - start).days // _CALENDAR_DAYS_PER_PAGE))


class _Step(StrEnum):
    DONE = "done"
    LATEST = "latest"
    OLDER = "older"


class BarHistoryService:
    """Extends one gap-free, single-basis series per symbol, one broker page at a time.

    Every page is merged on its own, so an interrupted load resumes where it stopped and a repeated
    one makes no requests. The per-symbol lock covers a single page: callers of one symbol do not
    fetch the same page twice, and a scheduled strategy never waits for a whole backfill.
    """

    def __init__(
        self,
        broker: BrokerAdapter,
        store: StateStore,
        *,
        cache_ttl: timedelta = DEFAULT_CACHE_TTL,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.bars = BarHistoryStore(store)
        self._broker = broker
        self._cache_ttl = max(timedelta(0), cache_ttl)
        self._clock = clock
        self._locks: dict[Symbol, asyncio.Lock] = {}
        self._foreground_waiting: Counter[Symbol] = Counter()

    def now(self) -> datetime:
        return self._clock()

    def can_fetch(self) -> bool:
        return isinstance(self._broker, HistoricalBarProvider)

    async def ensure_count(
        self,
        symbol: Symbol,
        *,
        as_of_utc: datetime,
        limit: int,
        refresh: bool = False,
        max_requests: int | None = None,
    ) -> bool:
        """Store the newest `limit` bars up to as_of_utc. Returns whether the broker was called."""
        end = exchange_trading_date(symbol.exchange, as_of_utc)

        async def enough(_coverage: BarCoverage) -> bool:
            return await self.bars.count_until(symbol, as_of_utc) >= limit

        if max_requests is not None:
            estimated_start = end - timedelta(days=limit * 365 // 252)
            needed = await self.requests_needed(symbol, estimated_start, end)
            self._check_budget([symbol], needed, max_requests)
        now = self.now()
        return await self._load(
            symbol,
            enough,
            checked_after=self._checked_after(symbol),
            force_latest=refresh,
            # An unfinished session's bar is stamped with the request time, which must not be later
            # than the caller's as_of_utc or the caller would not see today's bar.
            latest_as_of=as_of_utc if end == exchange_trading_date(symbol.exchange, now) else None,
        )

    async def ensure(
        self,
        symbol: Symbol,
        start: date,
        end: date,
        *,
        refresh: bool = False,
        before_request: BeforeRequest = _no_gate,
    ) -> BarCoverage | None:
        """Store every session from start to end. Returns None when the broker has no bars at all."""

        async def enough(coverage: BarCoverage) -> bool:
            return coverage.first_date <= start

        needs_latest = self._needs_latest(await self.bars.coverage(symbol), end)
        await self._load(
            symbol,
            enough,
            checked_after=self._checked_after(symbol) if needs_latest else None,
            force_latest=refresh,
            before_request=before_request,
        )
        return await self.bars.coverage(symbol)

    async def load_range(
        self, symbol: Symbol, start: date, end: date, *, refresh: bool = False
    ) -> tuple[BarCoverage, tuple[OHLCVBar, ...]] | None:
        """Every bar from start to end with the coverage they were read under.

        None when the broker has no bars, or while another task keeps replacing the series.
        """
        for _ in range(_MAX_BASIS_RESTARTS + 1):
            coverage = await self.ensure(symbol, start, end, refresh=refresh)
            if coverage is None:
                return None
            bars = await self.bars.range(symbol, start=start, end=end)
            if coverage == await self.bars.coverage(symbol):
                return coverage, bars
        return None

    async def ensure_inline(
        self, symbols: Iterable[Symbol], start: date, end: date, *, max_requests: int
    ) -> None:
        """ensure() for an HTTP request: refuses up front when the load would take too long."""
        needed = {symbol: await self.requests_needed(symbol, start, end) for symbol in symbols}
        missing = [symbol for symbol, count in needed.items() if count]
        self._check_budget(missing, sum(needed.values()), max_requests)
        with yield_to_foreground():
            for symbol in missing:
                await self.ensure(symbol, start, end)

    async def requests_needed(self, symbol: Symbol, start: date, end: date) -> int:
        """Estimated broker requests until ensure(symbol, start, end) is satisfied."""
        coverage = await self.bars.coverage(symbol)
        if coverage is None:
            return max(1, pages_between(start, self.now().date()))
        older = 0
        if not coverage.reaches(start) and await self.bars.has_finished_day(coverage):
            older = max(1, pages_between(start, coverage.first_date))
        return older + int(self._needs_latest(coverage, end))

    def _needs_latest(self, coverage: BarCoverage | None, end: date) -> bool:
        # Finished days inside the stored range change only with the basis, which would replace all.
        return coverage is None or (
            end >= coverage.last_date
            and (
                self.now() - coverage.checked_at_utc >= self._cache_ttl
                or coverage.checked_at_utc < self._checked_after(coverage.symbol)
            )
        )

    def is_current(self, coverage: BarCoverage) -> bool:
        """Whether the bars were read since the last open (or close, before the next open).

        Older ones may be in the price basis from before a split.
        """
        return coverage.checked_at_utc >= latest_session_event_utc(
            coverage.symbol.exchange, self.now()
        )

    def _checked_after(self, symbol: Symbol) -> datetime:
        """The newest page is fetched again when its last check is older than this."""
        now = self.now()
        return max(now - self._cache_ttl, latest_session_event_utc(symbol.exchange, now))

    @staticmethod
    def _check_budget(symbols: list[Symbol], needed: int, max_requests: int) -> None:
        if needed > max_requests:
            raise HistoryNotLoadedError([s.canonical for s in symbols], requests_needed=needed)

    async def _load(
        self,
        symbol: Symbol,
        enough: Enough,
        *,
        checked_after: datetime | None,
        force_latest: bool = False,
        latest_as_of: datetime | None = None,
        before_request: BeforeRequest = _no_gate,
    ) -> bool:
        """Fetch pages until `enough`, starting with the newest page if it is older than checked_after."""

        async def next_step() -> tuple[_Step, BarCoverage | None]:
            coverage = await self.bars.coverage(symbol)
            if (
                force_latest
                or coverage is None
                or (checked_after is not None and coverage.checked_at_utc < checked_after)
            ):
                return _Step.LATEST, coverage
            if coverage.listed_since is not None or await enough(coverage):
                return _Step.DONE, coverage
            if not await self.bars.has_finished_day(coverage):
                # The newest page held today's bar alone, so today is the listing day. An older
                # page could not be matched with a bar that still moves.
                return _Step.DONE, coverage
            return _Step.OLDER, coverage

        requested = False
        restarts = 0
        while (await next_step())[0] is not _Step.DONE:
            await before_request()
            async with self._page_turn(symbol):
                step, coverage = await next_step()
                if step is _Step.DONE:
                    break
                requested = True
                if step is _Step.LATEST or coverage is None:
                    optional = (
                        not force_latest and coverage is not None and self.is_current(coverage)
                    )
                    force_latest = False
                    try:
                        async with asyncio.timeout(
                            _OPTIONAL_REFRESH_SECONDS if optional else None
                        ):
                            if not await self._fetch_latest(symbol, latest_as_of):
                                break
                    except (BrokerError, TimeoutError) as exc:
                        if not optional:
                            raise
                        logger.warning("Keeping today's bars of %s: %r", symbol.canonical, exc)
                        checked_after = None
                elif await self._fetch_older(symbol, coverage) is MergeOutcome.CONFLICT:
                    restarts += 1
                    if restarts > _MAX_BASIS_RESTARTS:
                        raise BrokerUnavailableError(
                            f"{symbol.canonical}: older price pages do not match the newest ones."
                        )
                    force_latest = True
        return requested

    @asynccontextmanager
    async def _page_turn(self, symbol: Symbol) -> AsyncIterator[None]:
        """Hold the symbol's lock. A backfill page stops yielding once a foreground caller waits."""
        lock = self._locks.setdefault(symbol, asyncio.Lock())
        if is_yielding_to_foreground():
            async with lock:
                with yield_to_foreground(lambda: not self._foreground_waiting[symbol]):
                    yield
            return
        self._foreground_waiting[symbol] += 1
        try:
            await lock.acquire()
        finally:
            self._foreground_waiting[symbol] -= 1
        try:
            yield
        finally:
            lock.release()

    async def _fetch_latest(self, symbol: Symbol, as_of: datetime | None) -> bool:
        fetched_at = self.now()
        page = await self._request_page(symbol, min(fetched_at, as_of or fetched_at))
        if page:
            await self.bars.merge_latest(symbol, page, fetched_at_utc=fetched_at)
        return bool(page)

    async def _fetch_older(self, symbol: Symbol, coverage: BarCoverage) -> MergeOutcome:
        fetched_at = self.now()
        overlap = await self.bars.oldest_dates(coverage, _OVERLAP_BARS)
        page_end = session_close_utc(symbol.exchange, max(overlap, default=coverage.first_date))
        page = await self._request_page(symbol, min(fetched_at, page_end))
        return await self.bars.merge_older(symbol, page, fetched_at_utc=fetched_at)

    async def _request_page(self, symbol: Symbol, end_utc: datetime) -> tuple[OHLCVBar, ...]:
        if not isinstance(self._broker, HistoricalBarProvider):
            raise BrokerUnavailableError(
                f"Broker {self._broker.name!r} does not support historical daily OHLCV bars."
            )
        return await self._broker.get_daily_bars(symbol, limit=PAGE_BARS, end_date_utc=end_utc)
