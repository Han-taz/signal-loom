"""Live quote- and historical-daily-bar-backed MarketDataProvider with SQLite WAL caching."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from decimal import Decimal
from typing import Literal
from zoneinfo import ZoneInfo

from app.brokers.base import BrokerAdapter, HistoricalBarProvider
from app.db.store import StateStore
from app.domain.errors import BrokerUnavailableError
from app.domain.models import Exchange, Symbol
from app.workflow.models import OHLCVBar

_KR_TZ = ZoneInfo("Asia/Seoul")
_US_TZ = ZoneInfo("America/New_York")
_DEFAULT_DAILY_CACHE_TTL_SECONDS = 6 * 3600


def _exchange_trading_date(exchange: Exchange, ts_utc: datetime) -> str:
    tz = _KR_TZ if exchange.is_domestic_kr else _US_TZ
    return ts_utc.astimezone(tz).date().isoformat()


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
    """Combines cached historical daily OHLCV bars with live BrokerAdapter.get_quote snapshots."""

    def __init__(
        self,
        broker: BrokerAdapter,
        store: StateStore,
        *,
        daily_cache_ttl_seconds: float = _DEFAULT_DAILY_CACHE_TTL_SECONDS,
    ) -> None:
        self._broker = broker
        self._store = store
        self._daily_cache_ttl = max(0.0, daily_cache_ttl_seconds)
        self._symbol_locks: dict[str, asyncio.Lock] = {}

    def _lock_for(self, symbol: Symbol) -> asyncio.Lock:
        lock = self._symbol_locks.get(symbol.canonical)
        if lock is None:
            lock = asyncio.Lock()
            self._symbol_locks[symbol.canonical] = lock
        return lock

    async def get_daily_bars(
        self,
        symbol: Symbol,
        *,
        as_of_utc: datetime | None = None,
        limit: int = 120,
        refresh: bool = False,
    ) -> tuple[tuple[OHLCVBar, ...], Literal["broker", "cache"]]:
        """Return up to `limit` historical daily bars, populating SQLite cache under a lock."""
        bounded_limit = max(1, min(limit, 365))
        now = datetime.now(UTC)
        cutoff = (as_of_utc or now).astimezone(UTC)

        async with self._lock_for(symbol):
            cached_rows = await self._store.list_daily_bars(
                symbol, as_of_utc=cutoff, limit=bounded_limit
            )
            fetched_at = await self._store.get_daily_bars_fetched_at(symbol)
            cache_fresh = (
                not refresh
                and len(cached_rows) >= bounded_limit
                and fetched_at is not None
                and self._daily_cache_ttl > 0
                and (now - fetched_at.astimezone(UTC)).total_seconds() < self._daily_cache_ttl
            )
            if cache_fresh:
                return _rows_to_bars(cached_rows), "cache"

            if not isinstance(self._broker, HistoricalBarProvider):
                if cached_rows:
                    return _rows_to_bars(cached_rows), "cache"
                raise BrokerUnavailableError(
                    f"Broker {self._broker.name!r} does not support historical daily OHLCV bars."
                )

            fetch_limit = min(365, max(bounded_limit, 120) + 5)
            fresh_bars = await self._broker.get_daily_bars(
                symbol, limit=fetch_limit, end_date_utc=cutoff
            )
            if fresh_bars:
                await self._store.upsert_daily_bars(
                    [
                        (
                            bar.symbol,
                            _exchange_trading_date(bar.symbol.exchange, bar.timestamp_utc),
                            bar.timestamp_utc,
                            bar.open,
                            bar.high,
                            bar.low,
                            bar.close,
                            bar.volume,
                        )
                        for bar in fresh_bars
                    ],
                    fetched_at_utc=now,
                )
            rows = await self._store.list_daily_bars(
                symbol, as_of_utc=cutoff, limit=bounded_limit
            )
            return _rows_to_bars(rows), "broker"

    async def get_bars(
        self,
        symbol: Symbol,
        *,
        as_of_utc: datetime,
        limit: int,
    ) -> tuple[OHLCVBar, ...]:
        cutoff = as_of_utc.astimezone(UTC)
        bounded_limit = max(1, limit)
        quote = await self._broker.get_quote(symbol)
        # Clamp quote timestamp to <= cutoff so point-in-time invariants hold
        bar_ts = min(quote.as_of_utc.astimezone(UTC), cutoff)

        if isinstance(self._broker, HistoricalBarProvider):
            daily_bars, _ = await self.get_daily_bars(
                symbol, as_of_utc=cutoff, limit=bounded_limit
            )
            live_day = _exchange_trading_date(symbol.exchange, bar_ts)
            merged = list(daily_bars)
            if merged and _exchange_trading_date(symbol.exchange, merged[-1].timestamp_utc) == live_day:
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
        await self._store.upsert_market_bar(
            symbol=symbol,
            timestamp_utc=bar_ts,
            open_price=quote.last_price,
            high_price=quote.last_price,
            low_price=quote.last_price,
            close_price=quote.last_price,
            volume=quote.volume,
        )
        rows = await self._store.list_market_bars(symbol, as_of_utc=cutoff, limit=bounded_limit)
        return _rows_to_bars(rows)
