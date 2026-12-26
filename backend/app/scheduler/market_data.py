"""Live quote- and historical-daily-bar-backed MarketDataProvider with SQLite WAL caching."""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Literal

from app.brokers.base import BrokerAdapter
from app.db.store import StateStore
from app.domain.errors import BrokerUnavailableError, PriceHistoryUnavailableError
from app.domain.models import Symbol
from app.engine.market_calendar import is_trading_day, market_of
from app.engine.market_hours import exchange_trading_date, session_close_utc, session_started
from app.market.bar_history import MAX_DAILY_BARS, BarHistoryService
from app.workflow.models import OHLCVBar

logger = logging.getLogger(__name__)

# For the quote and the history together. Below the scheduler's node timeout of 20 seconds, so a
# slow history cannot take the quote with it.
_READ_SECONDS = 15.0


def _rows_to_bars(rows: list[dict[str, str | int]]) -> tuple[OHLCVBar, ...]:
    return tuple(
        OHLCVBar(
            symbol=Symbol.parse(str(row["symbol"])),
            timestamp_utc=datetime.fromisoformat(str(row["timestamp_utc"])),
            open=Decimal(str(row["open"])),
            high=Decimal(str(row["high"])),
            low=Decimal(str(row["low"])),
            close=Decimal(str(row["close"])),
            volume=int(row["volume"]),
        )
        for row in rows
    )


class LiveBrokerMarketDataProvider:
    """Combines the stored daily history with live BrokerAdapter.get_quote snapshots."""

    def __init__(
        self,
        broker: BrokerAdapter,
        store: StateStore,
        *,
        history: BarHistoryService | None = None,
    ) -> None:
        self._broker = broker
        self._store = store
        self.history = history or BarHistoryService(broker, store)

    async def get_daily_bars(
        self,
        symbol: Symbol,
        *,
        as_of_utc: datetime | None = None,
        limit: int = 120,
        refresh: bool = False,
        max_requests: int | None = None,
    ) -> tuple[tuple[OHLCVBar, ...], Literal["broker", "cache"]]:
        """Return the newest `limit` daily bars, loading missing ones from the broker."""
        if not 1 <= limit <= MAX_DAILY_BARS:
            raise ValueError(f"Daily bar limit must be between 1 and {MAX_DAILY_BARS}, got {limit}.")
        cutoff = (as_of_utc or self.history.now()).astimezone(UTC)
        if not self.history.can_fetch():
            rows = await self._store.list_daily_bars(symbol, as_of_utc=cutoff, limit=limit)
            if not rows:
                raise BrokerUnavailableError(
                    f"Broker {self._broker.name!r} does not support historical daily OHLCV bars."
                )
            return _rows_to_bars(rows), "cache"
        requested = False
        previous: int | None = None
        while True:
            requested |= await self.history.ensure_count(
                symbol,
                as_of_utc=cutoff,
                limit=limit,
                refresh=refresh and previous is None,
                max_requests=max_requests,
            )
            rows = await self._store.list_daily_bars(symbol, as_of_utc=cutoff, limit=limit)
            # Another task can replace the series between the load and the read, which leaves one
            # page. A second load then restores it; a young listing stays equally short.
            if not rows or len(rows) >= limit or len(rows) == previous:
                break
            previous = len(rows)
        return _rows_to_bars(rows), "broker" if requested else "cache"

    async def get_completed_bars(
        self, symbol: Symbol, *, before: date, limit: int
    ) -> tuple[OHLCVBar, ...]:
        """Finished sessions from the stored history. Needs no quote.

        Raises BrokerUnavailableError when the broker did not return the newest of them.
        """
        end = before - timedelta(days=1)
        # At least 240 sessions a year, plus room for a long holiday.
        start = before - timedelta(days=limit * 365 // 240 + 15)
        if self.history.can_fetch():
            await self.history.ensure(symbol, start, end)
        bars = await self.history.bars.range(symbol, start=start, end=end, settled_only=True)
        if self.history.can_fetch():
            coverage = await self.history.bars.coverage(symbol)
            newest = end
            while not is_trading_day(market_of(symbol.exchange), newest):
                newest -= timedelta(days=1)
            # A halted stock has no bar on that day, so asking after its close is enough.
            if coverage is None or (
                (not bars or exchange_trading_date(symbol.exchange, bars[-1].timestamp_utc) < newest)
                and coverage.checked_at_utc < session_close_utc(symbol.exchange, newest)
            ):
                raise BrokerUnavailableError(
                    f"{symbol.canonical}: the price history up to {newest} could not be read."
                )
        return bars[-limit:]

    async def get_bars(
        self,
        symbol: Symbol,
        *,
        as_of_utc: datetime,
        limit: int,
    ) -> tuple[OHLCVBar, ...]:
        """Daily bars that end with the live price.

        Raises PriceHistoryUnavailableError, which carries that price, when the bars cannot be read
        in time or date from before the last open: a split may have rescaled them since.
        """
        deadline = asyncio.get_running_loop().time() + _READ_SECONDS
        cutoff = as_of_utc.astimezone(UTC)
        bounded_limit = max(1, limit)
        quote = await self._broker.get_quote(symbol)
        # Clamp quote timestamp to <= cutoff so point-in-time invariants hold
        bar_ts = min(quote.as_of_utc.astimezone(UTC), cutoff)

        # A quote read on a day without a session, or before its open, repeats the previous close.
        # A bar made of it would shift every indicator by one day.
        in_session = session_started(symbol.exchange, bar_ts)
        if in_session or not self.history.can_fetch():
            # Kept as evidence of the highest price seen between two loads of today's bar, and as
            # the only bars of a broker without a daily history.
            await self._store.upsert_market_bar(
                symbol=symbol,
                timestamp_utc=bar_ts,
                open_price=quote.last_price,
                high_price=quote.last_price,
                low_price=quote.last_price,
                close_price=quote.last_price,
                volume=quote.volume,
            )

        if self.history.can_fetch():
            try:
                async with asyncio.timeout_at(deadline):
                    daily_bars, _ = await self.get_daily_bars(
                        symbol, as_of_utc=cutoff, limit=bounded_limit
                    )
                    coverage = await self.history.bars.coverage(symbol)
                if daily_bars and (coverage is None or not self.history.is_current(coverage)):
                    raise BrokerUnavailableError("The broker returned no newer daily bars.")
            except Exception as exc:
                logger.warning("No current daily bars of %s", symbol.canonical, exc_info=True)
                raise PriceHistoryUnavailableError(
                    f"{symbol.canonical}: the price history could not be read "
                    f"({str(exc) or exc.__class__.__name__}).",
                    last_price=quote.last_price,
                ) from exc
            if not in_session:
                return daily_bars
            live_day = exchange_trading_date(symbol.exchange, bar_ts)
            merged = list(daily_bars)
            if merged and exchange_trading_date(symbol.exchange, merged[-1].timestamp_utc) == live_day:
                prev = merged[-1]
                merged[-1] = OHLCVBar(
                    symbol=symbol,
                    timestamp_utc=bar_ts,
                    open=prev.open,
                    high=max(prev.high, quote.last_price),
                    low=min(prev.low, quote.last_price),
                    close=quote.last_price,
                    volume=max(prev.volume, quote.volume),
                )
            else:
                merged.append(
                    OHLCVBar(
                        symbol=symbol,
                        timestamp_utc=bar_ts,
                        open=quote.last_price,
                        high=quote.last_price,
                        low=quote.last_price,
                        close=quote.last_price,
                        volume=quote.volume,
                    )
                )
            return tuple(merged[-bounded_limit:])

        # Fallback for lightweight brokers without historical bar API (e.g., unit-test fakes)
        rows = await self._store.list_market_bars(symbol, as_of_utc=cutoff, limit=bounded_limit)
        return _rows_to_bars(rows)
