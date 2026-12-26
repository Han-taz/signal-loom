"""Versioned daily-bar history: one price basis per symbol, replaced atomically (B.2, G.6).

A symbol's rows are visible only through its `daily_bar_coverage` row. Every write inserts rows
first and then moves that one row, so a reader sees the old series or the new one, never a mix,
and a crash between the two statements leaves the old series in place.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from enum import StrEnum

from app.db.store import StateStore
from app.domain.models import Exchange, Symbol
from app.engine.market_calendar import market_of, session_end
from app.engine.market_hours import exchange_trading_date, session_close_utc
from app.workflow.models import OHLCVBar

# A close printed right at the bell can still move while the closing auction is reported.
_SETTLE_DELAY = timedelta(minutes=30)


# Parameters: canonical symbol, first date, last date.
_VISIBLE_RANGE = """
    FROM daily_bar_history h
    JOIN daily_bar_coverage c ON c.symbol = h.symbol AND c.revision = h.revision
    WHERE h.symbol = ? AND h.trading_date BETWEEN MAX(c.first_date, ?) AND MIN(c.last_date, ?)
"""


class PriceBasis(StrEnum):
    """What KIS adjusts for. Returns on the two bases are not comparable."""

    SPLIT_ADJUSTED = "split_adjusted"
    SPLIT_AND_DIVIDEND_ADJUSTED = "split_and_dividend_adjusted"


def price_basis_for(exchange: Exchange) -> PriceBasis:
    if exchange.is_domestic_kr:
        return PriceBasis.SPLIT_ADJUSTED
    return PriceBasis.SPLIT_AND_DIVIDEND_ADJUSTED


@dataclass(frozen=True)
class BarCoverage:
    """The stored range of one symbol. Every session inside it that has a bar is stored."""

    symbol: Symbol
    revision: int
    first_date: date
    last_date: date
    # The earliest date ever stored. Earlier than first_date only while a replaced history refills.
    wanted_from: date
    # The first trading day, once the broker has shown that nothing older exists.
    listed_since: date | None
    checked_at_utc: datetime

    def reaches(self, start: date) -> bool:
        return self.listed_since is not None or self.first_date <= start


# timestamp_utc, open, high, low, close, volume, as stored.
RawBar = tuple[str, str, str, str, str, int]


@dataclass(frozen=True)
class StoredExtent:
    """The finished sessions stored for one symbol inside a date range."""

    first_date: date
    last_date: date
    count: int
    fetched_at_utc: datetime


class MergeOutcome(StrEnum):
    EXTENDED = "extended"
    REPLACED = "replaced"
    CONFLICT = "conflict"
    SUPERSEDED = "superseded"


def _is_settled(symbol: Symbol, trading_date: date, fetched_at_utc: datetime) -> bool:
    close = session_close_utc(symbol.exchange, trading_date)
    # An exam day closes later than usual, so its bar is still moving at the normal close.
    actual_close = session_end(market_of(symbol.exchange), trading_date)
    close = max(close, actual_close) if actual_close is not None else close
    return fetched_at_utc >= close + _SETTLE_DELAY


class BarHistoryStore:
    """Reads and writes `daily_bar_history` and `daily_bar_coverage`."""

    def __init__(self, store: StateStore) -> None:
        self._store = store

    async def coverage(self, symbol: Symbol) -> BarCoverage | None:
        rows = await self._store.fetch_all(
            "SELECT * FROM daily_bar_coverage WHERE symbol = ?", (symbol.canonical,)
        )
        if not rows:
            return None
        row = rows[0]
        listed = row["listed_since"]
        return BarCoverage(
            symbol=symbol,
            revision=int(row["revision"]),
            first_date=date.fromisoformat(row["first_date"]),
            last_date=date.fromisoformat(row["last_date"]),
            wanted_from=date.fromisoformat(row["wanted_from"]),
            listed_since=date.fromisoformat(listed) if listed is not None else None,
            checked_at_utc=datetime.fromisoformat(row["checked_at_utc"]),
        )

    async def truncated_symbols(self) -> list[Symbol]:
        """Symbols whose older history was dropped with an outdated price basis."""
        rows = await self._store.fetch_all(
            """
            SELECT symbol FROM daily_bar_coverage
            WHERE first_date > wanted_from AND listed_since IS NULL ORDER BY symbol
            """
        )
        return [Symbol.parse(row["symbol"]) for row in rows]

    async def oldest_dates(self, coverage: BarCoverage, count: int) -> list[date]:
        rows = await self._store.fetch_all(
            """
            SELECT trading_date FROM daily_bar_history
            WHERE symbol = ? AND revision = ? AND trading_date BETWEEN ? AND ?
            ORDER BY trading_date LIMIT ?
            """,
            (
                coverage.symbol.canonical,
                coverage.revision,
                coverage.first_date.isoformat(),
                coverage.last_date.isoformat(),
                count,
            ),
        )
        return [date.fromisoformat(row["trading_date"]) for row in rows]

    async def has_finished_day(self, coverage: BarCoverage) -> bool:
        """False while only today's unfinished bar is stored, as on a listing day."""
        first = coverage.first_date
        return first < coverage.last_date or bool(
            await self.range(coverage.symbol, start=first, end=first, settled_only=True)
        )

    async def count_until(self, symbol: Symbol, as_of_utc: datetime) -> int:
        rows = await self._store.fetch_all(
            """
            SELECT COUNT(*) AS n FROM daily_bar_history h
            JOIN daily_bar_coverage c ON c.symbol = h.symbol AND c.revision = h.revision
            WHERE h.symbol = ? AND h.trading_date BETWEEN c.first_date AND c.last_date
              AND h.timestamp_utc <= ?
            """,
            (symbol.canonical, as_of_utc.astimezone(UTC).isoformat()),
        )
        return int(rows[0]["n"])

    async def extent(self, symbol: Symbol, *, start: date, end: date) -> StoredExtent | None:
        """What raw_range() would return, without reading it."""
        rows = await self._store.fetch_all(
            f"""
            SELECT trading_date, fetched_at_utc, COUNT(*) OVER () AS n,
                   MIN(trading_date) OVER () AS first {_VISIBLE_RANGE}
            ORDER BY h.trading_date DESC LIMIT 5
            """,
            (symbol.canonical, start.isoformat(), end.isoformat()),
        )
        for skipped, row in enumerate(rows):
            day = date.fromisoformat(row["trading_date"])
            fetched = datetime.fromisoformat(row["fetched_at_utc"])
            if _is_settled(symbol, day, fetched):
                return StoredExtent(
                    first_date=date.fromisoformat(row["first"]),
                    last_date=day,
                    count=int(row["n"]) - skipped,
                    fetched_at_utc=fetched,
                )
        return None

    async def nth_session(self, symbol: Symbol, *, start: date, position: int) -> date | None:
        """The date of the position-th stored session from start, counting from 1."""
        rows = await self._store.fetch_all(
            f"SELECT trading_date {_VISIBLE_RANGE} ORDER BY h.trading_date LIMIT 1 OFFSET ?",
            (symbol.canonical, start.isoformat(), date.max.isoformat(), position - 1),
        )
        return date.fromisoformat(rows[0]["trading_date"]) if rows else None

    async def raw_range(self, symbol: Symbol, *, start: date, end: date) -> tuple[RawBar, ...]:
        """Stored text values, for a worker that parses them away from the event loop."""
        rows = await self._store.fetch_all(
            f"""
            SELECT timestamp_utc, open, high, low, close, volume {_VISIBLE_RANGE}
            ORDER BY h.trading_date
            """,
            (symbol.canonical, start.isoformat(), end.isoformat()),
        )
        return tuple(
            (row["timestamp_utc"], row["open"], row["high"], row["low"], row["close"], int(row["volume"]))
            for row in rows
        )

    async def range(
        self, symbol: Symbol, *, start: date, end: date, settled_only: bool = False
    ) -> tuple[OHLCVBar, ...]:
        """Bars from start to end inclusive, oldest first; settled_only drops an unfinished session."""
        rows = await self._store.fetch_all(
            f"SELECT h.* {_VISIBLE_RANGE} ORDER BY h.trading_date",
            (symbol.canonical, start.isoformat(), end.isoformat()),
        )
        return tuple(
            OHLCVBar(
                symbol=symbol,
                timestamp_utc=datetime.fromisoformat(row["timestamp_utc"]),
                open=Decimal(row["open"]),
                high=Decimal(row["high"]),
                low=Decimal(row["low"]),
                close=Decimal(row["close"]),
                volume=int(row["volume"]),
            )
            for row in rows
            if not settled_only
            or _is_settled(
                symbol,
                date.fromisoformat(row["trading_date"]),
                datetime.fromisoformat(row["fetched_at_utc"]),
            )
        )

    async def merge_latest(
        self, symbol: Symbol, bars: Sequence[OHLCVBar], *, fetched_at_utc: datetime
    ) -> MergeOutcome:
        """Store the newest page. It replaces the whole history unless a finished day proves it fits."""
        block = _by_date(bars)
        first, last = min(block), max(block)
        async with self._store.serialized_writes():
            coverage = await self.coverage(symbol)
            if coverage is not None and fetched_at_utc < coverage.checked_at_utc:
                return MergeOutcome.SUPERSEDED
            if coverage is None or not await self._same_basis(coverage, block):
                revision = coverage.revision + 1 if coverage is not None else 1
                await self._discard(symbol, "revision >= ?", revision)
                await self._insert(symbol, revision, block, fetched_at_utc)
                await self._point_to(
                    BarCoverage(
                        symbol=symbol,
                        revision=revision,
                        first_date=first,
                        last_date=last,
                        wanted_from=min(first, coverage.wanted_from) if coverage is not None else first,
                        listed_since=None,
                        checked_at_utc=fetched_at_utc,
                    )
                )
                await self._discard(symbol, "revision < ?", revision)
                return MergeOutcome.REPLACED
            await self._insert(symbol, coverage.revision, block, fetched_at_utc)
            await self._point_to(
                BarCoverage(
                    symbol=symbol,
                    revision=coverage.revision,
                    first_date=min(first, coverage.first_date),
                    last_date=max(last, coverage.last_date),
                    wanted_from=min(first, coverage.wanted_from),
                    listed_since=coverage.listed_since,
                    checked_at_utc=fetched_at_utc,
                )
            )
            return MergeOutcome.EXTENDED

    async def merge_older(
        self, symbol: Symbol, bars: Sequence[OHLCVBar], *, fetched_at_utc: datetime
    ) -> MergeOutcome:
        """Store a page that overlaps the oldest stored days. CONFLICT means the basis has changed."""
        block = _by_date(bars)
        async with self._store.serialized_writes():
            coverage = await self.coverage(symbol)
            if coverage is None or not await self._same_basis(coverage, block):
                return MergeOutcome.CONFLICT
            older = {day: bar for day, bar in block.items() if day < coverage.first_date}
            if older:
                await self._insert(symbol, coverage.revision, older, fetched_at_utc)
            first = min(older, default=coverage.first_date)
            await self._point_to(
                BarCoverage(
                    symbol=symbol,
                    revision=coverage.revision,
                    first_date=first,
                    last_date=coverage.last_date,
                    wanted_from=min(first, coverage.wanted_from),
                    listed_since=coverage.listed_since if older else coverage.first_date,
                    checked_at_utc=coverage.checked_at_utc,
                )
            )
            return MergeOutcome.EXTENDED

    async def _same_basis(self, coverage: BarCoverage, block: dict[date, OHLCVBar]) -> bool:
        """True when the block repeats at least one finished stored day and every such close agrees."""
        if not block:
            return False
        symbol = coverage.symbol
        rows = await self._store.fetch_all(
            """
            SELECT trading_date, close, fetched_at_utc FROM daily_bar_history
            WHERE symbol = ? AND revision = ? AND trading_date BETWEEN ? AND ?
            """,
            (
                symbol.canonical,
                coverage.revision,
                max(coverage.first_date, min(block)).isoformat(),
                min(coverage.last_date, max(block)).isoformat(),
            ),
        )
        compared = 0
        for row in rows:
            day = date.fromisoformat(row["trading_date"])
            fresh = block.get(day)
            if fresh is None or not _is_settled(
                symbol, day, datetime.fromisoformat(row["fetched_at_utc"])
            ):
                continue
            if fresh.close != Decimal(row["close"]):
                return False
            compared += 1
        return compared > 0

    async def _insert(
        self, symbol: Symbol, revision: int, block: dict[date, OHLCVBar], fetched_at_utc: datetime
    ) -> None:
        # One statement, so the page commits as a whole and costs one fsync.
        payload = json.dumps(
            [
                [
                    day.isoformat(),
                    bar.timestamp_utc.astimezone(UTC).isoformat(),
                    str(bar.open),
                    str(bar.high),
                    str(bar.low),
                    str(bar.close),
                    bar.volume,
                ]
                for day, bar in sorted(block.items())
            ]
        )
        await self._store.execute_autocommit(
            """
            INSERT OR REPLACE INTO daily_bar_history (
                symbol, revision, trading_date, timestamp_utc,
                open, high, low, close, volume, fetched_at_utc
            )
            SELECT ?, ?, value ->> 0, value ->> 1, value ->> 2, value ->> 3, value ->> 4,
                   value ->> 5, value ->> 6, ?
            FROM json_each(?)
            """,
            (symbol.canonical, revision, fetched_at_utc.astimezone(UTC).isoformat(), payload),
        )

    async def _point_to(self, coverage: BarCoverage) -> None:
        await self._store.execute_autocommit(
            """
            INSERT OR REPLACE INTO daily_bar_coverage (
                symbol, revision, first_date, last_date, wanted_from, listed_since, checked_at_utc
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                coverage.symbol.canonical,
                coverage.revision,
                coverage.first_date.isoformat(),
                coverage.last_date.isoformat(),
                coverage.wanted_from.isoformat(),
                coverage.listed_since.isoformat() if coverage.listed_since is not None else None,
                coverage.checked_at_utc.astimezone(UTC).isoformat(),
            ),
        )

    async def _discard(self, symbol: Symbol, revision_filter: str, revision: int) -> None:
        await self._store.execute_autocommit(
            f"DELETE FROM daily_bar_history WHERE symbol = ? AND {revision_filter}",
            (symbol.canonical, revision),
        )


def _by_date(bars: Sequence[OHLCVBar]) -> dict[date, OHLCVBar]:
    return {exchange_trading_date(bar.symbol.exchange, bar.timestamp_utc): bar for bar in bars}
