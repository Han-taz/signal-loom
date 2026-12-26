"""Seeds stored daily history the way a broker page would."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, datetime
from decimal import Decimal

from app.db.bar_history import BarHistoryStore
from app.db.store import StateStore
from app.domain.models import Symbol
from app.workflow.models import OHLCVBar

BarRow = tuple[Symbol, str, datetime, Decimal, Decimal, Decimal, Decimal, int]


async def seed_daily_bars(
    store: StateStore, rows: Iterable[BarRow], *, fetched_at_utc: datetime | None = None
) -> None:
    by_symbol: dict[Symbol, list[OHLCVBar]] = {}
    for symbol, _trading_date, timestamp, open_, high, low, close, volume in rows:
        by_symbol.setdefault(symbol, []).append(
            OHLCVBar(
                symbol=symbol,
                timestamp_utc=timestamp,
                open=open_,
                high=high,
                low=low,
                close=close,
                volume=volume,
            )
        )
    for symbol, bars in by_symbol.items():
        await BarHistoryStore(store).merge_latest(
            symbol, bars, fetched_at_utc=fetched_at_utc or datetime.now(UTC)
        )
