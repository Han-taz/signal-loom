"""Lines a person drew on a chart, kept per symbol (G.6)."""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Annotated, Literal, Self

import aiosqlite
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, model_validator

from app.db.rows import readable
from app.db.store import StateStore
from app.domain.models import Symbol

MAX_LINES_PER_SYMBOL = 50

_SCHEMA = """
CREATE TABLE IF NOT EXISTS chart_lines (
    line_id TEXT PRIMARY KEY,
    symbol TEXT NOT NULL,
    shape_json TEXT NOT NULL,
    label TEXT NOT NULL,
    created_at_utc TEXT NOT NULL,
    updated_at_utc TEXT NOT NULL
);
"""

Price = Annotated[Decimal, Field(gt=Decimal("0"), max_digits=20, decimal_places=6)]


class HorizontalLine(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    kind: Literal["horizontal"]
    price: Price


class ChartPoint(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    date: date
    price: Price


class TrendLine(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    kind: Literal["trend"]
    start: ChartPoint
    end: ChartPoint

    @model_validator(mode="after")
    def _forward(self) -> Self:
        if self.start.date >= self.end.date:
            raise ValueError("A trendline must start before it ends.")
        return self


LineShape = Annotated[HorizontalLine | TrendLine, Field(discriminator="kind")]
_SHAPE: TypeAdapter[HorizontalLine | TrendLine] = TypeAdapter(LineShape)


class ChartLine(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    line_id: str
    symbol: Symbol
    shape: LineShape
    label: str
    created_at_utc: datetime
    updated_at_utc: datetime


class ChartLineError(ValueError):
    """The line cannot be saved as asked."""


def _to_line(row: aiosqlite.Row) -> ChartLine:
    return ChartLine(
        line_id=row["line_id"],
        symbol=Symbol.parse(row["symbol"]),
        shape=_SHAPE.validate_json(row["shape_json"]),
        label=row["label"],
        created_at_utc=datetime.fromisoformat(row["created_at_utc"]),
        updated_at_utc=datetime.fromisoformat(row["updated_at_utc"]),
    )


class ChartLineStore:
    def __init__(self, store: StateStore) -> None:
        self._store = store

    async def ensure_schema(self) -> None:
        await self._store.execute_autocommit(_SCHEMA)

    async def list_for(self, symbol: Symbol) -> list[ChartLine]:
        rows = await self._store.fetch_all(
            "SELECT * FROM chart_lines WHERE symbol = ? ORDER BY created_at_utc, line_id",
            (symbol.canonical,),
        )
        return readable(rows, _to_line, "chart line")

    async def save(
        self, line_id: str, symbol: Symbol, shape: HorizontalLine | TrendLine, label: str
    ) -> ChartLine:
        """Create or replace one line. Repeating a request changes nothing."""
        now = datetime.now(UTC).isoformat()
        async with self._store.transaction() as conn:
            async with conn.execute(
                "SELECT symbol FROM chart_lines WHERE line_id = ?", (line_id,)
            ) as cur:
                existing = await cur.fetchone()
            if existing is not None and existing["symbol"] != symbol.canonical:
                raise ChartLineError(f"Line {line_id!r} belongs to {existing['symbol']}.")
            if existing is None:
                async with conn.execute(
                    "SELECT COUNT(*) AS n FROM chart_lines WHERE symbol = ?", (symbol.canonical,)
                ) as cur:
                    row = await cur.fetchone()
                if row is not None and row["n"] >= MAX_LINES_PER_SYMBOL:
                    raise ChartLineError(
                        f"{symbol.canonical} already has {MAX_LINES_PER_SYMBOL} lines."
                    )
            await conn.execute(
                """
                INSERT INTO chart_lines (
                    line_id, symbol, shape_json, label, created_at_utc, updated_at_utc
                ) VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(line_id) DO UPDATE SET
                    shape_json = excluded.shape_json, label = excluded.label,
                    updated_at_utc = excluded.updated_at_utc
                """,
                (line_id, symbol.canonical, shape.model_dump_json(), label, now, now),
            )
        return next(line for line in await self.list_for(symbol) if line.line_id == line_id)

    async def delete(self, line_id: str) -> bool:
        return (
            await self._store.execute_autocommit(
                "DELETE FROM chart_lines WHERE line_id = ?", (line_id,)
            )
            > 0
        )
