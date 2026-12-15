"""Live quote-backed MarketDataProvider with SQLite WAL OHLCV bar persistence (G.6, B.2)."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

from app.brokers.base import BrokerAdapter
from app.db.store import StateStore
from app.domain.models import Symbol
from app.workflow.models import OHLCVBar


class LiveBrokerMarketDataProvider:
    """Combines persisted SQLite OHLCV history with live BrokerAdapter.get_quote snapshots."""

    def __init__(self, broker: BrokerAdapter, store: StateStore) -> None:
        self._broker = broker
        self._store = store

    async def get_bars(
        self,
        symbol: Symbol,
        *,
        as_of_utc: datetime,
        limit: int,
    ) -> tuple[OHLCVBar, ...]:
        cutoff = as_of_utc.astimezone(UTC)
        quote = await self._broker.get_quote(symbol)
        # Clamp quote timestamp to <= cutoff so point-in-time invariants hold
        bar_ts = min(quote.as_of_utc.astimezone(UTC), cutoff)
        await self._store.upsert_market_bar(
            symbol=symbol,
            timestamp_utc=bar_ts,
            open_price=quote.last_price,
            high_price=quote.last_price,
            low_price=quote.last_price,
            close_price=quote.last_price,
            volume=quote.volume,
        )

        rows = await self._store.list_market_bars(symbol, as_of_utc=cutoff, limit=max(1, limit))
        bars = [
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
        ]
        return tuple(bars)
