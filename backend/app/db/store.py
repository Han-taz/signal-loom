"""Async SQLite (WAL) persistence for Kill Switch, orders, and broker tokens."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Literal, cast

import aiosqlite

from app.domain.models import (
    KillSwitchState,
    OrderRecord,
    OrderSide,
    OrderStatus,
    Symbol,
    TradingMode,
)

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS kill_switch (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    active INTEGER NOT NULL,
    reason TEXT NOT NULL,
    updated_at_utc TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS orders (
    idempotency_key TEXT PRIMARY KEY,
    strategy_id TEXT NOT NULL,
    run_id TEXT NOT NULL,
    symbol TEXT NOT NULL,
    side TEXT NOT NULL,
    quantity TEXT NOT NULL,
    order_kind TEXT NOT NULL,
    limit_price TEXT,
    status TEXT NOT NULL,
    broker_order_id TEXT,
    rejection_reason TEXT,
    rationale TEXT NOT NULL,
    created_at_utc TEXT NOT NULL,
    updated_at_utc TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_orders_created_at ON orders (created_at_utc DESC);

CREATE TABLE IF NOT EXISTS broker_tokens (
    broker TEXT NOT NULL,
    mode TEXT NOT NULL,
    token_kind TEXT NOT NULL,
    token_value TEXT NOT NULL,
    expires_at_utc TEXT NOT NULL,
    updated_at_utc TEXT NOT NULL,
    PRIMARY KEY (broker, mode, token_kind)
);

CREATE TABLE IF NOT EXISTS workflows (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    schema_version INTEGER NOT NULL,
    graph_json TEXT NOT NULL,
    created_at_utc TEXT NOT NULL,
    updated_at_utc TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_workflows_updated_at ON workflows (updated_at_utc DESC);

CREATE TABLE IF NOT EXISTS workflow_runs (
    run_id TEXT PRIMARY KEY,
    workflow_id TEXT NOT NULL,
    mode TEXT NOT NULL,
    as_of_utc TEXT NOT NULL,
    status TEXT NOT NULL,
    summary_json TEXT NOT NULL,
    created_at_utc TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_workflow_runs_wf ON workflow_runs (workflow_id, created_at_utc DESC);
"""


class StateStore:
    """Durable SQLite WAL store for SignalLoom trading state."""

    def __init__(self, db_path: Path) -> None:
        self._db_path = db_path
        self._conn: aiosqlite.Connection | None = None

    async def open(self) -> None:
        if str(self._db_path) != ":memory:":
            self._db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = await aiosqlite.connect(self._db_path)
        conn.row_factory = aiosqlite.Row
        await conn.execute("PRAGMA journal_mode=WAL;")
        await conn.execute("PRAGMA synchronous=FULL;")
        await conn.executescript(SCHEMA_SQL)
        now_iso = datetime.now(UTC).isoformat()
        await conn.execute(
            """
            INSERT OR IGNORE INTO kill_switch (id, active, reason, updated_at_utc)
            VALUES (1, 0, '', ?)
            """,
            (now_iso,),
        )
        await conn.commit()
        self._conn = conn

    async def close(self) -> None:
        if self._conn is not None:
            await self._conn.close()
            self._conn = None

    def _require_conn(self) -> aiosqlite.Connection:
        if self._conn is None:
            raise RuntimeError("StateStore is not open. Call await store.open() first.")
        return self._conn

    async def get_kill_switch(self) -> KillSwitchState:
        conn = self._require_conn()
        async with conn.execute(
            "SELECT active, reason, updated_at_utc FROM kill_switch WHERE id = 1"
        ) as cur:
            row = await cur.fetchone()
        if row is None:
            return KillSwitchState(
                active=True,
                reason="fail-closed: missing kill_switch row",
                updated_at_utc=datetime.now(UTC),
            )
        return KillSwitchState(
            active=bool(row["active"]),
            reason=str(row["reason"]),
            updated_at_utc=datetime.fromisoformat(str(row["updated_at_utc"])),
        )

    async def set_kill_switch(self, active: bool, reason: str = "") -> KillSwitchState:
        conn = self._require_conn()
        now = datetime.now(UTC)
        await conn.execute(
            """
            UPDATE kill_switch
            SET active = ?, reason = ?, updated_at_utc = ?
            WHERE id = 1
            """,
            (1 if active else 0, reason, now.isoformat()),
        )
        await conn.commit()
        return KillSwitchState(active=active, reason=reason, updated_at_utc=now)

    async def get_order(self, idempotency_key: str) -> OrderRecord | None:
        conn = self._require_conn()
        async with conn.execute(
            "SELECT * FROM orders WHERE idempotency_key = ?", (idempotency_key,)
        ) as cur:
            row = await cur.fetchone()
        return _row_to_order(row) if row is not None else None

    async def list_orders(self, limit: int = 50) -> list[OrderRecord]:
        conn = self._require_conn()
        async with conn.execute(
            "SELECT * FROM orders ORDER BY created_at_utc DESC LIMIT ?", (limit,)
        ) as cur:
            rows = await cur.fetchall()
        return [_row_to_order(r) for r in rows]

    async def insert_order(self, record: OrderRecord) -> bool:
        """Insert a new OrderRecord. Returns False if idempotency_key already exists."""
        conn = self._require_conn()
        cur = await conn.execute(
            """
            INSERT OR IGNORE INTO orders (
                idempotency_key, strategy_id, run_id, symbol, side, quantity,
                order_kind, limit_price, status, broker_order_id, rejection_reason,
                rationale, created_at_utc, updated_at_utc
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                record.idempotency_key,
                record.strategy_id,
                record.run_id,
                record.symbol.canonical,
                record.side.value,
                str(record.quantity),
                record.order_kind,
                str(record.limit_price) if record.limit_price is not None else None,
                record.status.value,
                record.broker_order_id,
                record.rejection_reason,
                record.rationale,
                record.created_at_utc.isoformat(),
                record.updated_at_utc.isoformat(),
            ),
        )
        await conn.commit()
        return cur.rowcount == 1

    async def update_order_status(
        self,
        idempotency_key: str,
        *,
        status: OrderStatus,
        broker_order_id: str | None = None,
        rejection_reason: str | None = None,
    ) -> OrderRecord:
        conn = self._require_conn()
        now = datetime.now(UTC)
        await conn.execute(
            """
            UPDATE orders
            SET status = ?,
                broker_order_id = COALESCE(?, broker_order_id),
                rejection_reason = COALESCE(?, rejection_reason),
                updated_at_utc = ?
            WHERE idempotency_key = ?
            """,
            (
                status.value,
                broker_order_id,
                rejection_reason,
                now.isoformat(),
                idempotency_key,
            ),
        )
        await conn.commit()
        updated = await self.get_order(idempotency_key)
        if updated is None:
            raise KeyError(f"Order not found for idempotency_key={idempotency_key!r}")
        return updated

    async def get_cached_token(
        self, broker: str, mode: TradingMode, token_kind: str
    ) -> tuple[str, datetime] | None:
        conn = self._require_conn()
        async with conn.execute(
            """
            SELECT token_value, expires_at_utc
            FROM broker_tokens
            WHERE broker = ? AND mode = ? AND token_kind = ?
            """,
            (broker, mode.value, token_kind),
        ) as cur:
            row = await cur.fetchone()
        if row is None:
            return None
        return str(row["token_value"]), datetime.fromisoformat(str(row["expires_at_utc"]))

    async def save_cached_token(
        self,
        broker: str,
        mode: TradingMode,
        token_kind: str,
        token_value: str,
        expires_at_utc: datetime,
    ) -> None:
        conn = self._require_conn()
        now = datetime.now(UTC)
        await conn.execute(
            """
            INSERT INTO broker_tokens (
                broker, mode, token_kind, token_value, expires_at_utc, updated_at_utc
            ) VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(broker, mode, token_kind) DO UPDATE SET
                token_value = excluded.token_value,
                expires_at_utc = excluded.expires_at_utc,
                updated_at_utc = excluded.updated_at_utc
            """,
            (
                broker,
                mode.value,
                token_kind,
                token_value,
                expires_at_utc.astimezone(UTC).isoformat(),
                now.isoformat(),
            ),
        )
        await conn.commit()

    async def delete_cached_token(
        self, broker: str, mode: TradingMode, token_kind: str
    ) -> None:
        conn = self._require_conn()
        await conn.execute(
            """
            DELETE FROM broker_tokens
            WHERE broker = ? AND mode = ? AND token_kind = ?
            """,
            (broker, mode.value, token_kind),
        )
        await conn.commit()

    async def save_workflow(
        self,
        *,
        workflow_id: str,
        name: str,
        schema_version: int,
        graph_json: str,
    ) -> None:
        conn = self._require_conn()
        now = datetime.now(UTC).isoformat()
        await conn.execute(
            """
            INSERT INTO workflows (
                id, name, schema_version, graph_json, created_at_utc, updated_at_utc
            ) VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                name = excluded.name,
                schema_version = excluded.schema_version,
                graph_json = excluded.graph_json,
                updated_at_utc = excluded.updated_at_utc
            """,
            (workflow_id, name, schema_version, graph_json, now, now),
        )
        await conn.commit()

    async def get_workflow_json(self, workflow_id: str) -> str | None:
        conn = self._require_conn()
        async with conn.execute(
            "SELECT graph_json FROM workflows WHERE id = ?", (workflow_id,)
        ) as cur:
            row = await cur.fetchone()
        return str(row["graph_json"]) if row is not None else None

    async def list_workflow_jsons(self, limit: int = 100) -> list[str]:
        conn = self._require_conn()
        async with conn.execute(
            "SELECT graph_json FROM workflows ORDER BY updated_at_utc DESC LIMIT ?",
            (limit,),
        ) as cur:
            rows = await cur.fetchall()
        return [str(r["graph_json"]) for r in rows]

    async def delete_workflow(self, workflow_id: str) -> bool:
        conn = self._require_conn()
        cur = await conn.execute("DELETE FROM workflows WHERE id = ?", (workflow_id,))
        await conn.commit()
        return cur.rowcount > 0

    async def save_workflow_run(
        self,
        *,
        run_id: str,
        workflow_id: str,
        mode: TradingMode,
        as_of_utc: datetime,
        status: str,
        summary_json: str,
    ) -> None:
        conn = self._require_conn()
        now = datetime.now(UTC).isoformat()
        await conn.execute(
            """
            INSERT OR REPLACE INTO workflow_runs (
                run_id, workflow_id, mode, as_of_utc, status, summary_json, created_at_utc
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                run_id,
                workflow_id,
                mode.value,
                as_of_utc.astimezone(UTC).isoformat(),
                status,
                summary_json,
                now,
            ),
        )
        await conn.commit()


def _row_to_order(row: aiosqlite.Row) -> OrderRecord:
    order_kind = cast(Literal["market", "limit"], str(row["order_kind"]))
    raw_limit = row["limit_price"]
    return OrderRecord(
        idempotency_key=str(row["idempotency_key"]),
        strategy_id=str(row["strategy_id"]),
        run_id=str(row["run_id"]),
        symbol=Symbol.parse(str(row["symbol"])),
        side=OrderSide(str(row["side"])),
        quantity=Decimal(str(row["quantity"])),
        order_kind=order_kind,
        limit_price=Decimal(str(raw_limit)) if raw_limit is not None else None,
        status=OrderStatus(str(row["status"])),
        broker_order_id=(
            str(row["broker_order_id"]) if row["broker_order_id"] is not None else None
        ),
        rejection_reason=(
            str(row["rejection_reason"]) if row["rejection_reason"] is not None else None
        ),
        rationale=str(row["rationale"]),
        created_at_utc=datetime.fromisoformat(str(row["created_at_utc"])),
        updated_at_utc=datetime.fromisoformat(str(row["updated_at_utc"])),
    )
