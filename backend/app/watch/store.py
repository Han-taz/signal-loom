"""SQLite storage of watches, with the cap enforced in the same transaction as the insert."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

import aiosqlite
from pydantic import TypeAdapter

from app.db.rows import readable
from app.db.store import StateStore
from app.watch.models import (
    MAX_ACTIVE_WATCHES,
    NoticeState,
    PriceCondition,
    TimeCondition,
    Watch,
    WatchCondition,
    WatchLimitError,
)

_KEEP_FINISHED = 100

_SCHEMA = """
CREATE TABLE IF NOT EXISTS watches (
    watch_id TEXT PRIMARY KEY,
    condition_json TEXT NOT NULL,
    note TEXT NOT NULL,
    status TEXT NOT NULL,
    created_by TEXT NOT NULL,
    created_at_utc TEXT NOT NULL,
    expires_at_utc TEXT NOT NULL,
    next_due_at_utc TEXT,
    last_checked_at_utc TEXT,
    last_error TEXT,
    last_triggered_at_utc TEXT,
    last_price TEXT,
    notice TEXT NOT NULL DEFAULT 'none'
);
"""
_CONDITION: TypeAdapter[PriceCondition | TimeCondition] = TypeAdapter(WatchCondition)


def _iso(value: datetime | None) -> str | None:
    return value.astimezone(UTC).isoformat() if value is not None else None


def _time(value: object) -> datetime | None:
    return datetime.fromisoformat(str(value)) if value is not None else None


def _to_watch(row: aiosqlite.Row) -> Watch:
    created, expires = _time(row["created_at_utc"]), _time(row["expires_at_utc"])
    assert created is not None and expires is not None
    return Watch(
        watch_id=row["watch_id"],
        condition=_CONDITION.validate_json(row["condition_json"]),
        note=row["note"],
        status=row["status"],
        created_by=row["created_by"],
        created_at_utc=created,
        expires_at_utc=expires,
        next_due_at_utc=_time(row["next_due_at_utc"]),
        last_checked_at_utc=_time(row["last_checked_at_utc"]),
        last_error=row["last_error"],
        last_triggered_at_utc=_time(row["last_triggered_at_utc"]),
        last_price=Decimal(row["last_price"]) if row["last_price"] is not None else None,
        notice=row["notice"],
    )


class WatchStore:
    def __init__(self, store: StateStore) -> None:
        self._store = store

    async def ensure_schema(self) -> None:
        await self._store.execute_autocommit(_SCHEMA)

    async def insert(self, watch: Watch) -> None:
        async with self._store.transaction() as conn:
            async with conn.execute(
                "SELECT COUNT(*) AS n FROM watches WHERE status = 'active'"
            ) as cur:
                row = await cur.fetchone()
            if row is not None and row["n"] >= MAX_ACTIVE_WATCHES:
                raise WatchLimitError(
                    f"감시는 {MAX_ACTIVE_WATCHES}개까지 켤 수 있습니다. 하나를 지운 뒤 추가하세요."
                )
            await conn.execute(
                """
                INSERT INTO watches (
                    watch_id, condition_json, note, status, created_by, created_at_utc,
                    expires_at_utc, next_due_at_utc
                ) VALUES (?, ?, ?, 'active', ?, ?, ?, ?)
                """,
                (
                    watch.watch_id,
                    watch.condition.model_dump_json(),
                    watch.note,
                    watch.created_by,
                    _iso(watch.created_at_utc),
                    _iso(watch.expires_at_utc),
                    _iso(watch.next_due_at_utc),
                ),
            )
            await conn.execute(
                """
                DELETE FROM watches WHERE status != 'active' AND notice != 'pending'
                AND watch_id NOT IN (
                    SELECT watch_id FROM watches WHERE status != 'active'
                    ORDER BY created_at_utc DESC LIMIT ?
                )
                """,
                (_KEEP_FINISHED,),
            )

    async def replace(self, watch: Watch) -> bool:
        """Save changed settings; False when the watch is no longer active."""
        return (
            await self._store.execute_autocommit(
                """
                UPDATE watches SET condition_json = ?, note = ?, expires_at_utc = ?,
                    next_due_at_utc = ?, last_checked_at_utc = NULL, last_error = NULL
                WHERE watch_id = ? AND status = 'active'
                """,
                (
                    watch.condition.model_dump_json(),
                    watch.note,
                    _iso(watch.expires_at_utc),
                    _iso(watch.next_due_at_utc),
                    watch.watch_id,
                ),
            )
            > 0
        )

    async def get(self, watch_id: str) -> Watch | None:
        rows = await self._store.fetch_all("SELECT * FROM watches WHERE watch_id = ?", (watch_id,))
        return _to_watch(rows[0]) if rows else None

    async def list_all(self) -> list[Watch]:
        rows = await self._store.fetch_all(
            "SELECT * FROM watches ORDER BY status = 'active' DESC, created_at_utc DESC, watch_id"
        )
        return readable(rows, _to_watch, "watch")

    async def list_active(self) -> list[Watch]:
        rows = await self._store.fetch_all(
            "SELECT * FROM watches WHERE status = 'active' ORDER BY created_at_utc, watch_id"
        )
        return readable(rows, _to_watch, "watch")

    async def delete(self, watch_id: str) -> bool:
        return (
            await self._store.execute_autocommit(
                "DELETE FROM watches WHERE watch_id = ?", (watch_id,)
            )
            > 0
        )

    async def expire(self, now: datetime) -> int:
        return await self._store.execute_autocommit(
            """
            UPDATE watches SET status = 'expired', next_due_at_utc = NULL
            WHERE status = 'active' AND expires_at_utc <= ?
            """,
            (_iso(now),),
        )

    async def mark_checked(self, watch_ids: list[str], now: datetime, error: str | None) -> None:
        marks = ", ".join("?" for _ in watch_ids)
        await self._store.execute_autocommit(
            f"UPDATE watches SET last_checked_at_utc = ?, last_error = ? WHERE watch_id IN ({marks})",
            (_iso(now), error, *watch_ids),
        )

    async def fire(self, watch: Watch, now: datetime, *, price: Decimal | None, next_due: datetime | None) -> bool:
        """Record that a watch fired and owes a notice. False when something else changed it.

        The compared fields are the ones the decision was based on, so an edited or deleted watch
        does not fire on its old condition.
        """
        return (
            await self._store.execute_autocommit(
                """
                UPDATE watches SET status = ?, last_triggered_at_utc = ?, last_price = ?,
                    next_due_at_utc = ?, notice = 'pending'
                WHERE watch_id = ? AND status = 'active' AND condition_json = ?
                    AND next_due_at_utc IS ?
                """,
                (
                    "active" if next_due is not None else "triggered",
                    _iso(now),
                    str(price) if price is not None else None,
                    _iso(next_due),
                    watch.watch_id,
                    watch.condition.model_dump_json(),
                    _iso(watch.next_due_at_utc),
                ),
            )
            > 0
        )

    async def list_owed_notices(self) -> list[Watch]:
        rows = await self._store.fetch_all("SELECT * FROM watches WHERE notice = 'pending'")
        return readable(rows, _to_watch, "watch")

    async def settle_notice(self, watch: Watch, state: NoticeState) -> None:
        await self._store.execute_autocommit(
            "UPDATE watches SET notice = ? WHERE watch_id = ? AND last_triggered_at_utc IS ?",
            (state, watch.watch_id, _iso(watch.last_triggered_at_utc)),
        )
