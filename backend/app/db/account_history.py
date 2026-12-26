"""Daily account equity per currency, recorded from installation onwards (G.6).

A day the app did not observe has no row. Nothing is filled in or carried forward.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict

from app.db.store import StateStore
from app.domain.models import Currency, TradingMode

_SCHEMA = """
CREATE TABLE IF NOT EXISTS account_snapshots (
    mode TEXT NOT NULL,
    currency TEXT NOT NULL,
    trading_date TEXT NOT NULL,
    equity TEXT NOT NULL,
    cash TEXT NOT NULL,
    is_final INTEGER NOT NULL,
    captured_at_utc TEXT NOT NULL,
    PRIMARY KEY (mode, currency, trading_date)
);
"""


class DailyEquity(BaseModel):
    """Equity on one exchange-local date. `is_final` means it was read after the close."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    date: date
    equity: Decimal
    cash: Decimal
    is_final: bool
    captured_at_utc: datetime


class AccountHistoryStore:
    def __init__(self, store: StateStore, mode: TradingMode) -> None:
        self._store = store
        self._mode = mode

    async def ensure_schema(self) -> None:
        await self._store.execute_autocommit(_SCHEMA)

    async def record(self, currency: Currency, day: DailyEquity) -> None:
        """Write one day. A value read after the close is never replaced."""
        await self._store.execute_autocommit(
            """
            INSERT INTO account_snapshots (
                mode, currency, trading_date, equity, cash, is_final, captured_at_utc
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(mode, currency, trading_date) DO UPDATE SET
                equity = excluded.equity, cash = excluded.cash,
                is_final = excluded.is_final, captured_at_utc = excluded.captured_at_utc
            WHERE account_snapshots.is_final = 0
            """,
            (
                self._mode.value,
                currency.value,
                day.date.isoformat(),
                str(day.equity),
                str(day.cash),
                int(day.is_final),
                day.captured_at_utc.astimezone(UTC).isoformat(),
            ),
        )

    async def days(self, currency: Currency) -> list[DailyEquity]:
        rows = await self._store.fetch_all(
            """
            SELECT trading_date, equity, cash, is_final, captured_at_utc FROM account_snapshots
            WHERE mode = ? AND currency = ? ORDER BY trading_date
            """,
            (self._mode.value, currency.value),
        )
        return [
            DailyEquity(
                date=date.fromisoformat(row["trading_date"]),
                equity=Decimal(row["equity"]),
                cash=Decimal(row["cash"]),
                is_final=bool(row["is_final"]),
                captured_at_utc=datetime.fromisoformat(row["captured_at_utc"]),
            )
            for row in rows
        ]
