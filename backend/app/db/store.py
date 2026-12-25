"""Async SQLite (WAL) persistence for Kill Switch, orders, and broker tokens."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import TYPE_CHECKING, Literal, cast

import aiosqlite

if TYPE_CHECKING:
    from app.notifications.base import AlertEvent

from app.domain.errors import (
    LiveTradingDisabledError,
    WorkflowDependencyConflictError,
    WorkflowRevisionConflictError,
)
from app.domain.models import (
    ApprovalStatus,
    Currency,
    KillSwitchState,
    OrderIntent,
    OrderRecord,
    OrderSide,
    OrderStatus,
    PendingApproval,
    Symbol,
    TradingMode,
)
from app.domain.receipts import (
    DecisionOutcome,
    DecisionReceipt,
    EvidenceSnapshot,
    ExecutionChannel,
    InterventionEvent,
    ReasonCode,
)
from app.workflow.models import ExecutionPolicy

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
    filled_qty TEXT NOT NULL DEFAULT '0',
    avg_fill_price TEXT,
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

CREATE TABLE IF NOT EXISTS strategy_schedules (
    schedule_id TEXT PRIMARY KEY,
    workflow_id TEXT NOT NULL,
    name TEXT NOT NULL,
    enabled INTEGER NOT NULL,
    interval_seconds INTEGER NOT NULL,
    market_hours_only INTEGER NOT NULL,
    execution_policy TEXT NOT NULL,
    last_run_at_utc TEXT,
    last_status TEXT,
    last_error TEXT,
    created_at_utc TEXT NOT NULL,
    updated_at_utc TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_strategy_schedules_updated ON strategy_schedules (updated_at_utc DESC);

CREATE TABLE IF NOT EXISTS market_bars (
    symbol TEXT NOT NULL,
    timestamp_utc TEXT NOT NULL,
    open TEXT NOT NULL,
    high TEXT NOT NULL,
    low TEXT NOT NULL,
    close TEXT NOT NULL,
    volume INTEGER NOT NULL,
    PRIMARY KEY (symbol, timestamp_utc)
);

CREATE INDEX IF NOT EXISTS idx_market_bars_sym_ts ON market_bars (symbol, timestamp_utc DESC);

CREATE TABLE IF NOT EXISTS daily_bars (
    symbol TEXT NOT NULL,
    trading_date TEXT NOT NULL,
    timestamp_utc TEXT NOT NULL,
    open TEXT NOT NULL,
    high TEXT NOT NULL,
    low TEXT NOT NULL,
    close TEXT NOT NULL,
    volume INTEGER NOT NULL,
    fetched_at_utc TEXT NOT NULL,
    PRIMARY KEY (symbol, trading_date)
);

CREATE INDEX IF NOT EXISTS idx_daily_bars_sym_ts ON daily_bars (symbol, timestamp_utc DESC);

CREATE TABLE IF NOT EXISTS pending_approvals (
    approval_id TEXT PRIMARY KEY,
    schedule_id TEXT NOT NULL,
    schedule_name TEXT NOT NULL,
    workflow_id TEXT NOT NULL,
    intent_json TEXT NOT NULL,
    status TEXT NOT NULL,
    decision_reason TEXT NOT NULL DEFAULT '',
    order_idempotency_key TEXT,
    created_at_utc TEXT NOT NULL,
    expires_at_utc TEXT NOT NULL,
    decided_at_utc TEXT
);

CREATE INDEX IF NOT EXISTS idx_pending_approvals_status_created
    ON pending_approvals (status, created_at_utc DESC);

CREATE TABLE IF NOT EXISTS equity_high_water_marks (
    mode TEXT NOT NULL,
    currency TEXT NOT NULL,
    trading_date TEXT NOT NULL,
    opening_equity TEXT NOT NULL,
    peak_equity TEXT NOT NULL,
    last_equity TEXT NOT NULL,
    updated_at_utc TEXT NOT NULL,
    PRIMARY KEY (mode, currency)
);

CREATE TABLE IF NOT EXISTS position_watermarks (
    mode TEXT NOT NULL,
    symbol TEXT NOT NULL,
    high_watermark TEXT NOT NULL,
    updated_at_utc TEXT NOT NULL,
    PRIMARY KEY (mode, symbol)
);

CREATE TABLE IF NOT EXISTS evidence_snapshots (
    evidence_hash TEXT PRIMARY KEY,
    schema_version INTEGER NOT NULL DEFAULT 1,
    source_kind TEXT NOT NULL DEFAULT 'workflow_run',
    symbol TEXT,
    latest_bar_date TEXT NOT NULL DEFAULT '',
    is_stale INTEGER NOT NULL DEFAULT 0,
    payload_json TEXT NOT NULL,
    created_at_utc TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_evidence_symbol_created
    ON evidence_snapshots (symbol, created_at_utc DESC);

CREATE TABLE IF NOT EXISTS decision_receipts (
    receipt_id TEXT PRIMARY KEY,
    schema_version INTEGER NOT NULL DEFAULT 1,
    run_id TEXT,
    schedule_id TEXT,
    workflow_id TEXT,
    order_idempotency_key TEXT,
    approval_id TEXT,
    mode TEXT NOT NULL,
    channel TEXT NOT NULL,
    execution_policy TEXT,
    symbol TEXT,
    side TEXT,
    quantity TEXT,
    reference_price TEXT,
    outcome TEXT NOT NULL,
    primary_reason_code TEXT NOT NULL,
    reason_params_json TEXT NOT NULL DEFAULT '{}',
    evidence_hash TEXT,
    repeat_count INTEGER NOT NULL DEFAULT 1,
    decided_at_utc TEXT NOT NULL,
    last_observed_at_utc TEXT NOT NULL,
    tags_json TEXT NOT NULL DEFAULT '[]'
);

CREATE INDEX IF NOT EXISTS idx_receipts_schedule_time
    ON decision_receipts (schedule_id, decided_at_utc DESC);
CREATE INDEX IF NOT EXISTS idx_receipts_workflow_time
    ON decision_receipts (workflow_id, decided_at_utc DESC);
CREATE INDEX IF NOT EXISTS idx_receipts_order_key
    ON decision_receipts (order_idempotency_key);
CREATE INDEX IF NOT EXISTS idx_receipts_approval_id
    ON decision_receipts (approval_id);
CREATE INDEX IF NOT EXISTS idx_receipts_outcome_time
    ON decision_receipts (outcome, decided_at_utc DESC);

CREATE TABLE IF NOT EXISTS intervention_events (
    event_id TEXT PRIMARY KEY,
    schedule_id TEXT,
    workflow_id TEXT,
    symbol TEXT,
    kind TEXT NOT NULL,
    linked_receipt_id TEXT,
    order_idempotency_key TEXT,
    approval_id TEXT,
    reason TEXT NOT NULL DEFAULT '',
    occurred_at_utc TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_interventions_sched_time
    ON intervention_events (schedule_id, occurred_at_utc DESC);

CREATE TABLE IF NOT EXISTS copilot_threads (
    thread_id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    model TEXT,
    page TEXT NOT NULL DEFAULT '/',
    created_at_utc TEXT NOT NULL,
    updated_at_utc TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_copilot_threads_updated
    ON copilot_threads (updated_at_utc DESC);

CREATE TABLE IF NOT EXISTS copilot_messages (
    message_id TEXT PRIMARY KEY,
    thread_id TEXT NOT NULL REFERENCES copilot_threads(thread_id) ON DELETE CASCADE,
    seq INTEGER NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
    text TEXT NOT NULL,
    intent TEXT,
    model_used TEXT,
    surfaces_json TEXT NOT NULL DEFAULT '[]',
    suggestions_json TEXT NOT NULL DEFAULT '[]',
    tool_calls_json TEXT NOT NULL DEFAULT '[]',
    skills_used_json TEXT NOT NULL DEFAULT '[]',
    order_draft_json TEXT,
    proposal_id TEXT,
    created_at_utc TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_copilot_messages_thread_seq
    ON copilot_messages (thread_id, seq ASC);

CREATE TABLE IF NOT EXISTS db_identity (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    broker TEXT NOT NULL,
    trading_mode TEXT NOT NULL,
    account_fingerprint TEXT NOT NULL,
    bound_at_utc TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS schedule_claims (
    schedule_id TEXT NOT NULL,
    bucket_epoch INTEGER NOT NULL,
    run_id TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'claimed',
    created_at_utc TEXT NOT NULL,
    updated_at_utc TEXT NOT NULL,
    PRIMARY KEY (schedule_id, bucket_epoch)
);

CREATE TABLE IF NOT EXISTS alert_outbox (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,
    severity TEXT NOT NULL,
    title TEXT NOT NULL,
    message TEXT NOT NULL,
    details_json TEXT NOT NULL DEFAULT '{}',
    occurred_at_utc TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 1,
    max_attempts INTEGER NOT NULL DEFAULT 5,
    next_retry_at_utc TEXT NOT NULL,
    last_error TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'pending',
    delivered_at_utc TEXT,
    created_at_utc TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_alert_outbox_due
    ON alert_outbox(status, next_retry_at_utc);
"""


class StateStore:
    """Durable SQLite WAL store for SignalLoom trading state."""

    def __init__(self, db_path: Path) -> None:
        self._db_path = db_path
        self._conn: aiosqlite.Connection | None = None
        self._write_lock = asyncio.Lock()

    async def open(self) -> None:
        if str(self._db_path) != ":memory:":
            self._db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = await aiosqlite.connect(self._db_path, isolation_level=None)
        conn.row_factory = aiosqlite.Row
        await conn.execute("PRAGMA journal_mode=WAL;")
        await conn.execute("PRAGMA synchronous=FULL;")
        await conn.execute("PRAGMA foreign_keys=ON;")
        await conn.execute("PRAGMA busy_timeout=5000;")
        await conn.executescript(SCHEMA_SQL)
        # Idempotent additive schema migrations for pre-existing SQLite databases
        async with conn.execute("PRAGMA table_info(orders)") as cur:
            order_cols = {str(r["name"]) for r in await cur.fetchall()}
        if "filled_qty" not in order_cols:
            await conn.execute("ALTER TABLE orders ADD COLUMN filled_qty TEXT NOT NULL DEFAULT '0'")
        if "avg_fill_price" not in order_cols:
            await conn.execute("ALTER TABLE orders ADD COLUMN avg_fill_price TEXT")
        if "reference_price" not in order_cols:
            await conn.execute("ALTER TABLE orders ADD COLUMN reference_price TEXT")
        if "submit_started_at_utc" not in order_cols:
            await conn.execute("ALTER TABLE orders ADD COLUMN submit_started_at_utc TEXT")
        async with conn.execute("PRAGMA table_info(workflows)") as cur:
            workflow_cols = {str(r["name"]) for r in await cur.fetchall()}
        if "revision" not in workflow_cols:
            await conn.execute("ALTER TABLE workflows ADD COLUMN revision INTEGER NOT NULL DEFAULT 1")
        async with conn.execute("PRAGMA table_info(copilot_messages)") as cur:
            cm_cols = {str(r["name"]) for r in await cur.fetchall()}
        if "tool_calls_json" not in cm_cols:
            await conn.execute(
                "ALTER TABLE copilot_messages ADD COLUMN tool_calls_json TEXT NOT NULL DEFAULT '[]'"
            )
        if "skills_used_json" not in cm_cols:
            await conn.execute(
                "ALTER TABLE copilot_messages ADD COLUMN skills_used_json TEXT NOT NULL DEFAULT '[]'"
            )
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

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator[aiosqlite.Connection]:
        """Serialize multi-statement writes and rollback on any error or cancellation."""
        conn = self._require_conn()
        async with self._write_lock:
            if conn.in_transaction:
                await conn.commit()
            await conn.execute("BEGIN IMMEDIATE")
            try:
                yield conn
                await conn.commit()
            except BaseException:
                if conn.in_transaction:
                    await conn.rollback()
                raise

    async def bind_or_verify_identity(
        self,
        *,
        broker: str,
        mode: TradingMode,
        account_fingerprint: str,
    ) -> None:
        """Bind DB to (broker, trading_mode, account_fingerprint); fail closed on mismatch (P0-02)."""
        conn = self._require_conn()
        async with conn.execute(
            "SELECT broker, trading_mode, account_fingerprint FROM db_identity WHERE id = 1"
        ) as cur:
            row = await cur.fetchone()
        if row is not None:
            stored_mode = str(row["trading_mode"])
            stored_fp = str(row["account_fingerprint"])
            if stored_mode != mode.value or (
                stored_fp and account_fingerprint and stored_fp != account_fingerprint
            ):
                raise LiveTradingDisabledError(
                    f"Database identity mismatch: DB is bound to mode={stored_mode!r} "
                    f"(account={stored_fp!r}), refusing startup for mode={mode.value!r} "
                    f"(account={account_fingerprint!r}). Use a separate DATABASE_PATH per mode/account."
                )
            return

        # Pre-existing unbound database check: refuse opening a populated paper DB directly in LIVE mode
        if mode == TradingMode.LIVE:
            async with conn.execute(
                """
                SELECT
                    (SELECT COUNT(*) FROM orders)
                    + (SELECT COUNT(*) FROM strategy_schedules WHERE enabled = 1) AS cnt
                """
            ) as cur:
                pop_row = await cur.fetchone()
                if pop_row is not None and int(pop_row["cnt"]) > 0:
                    raise LiveTradingDisabledError(
                        "Refusing to open an unbound database with existing orders or enabled "
                        "schedules directly in LIVE mode. Use a fresh LIVE DATABASE_PATH."
                    )

        now_iso = datetime.now(UTC).isoformat()
        await conn.execute(
            """
            INSERT INTO db_identity (id, broker, trading_mode, account_fingerprint, bound_at_utc)
            VALUES (1, ?, ?, ?, ?)
            """,
            (broker, mode.value, account_fingerprint, now_iso),
        )
        await conn.commit()

    async def claim_schedule_occurrence(
        self,
        schedule_id: str,
        bucket_epoch: int,
        run_id: str,
    ) -> bool:
        """Atomically claim one scheduled time-bucket occurrence before execution (P0-01)."""
        conn = self._require_conn()
        now_iso = datetime.now(UTC).isoformat()
        cur = await conn.execute(
            """
            INSERT OR IGNORE INTO schedule_claims (
                schedule_id, bucket_epoch, run_id, status, created_at_utc, updated_at_utc
            ) VALUES (?, ?, ?, 'claimed', ?, ?)
            """,
            (schedule_id, bucket_epoch, run_id, now_iso, now_iso),
        )
        await conn.commit()
        return cur.rowcount == 1

    async def complete_schedule_claim(
        self,
        schedule_id: str,
        bucket_epoch: int,
        *,
        status: str,
    ) -> None:
        conn = self._require_conn()
        now_iso = datetime.now(UTC).isoformat()
        await conn.execute(
            """
            UPDATE schedule_claims
            SET status = ?, updated_at_utc = ?
            WHERE schedule_id = ? AND bucket_epoch = ?
            """,
            (status, now_iso, schedule_id, bucket_epoch),
        )
        await conn.commit()

    async def has_unresolved_unknown_submit(self, symbol: Symbol) -> bool:
        """Return True if any unresolved UNKNOWN_SUBMIT order exists for `symbol` (P0-05)."""
        conn = self._require_conn()
        async with conn.execute(
            """
            SELECT 1 FROM orders
            WHERE symbol = ? AND status = ?
            LIMIT 1
            """,
            (symbol.canonical, OrderStatus.UNKNOWN_SUBMIT.value),
        ) as cur:
            return (await cur.fetchone()) is not None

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
        """Return the newest `limit` orders, plus every older order the operator must still settle."""
        conn = self._require_conn()
        async with conn.execute(
            """
            SELECT * FROM orders
            WHERE status = ? OR idempotency_key IN (
                SELECT idempotency_key FROM orders ORDER BY created_at_utc DESC LIMIT ?
            )
            ORDER BY created_at_utc DESC
            """,
            (OrderStatus.UNKNOWN_SUBMIT.value, limit),
        ) as cur:
            rows = await cur.fetchall()
        return [_row_to_order(r) for r in rows]

    async def list_orders_created_between(
        self, start_utc: datetime, end_utc: datetime
    ) -> list[OrderRecord]:
        conn = self._require_conn()
        async with conn.execute(
            "SELECT * FROM orders WHERE created_at_utc BETWEEN ? AND ?",
            (start_utc.astimezone(UTC).isoformat(), end_utc.astimezone(UTC).isoformat()),
        ) as cur:
            rows = await cur.fetchall()
        return [_row_to_order(r) for r in rows]

    async def list_reconcilable_orders(self, limit: int | None = None) -> list[OrderRecord]:
        """Return orders in non-terminal statuses eligible for broker fill reconciliation (P1-01)."""
        conn = self._require_conn()
        statuses = (
            OrderStatus.PENDING_SUBMIT.value,
            OrderStatus.SUBMITTED.value,
            OrderStatus.PARTIALLY_FILLED.value,
            OrderStatus.UNKNOWN_SUBMIT.value,
        )
        if limit is None:
            sql = """
                SELECT * FROM orders
                WHERE status IN (?, ?, ?, ?)
                ORDER BY created_at_utc DESC
            """
            params: tuple[object, ...] = statuses
        else:
            sql = """
                SELECT * FROM orders
                WHERE status IN (?, ?, ?, ?)
                ORDER BY created_at_utc DESC
                LIMIT ?
            """
            params = (*statuses, limit)
        async with conn.execute(sql, params) as cur:
            rows = await cur.fetchall()
        return [_row_to_order(r) for r in rows]

    async def list_open_orders_for_risk(self, limit: int | None = None) -> list[OrderRecord]:
        """Return ALL non-terminal orders whose unfilled exposure must be reserved by RiskManager (P1-01)."""
        return await self.list_reconcilable_orders(limit=limit)

    async def insert_order(self, record: OrderRecord) -> bool:
        """Insert a new OrderRecord. Returns False if idempotency_key already exists."""
        conn = self._require_conn()
        cur = await conn.execute(
            """
            INSERT OR IGNORE INTO orders (
                idempotency_key, strategy_id, run_id, symbol, side, quantity,
                order_kind, limit_price, reference_price, status, broker_order_id, filled_qty,
                avg_fill_price, rejection_reason, rationale, created_at_utc, updated_at_utc,
                submit_started_at_utc
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                str(record.reference_price) if record.reference_price is not None else None,
                record.status.value,
                record.broker_order_id,
                str(record.filled_qty),
                str(record.avg_fill_price) if record.avg_fill_price is not None else None,
                record.rejection_reason,
                record.rationale,
                record.created_at_utc.isoformat(),
                record.updated_at_utc.isoformat(),
                record.submit_started_at_utc.isoformat() if record.submit_started_at_utc else None,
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
        filled_qty: Decimal | None = None,
        avg_fill_price: Decimal | None = None,
        rejection_reason: str | None = None,
        only_if_non_terminal: bool = False,
    ) -> OrderRecord:
        conn = self._require_conn()
        now = datetime.now(UTC)
        if only_if_non_terminal:
            # CAS guard: never overwrite terminal states (FILLED/CANCELLED/REJECTED) from stale reconciliation (P1-02)
            await conn.execute(
                """
                UPDATE orders
                SET status = ?,
                    broker_order_id = COALESCE(?, broker_order_id),
                    filled_qty = COALESCE(?, filled_qty),
                    avg_fill_price = COALESCE(?, avg_fill_price),
                    rejection_reason = COALESCE(?, rejection_reason),
                    updated_at_utc = ?
                WHERE idempotency_key = ?
                  AND status NOT IN (?, ?, ?)
                """,
                (
                    status.value,
                    broker_order_id,
                    str(filled_qty) if filled_qty is not None else None,
                    str(avg_fill_price) if avg_fill_price is not None else None,
                    rejection_reason,
                    now.isoformat(),
                    idempotency_key,
                    OrderStatus.FILLED.value,
                    OrderStatus.CANCELLED.value,
                    OrderStatus.REJECTED.value,
                ),
            )
        else:
            await conn.execute(
                """
                UPDATE orders
                SET status = ?,
                    broker_order_id = COALESCE(?, broker_order_id),
                    filled_qty = COALESCE(?, filled_qty),
                    avg_fill_price = COALESCE(?, avg_fill_price),
                    rejection_reason = COALESCE(?, rejection_reason),
                    updated_at_utc = ?
                WHERE idempotency_key = ?
                """,
                (
                    status.value,
                    broker_order_id,
                    str(filled_qty) if filled_qty is not None else None,
                    str(avg_fill_price) if avg_fill_price is not None else None,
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
        expected_revision: int | None = None,
    ) -> int:
        conn = self._require_conn()
        now = datetime.now(UTC).isoformat()
        if expected_revision is not None:
            if expected_revision == 0:
                try:
                    await conn.execute(
                        """
                        INSERT INTO workflows (
                            id, name, schema_version, graph_json, revision, created_at_utc, updated_at_utc
                        ) VALUES (?, ?, ?, ?, 1, ?, ?)
                        """,
                        (workflow_id, name, schema_version, graph_json, now, now),
                    )
                    await conn.commit()
                    return 1
                except aiosqlite.IntegrityError as exc:
                    raise WorkflowRevisionConflictError(
                        f"Workflow {workflow_id!r} already exists."
                    ) from exc
            cur = await conn.execute(
                """
                UPDATE workflows
                SET name = ?,
                    schema_version = ?,
                    graph_json = ?,
                    revision = revision + 1,
                    updated_at_utc = ?
                WHERE id = ? AND revision = ?
                """,
                (name, schema_version, graph_json, now, workflow_id, expected_revision),
            )
            await conn.commit()
            if cur.rowcount == 0:
                raise WorkflowRevisionConflictError(
                    f"Workflow {workflow_id!r} changed since revision {expected_revision}."
                )
            return expected_revision + 1

        await conn.execute(
            """
            INSERT INTO workflows (
                id, name, schema_version, graph_json, revision, created_at_utc, updated_at_utc
            ) VALUES (?, ?, ?, ?, 1, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                name = excluded.name,
                schema_version = excluded.schema_version,
                graph_json = excluded.graph_json,
                revision = workflows.revision + 1,
                updated_at_utc = excluded.updated_at_utc
            """,
            (workflow_id, name, schema_version, graph_json, now, now),
        )
        await conn.commit()
        async with conn.execute(
            "SELECT revision FROM workflows WHERE id = ?", (workflow_id,)
        ) as cur:
            row = await cur.fetchone()
        return int(row["revision"]) if row is not None else 1

    async def get_workflow_record(self, workflow_id: str) -> tuple[str, int, str] | None:
        conn = self._require_conn()
        async with conn.execute(
            "SELECT graph_json, revision, updated_at_utc FROM workflows WHERE id = ?",
            (workflow_id,),
        ) as cur:
            row = await cur.fetchone()
        if row is None:
            return None
        return (str(row["graph_json"]), int(row["revision"]), str(row["updated_at_utc"]))

    async def get_workflow_created_at(self, workflow_id: str) -> datetime | None:
        conn = self._require_conn()
        async with conn.execute(
            "SELECT created_at_utc FROM workflows WHERE id = ?", (workflow_id,)
        ) as cur:
            row = await cur.fetchone()
        return datetime.fromisoformat(str(row["created_at_utc"])) if row is not None else None

    async def get_workflow_json(self, workflow_id: str) -> str | None:
        rec = await self.get_workflow_record(workflow_id)
        return rec[0] if rec is not None else None

    async def list_workflow_schedule_deps(self, workflow_id: str) -> list[dict[str, str | bool]]:
        conn = self._require_conn()
        async with conn.execute(
            """
            SELECT schedule_id, name, enabled, execution_policy
            FROM strategy_schedules
            WHERE workflow_id = ?
            ORDER BY created_at_utc ASC
            """,
            (workflow_id,),
        ) as cur:
            rows = await cur.fetchall()
        return [
            {
                "schedule_id": str(r["schedule_id"]),
                "name": str(r["name"]),
                "enabled": bool(r["enabled"]),
                "execution_policy": str(r["execution_policy"]),
            }
            for r in rows
        ]

    async def list_workflow_jsons(self, limit: int = 100) -> list[str]:
        conn = self._require_conn()
        async with conn.execute(
            "SELECT graph_json FROM workflows ORDER BY updated_at_utc DESC LIMIT ?",
            (limit,),
        ) as cur:
            rows = await cur.fetchall()
        return [str(r["graph_json"]) for r in rows]

    async def delete_workflow(
        self,
        workflow_id: str,
        *,
        allow_active_schedules: bool = False,
    ) -> bool:
        conn = self._require_conn()
        if not allow_active_schedules:
            deps = await self.list_workflow_schedule_deps(workflow_id)
            active = [str(d["schedule_id"]) for d in deps if bool(d["enabled"])]
            if active:
                raise WorkflowDependencyConflictError(
                    f"Cannot delete workflow {workflow_id!r} while enabled schedule(s) reference it: {', '.join(active)}. Pause or delete those schedules first.",
                    schedule_ids=active,
                )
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

    async def list_workflow_runs(
        self,
        *,
        workflow_id: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, str]]:
        conn = self._require_conn()
        if workflow_id is not None:
            query = """
                SELECT run_id, workflow_id, mode, as_of_utc, status, summary_json, created_at_utc
                FROM workflow_runs
                WHERE workflow_id = ?
                ORDER BY created_at_utc DESC
                LIMIT ?
            """
            params: tuple[object, ...] = (workflow_id, limit)
        else:
            query = """
                SELECT run_id, workflow_id, mode, as_of_utc, status, summary_json, created_at_utc
                FROM workflow_runs
                ORDER BY created_at_utc DESC
                LIMIT ?
            """
            params = (limit,)
        async with conn.execute(query, params) as cur:
            rows = await cur.fetchall()
        return [
            {
                "run_id": str(r["run_id"]),
                "workflow_id": str(r["workflow_id"]),
                "mode": str(r["mode"]),
                "as_of_utc": str(r["as_of_utc"]),
                "status": str(r["status"]),
                "summary_json": str(r["summary_json"]),
                "created_at_utc": str(r["created_at_utc"]),
            }
            for r in rows
        ]

    async def upsert_schedule(
        self,
        *,
        schedule_id: str,
        workflow_id: str,
        name: str,
        enabled: bool,
        interval_seconds: int,
        market_hours_only: bool,
        execution_policy: str,
    ) -> dict[str, object]:
        """Create or update a schedule.

        ``created_at_utc`` marks when the schedule was bound to its current workflow, so binding
        an existing ``schedule_id`` to a different workflow restarts it.
        """
        conn = self._require_conn()
        now = datetime.now(UTC).isoformat()
        await conn.execute(
            """
            INSERT INTO strategy_schedules (
                schedule_id, workflow_id, name, enabled, interval_seconds,
                market_hours_only, execution_policy, created_at_utc, updated_at_utc
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(schedule_id) DO UPDATE SET
                created_at_utc = CASE
                    WHEN strategy_schedules.workflow_id = excluded.workflow_id
                    THEN strategy_schedules.created_at_utc
                    ELSE excluded.created_at_utc
                END,
                workflow_id = excluded.workflow_id,
                name = excluded.name,
                enabled = excluded.enabled,
                interval_seconds = excluded.interval_seconds,
                market_hours_only = excluded.market_hours_only,
                execution_policy = excluded.execution_policy,
                updated_at_utc = excluded.updated_at_utc
            """,
            (
                schedule_id,
                workflow_id,
                name,
                1 if enabled else 0,
                interval_seconds,
                1 if market_hours_only else 0,
                execution_policy,
                now,
                now,
            ),
        )
        await conn.commit()
        saved = await self.get_schedule(schedule_id)
        if saved is None:
            raise RuntimeError(f"Failed to read back schedule {schedule_id!r}")
        return saved

    async def get_schedule(self, schedule_id: str) -> dict[str, object] | None:
        conn = self._require_conn()
        async with conn.execute(
            "SELECT * FROM strategy_schedules WHERE schedule_id = ?",
            (schedule_id,),
        ) as cur:
            row = await cur.fetchone()
        return _row_to_schedule_dict(row) if row is not None else None

    async def list_schedules(self, limit: int = 100) -> list[dict[str, object]]:
        conn = self._require_conn()
        async with conn.execute(
            "SELECT * FROM strategy_schedules ORDER BY updated_at_utc DESC LIMIT ?",
            (limit,),
        ) as cur:
            rows = await cur.fetchall()
        return [_row_to_schedule_dict(r) for r in rows]

    async def list_enabled_schedules(self) -> list[dict[str, object]]:
        """Return ALL enabled schedules without starvation behind disabled rows (P1-08)."""
        conn = self._require_conn()
        async with conn.execute(
            "SELECT * FROM strategy_schedules WHERE enabled = 1 ORDER BY updated_at_utc DESC"
        ) as cur:
            rows = await cur.fetchall()
        return [_row_to_schedule_dict(r) for r in rows]

    async def set_schedule_enabled(
        self, schedule_id: str, enabled: bool
    ) -> dict[str, object]:
        conn = self._require_conn()
        now = datetime.now(UTC).isoformat()
        cur = await conn.execute(
            """
            UPDATE strategy_schedules
            SET enabled = ?, updated_at_utc = ?
            WHERE schedule_id = ?
            """,
            (1 if enabled else 0, now, schedule_id),
        )
        await conn.commit()
        if cur.rowcount == 0:
            raise KeyError(f"Schedule not found: {schedule_id!r}")
        updated = await self.get_schedule(schedule_id)
        if updated is None:
            raise KeyError(f"Schedule not found: {schedule_id!r}")
        return updated

    async def record_schedule_run(
        self,
        schedule_id: str,
        *,
        run_at_utc: datetime,
        status: str,
        error: str | None = None,
    ) -> None:
        conn = self._require_conn()
        now = datetime.now(UTC).isoformat()
        await conn.execute(
            """
            UPDATE strategy_schedules
            SET last_run_at_utc = ?, last_status = ?, last_error = ?, updated_at_utc = ?
            WHERE schedule_id = ?
            """,
            (run_at_utc.astimezone(UTC).isoformat(), status, error, now, schedule_id),
        )
        await conn.commit()

    async def delete_schedule(self, schedule_id: str) -> bool:
        conn = self._require_conn()
        cur = await conn.execute(
            "DELETE FROM strategy_schedules WHERE schedule_id = ?",
            (schedule_id,),
        )
        await conn.commit()
        return cur.rowcount > 0

    async def upsert_market_bar(
        self,
        *,
        symbol: Symbol,
        timestamp_utc: datetime,
        open_price: Decimal,
        high_price: Decimal,
        low_price: Decimal,
        close_price: Decimal,
        volume: int,
    ) -> None:
        conn = self._require_conn()
        await conn.execute(
            """
            INSERT INTO market_bars (
                symbol, timestamp_utc, open, high, low, close, volume
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(symbol, timestamp_utc) DO UPDATE SET
                open = excluded.open,
                high = excluded.high,
                low = excluded.low,
                close = excluded.close,
                volume = excluded.volume
            """,
            (
                symbol.canonical,
                timestamp_utc.astimezone(UTC).isoformat(),
                str(open_price),
                str(high_price),
                str(low_price),
                str(close_price),
                volume,
            ),
        )
        await conn.commit()

    async def list_market_bars(
        self,
        symbol: Symbol,
        *,
        as_of_utc: datetime,
        limit: int,
    ) -> list[dict[str, str | int]]:
        conn = self._require_conn()
        cutoff = as_of_utc.astimezone(UTC).isoformat()
        async with conn.execute(
            """
            SELECT symbol, timestamp_utc, open, high, low, close, volume
            FROM market_bars
            WHERE symbol = ? AND timestamp_utc <= ?
            ORDER BY timestamp_utc DESC
            LIMIT ?
            """,
            (symbol.canonical, cutoff, limit),
        ) as cur:
            rows = await cur.fetchall()
        ordered = list(rows)[::-1]
        return [
            {
                "symbol": str(r["symbol"]),
                "timestamp_utc": str(r["timestamp_utc"]),
                "open": str(r["open"]),
                "high": str(r["high"]),
                "low": str(r["low"]),
                "close": str(r["close"]),
                "volume": int(r["volume"]),
            }
            for r in ordered
        ]

    async def upsert_daily_bars(
        self,
        bars: list[tuple[Symbol, str, datetime, Decimal, Decimal, Decimal, Decimal, int]],
        *,
        fetched_at_utc: datetime | None = None,
    ) -> None:
        if not bars:
            return
        conn = self._require_conn()
        fetched_iso = (fetched_at_utc or datetime.now(UTC)).astimezone(UTC).isoformat()
        await conn.executemany(
            """
            INSERT INTO daily_bars (
                symbol, trading_date, timestamp_utc, open, high, low, close, volume, fetched_at_utc
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(symbol, trading_date) DO UPDATE SET
                timestamp_utc = excluded.timestamp_utc,
                open = excluded.open,
                high = excluded.high,
                low = excluded.low,
                close = excluded.close,
                volume = excluded.volume,
                fetched_at_utc = excluded.fetched_at_utc
            """,
            [
                (
                    sym.canonical,
                    trading_date,
                    ts.astimezone(UTC).isoformat(),
                    str(open_p),
                    str(high_p),
                    str(low_p),
                    str(close_p),
                    vol,
                    fetched_iso,
                )
                for sym, trading_date, ts, open_p, high_p, low_p, close_p, vol in bars
            ],
        )
        await conn.commit()

    async def list_daily_bars(
        self,
        symbol: Symbol,
        *,
        as_of_utc: datetime,
        limit: int,
    ) -> list[dict[str, str | int]]:
        conn = self._require_conn()
        cutoff = as_of_utc.astimezone(UTC).isoformat()
        async with conn.execute(
            """
            SELECT symbol, trading_date, timestamp_utc, open, high, low, close, volume
            FROM daily_bars
            WHERE symbol = ? AND timestamp_utc <= ?
            ORDER BY trading_date DESC
            LIMIT ?
            """,
            (symbol.canonical, cutoff, limit),
        ) as cur:
            rows = await cur.fetchall()
        ordered = list(rows)[::-1]
        return [
            {
                "symbol": str(r["symbol"]),
                "trading_date": str(r["trading_date"]),
                "timestamp_utc": str(r["timestamp_utc"]),
                "open": str(r["open"]),
                "high": str(r["high"]),
                "low": str(r["low"]),
                "close": str(r["close"]),
                "volume": int(r["volume"]),
            }
            for r in ordered
        ]

    async def get_daily_bars_fetched_at(self, symbol: Symbol) -> datetime | None:
        conn = self._require_conn()
        async with conn.execute(
            "SELECT MAX(fetched_at_utc) AS latest FROM daily_bars WHERE symbol = ?",
            (symbol.canonical,),
        ) as cur:
            row = await cur.fetchone()
        if row is None or row["latest"] is None:
            return None
        return datetime.fromisoformat(str(row["latest"]))

    async def insert_pending_approval(self, approval: PendingApproval) -> bool:
        """Persist a new pending approval proposal. Returns False on duplicate approval_id."""
        conn = self._require_conn()
        cur = await conn.execute(
            """
            INSERT OR IGNORE INTO pending_approvals (
                approval_id, schedule_id, schedule_name, workflow_id, intent_json,
                status, decision_reason, order_idempotency_key,
                created_at_utc, expires_at_utc, decided_at_utc
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                approval.approval_id,
                approval.schedule_id,
                approval.schedule_name,
                approval.workflow_id,
                approval.intent.model_dump_json(),
                approval.status.value,
                approval.decision_reason,
                approval.order_idempotency_key,
                approval.created_at_utc.astimezone(UTC).isoformat(),
                approval.expires_at_utc.astimezone(UTC).isoformat(),
                (
                    approval.decided_at_utc.astimezone(UTC).isoformat()
                    if approval.decided_at_utc is not None
                    else None
                ),
            ),
        )
        await conn.commit()
        return cur.rowcount == 1

    async def get_pending_approval(self, approval_id: str) -> PendingApproval | None:
        conn = self._require_conn()
        async with conn.execute(
            "SELECT * FROM pending_approvals WHERE approval_id = ?",
            (approval_id,),
        ) as cur:
            row = await cur.fetchone()
        return _row_to_pending_approval(row) if row is not None else None

    async def list_pending_approvals(
        self,
        *,
        status: ApprovalStatus | None = None,
        limit: int = 50,
    ) -> list[PendingApproval]:
        conn = self._require_conn()
        if status is not None:
            query = """
                SELECT * FROM pending_approvals
                WHERE status = ?
                ORDER BY created_at_utc DESC
                LIMIT ?
            """
            params: tuple[object, ...] = (status.value, limit)
        else:
            query = """
                SELECT * FROM pending_approvals
                ORDER BY created_at_utc DESC
                LIMIT ?
            """
            params = (limit,)
        async with conn.execute(query, params) as cur:
            rows = await cur.fetchall()
        return [_row_to_pending_approval(r) for r in rows]

    async def decide_pending_approval(
        self,
        approval_id: str,
        *,
        status: ApprovalStatus,
        decision_reason: str = "",
        order_idempotency_key: str | None = None,
        decided_at_utc: datetime | None = None,
    ) -> PendingApproval | None:
        """Atomically transition a PENDING approval to a terminal decision; returns None if already decided."""
        conn = self._require_conn()
        decided_iso = (decided_at_utc or datetime.now(UTC)).astimezone(UTC).isoformat()
        cur = await conn.execute(
            """
            UPDATE pending_approvals
            SET status = ?,
                decision_reason = ?,
                order_idempotency_key = COALESCE(?, order_idempotency_key),
                decided_at_utc = ?
            WHERE approval_id = ? AND status = ?
            """,
            (
                status.value,
                decision_reason,
                order_idempotency_key,
                decided_iso,
                approval_id,
                ApprovalStatus.PENDING.value,
            ),
        )
        await conn.commit()
        if cur.rowcount == 0:
            return None
        return await self.get_pending_approval(approval_id)

    async def expire_stale_approvals(self, now_utc: datetime) -> int:
        conn = self._require_conn()
        now_iso = now_utc.astimezone(UTC).isoformat()
        cur = await conn.execute(
            """
            UPDATE pending_approvals
            SET status = ?,
                decision_reason = 'expired',
                decided_at_utc = ?
            WHERE status = ? AND expires_at_utc <= ?
            """,
            (
                ApprovalStatus.EXPIRED.value,
                now_iso,
                ApprovalStatus.PENDING.value,
                now_iso,
            ),
        )
        await conn.commit()
        return cur.rowcount

    # ------------------------------------------------------------------
    # Equity High-Water Marks & Position Watermarks (P0 risk persistence)
    # ------------------------------------------------------------------

    async def get_equity_hwm(
        self, *, mode: TradingMode, currency: Currency
    ) -> dict[str, str] | None:
        conn = self._require_conn()
        async with conn.execute(
            """
            SELECT mode, currency, trading_date, opening_equity, peak_equity,
                   last_equity, updated_at_utc
            FROM equity_high_water_marks
            WHERE mode = ? AND currency = ?
            """,
            (mode.value, currency.value),
        ) as cur:
            row = await cur.fetchone()
        if row is None:
            return None
        return {
            "mode": str(row["mode"]),
            "currency": str(row["currency"]),
            "trading_date": str(row["trading_date"]),
            "opening_equity": str(row["opening_equity"]),
            "peak_equity": str(row["peak_equity"]),
            "last_equity": str(row["last_equity"]),
            "updated_at_utc": str(row["updated_at_utc"]),
        }

    async def hydrate_equity_hwm(
        self,
        *,
        mode: TradingMode,
        currency: Currency,
        trading_date: str,
        candidate_peak: Decimal,
        current_equity: Decimal,
        updated_at_utc: datetime,
    ) -> tuple[Decimal, Decimal]:
        """Atomically read, monotonically raise peak_equity, and persist equity HWM (P1-07)."""
        async with self.transaction() as conn:
            async with conn.execute(
                """
                SELECT trading_date, opening_equity, peak_equity
                FROM equity_high_water_marks
                WHERE mode = ? AND currency = ?
                """,
                (mode.value, currency.value),
            ) as cur:
                row = await cur.fetchone()

            if row is None:
                opening = current_equity
                peak = max(candidate_peak, current_equity)
            else:
                if str(row["trading_date"]) != trading_date:
                    opening = current_equity
                else:
                    opening = Decimal(str(row["opening_equity"]))
                peak = max(Decimal(str(row["peak_equity"])), candidate_peak, current_equity)

            await conn.execute(
                """
                INSERT INTO equity_high_water_marks (
                    mode, currency, trading_date, opening_equity, peak_equity,
                    last_equity, updated_at_utc
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(mode, currency) DO UPDATE SET
                    trading_date = excluded.trading_date,
                    opening_equity = excluded.opening_equity,
                    peak_equity = excluded.peak_equity,
                    last_equity = excluded.last_equity,
                    updated_at_utc = excluded.updated_at_utc
                """,
                (
                    mode.value,
                    currency.value,
                    trading_date,
                    str(opening),
                    str(peak),
                    str(current_equity),
                    updated_at_utc.astimezone(UTC).isoformat(),
                ),
            )
            return opening, peak

    async def upsert_equity_hwm(
        self,
        *,
        mode: TradingMode,
        currency: Currency,
        trading_date: str,
        opening_equity: Decimal,
        peak_equity: Decimal,
        last_equity: Decimal,
        updated_at_utc: datetime,
    ) -> None:
        conn = self._require_conn()
        await conn.execute(
            """
            INSERT INTO equity_high_water_marks (
                mode, currency, trading_date, opening_equity, peak_equity,
                last_equity, updated_at_utc
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(mode, currency) DO UPDATE SET
                trading_date = excluded.trading_date,
                opening_equity = excluded.opening_equity,
                peak_equity = excluded.peak_equity,
                last_equity = excluded.last_equity,
                updated_at_utc = excluded.updated_at_utc
            """,
            (
                mode.value,
                currency.value,
                trading_date,
                str(opening_equity),
                str(peak_equity),
                str(last_equity),
                updated_at_utc.astimezone(UTC).isoformat(),
            ),
        )
        await conn.commit()

    async def get_position_watermark(
        self, *, mode: TradingMode, symbol: Symbol
    ) -> Decimal | None:
        conn = self._require_conn()
        async with conn.execute(
            """
            SELECT high_watermark FROM position_watermarks
            WHERE mode = ? AND symbol = ?
            """,
            (mode.value, symbol.canonical),
        ) as cur:
            row = await cur.fetchone()
        return Decimal(str(row["high_watermark"])) if row is not None else None

    async def upsert_position_watermark(
        self,
        *,
        mode: TradingMode,
        symbol: Symbol,
        high_watermark: Decimal,
        updated_at_utc: datetime,
    ) -> None:
        conn = self._require_conn()
        await conn.execute(
            """
            INSERT INTO position_watermarks (mode, symbol, high_watermark, updated_at_utc)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(mode, symbol) DO UPDATE SET
                high_watermark = excluded.high_watermark,
                updated_at_utc = excluded.updated_at_utc
            """,
            (
                mode.value,
                symbol.canonical,
                str(high_watermark),
                updated_at_utc.astimezone(UTC).isoformat(),
            ),
        )
        await conn.commit()

    async def delete_position_watermark(self, *, mode: TradingMode, symbol: Symbol) -> None:
        conn = self._require_conn()
        await conn.execute(
            "DELETE FROM position_watermarks WHERE mode = ? AND symbol = ?",
            (mode.value, symbol.canonical),
        )
        await conn.commit()

    # ------------------------------------------------------------------
    # Canonical EvidenceSnapshots, DecisionReceipts & Interventions
    # ------------------------------------------------------------------

    async def save_evidence_snapshot(self, snapshot: EvidenceSnapshot) -> None:
        conn = self._require_conn()
        await conn.execute(
            """
            INSERT OR IGNORE INTO evidence_snapshots (
                evidence_hash, schema_version, source_kind, symbol, latest_bar_date,
                is_stale, payload_json, created_at_utc
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                snapshot.evidence_hash,
                snapshot.schema_version,
                snapshot.source_kind,
                snapshot.symbol.canonical if snapshot.symbol is not None else None,
                snapshot.latest_bar_date,
                1 if snapshot.is_stale else 0,
                snapshot.model_dump_json(),
                datetime.now(UTC).isoformat(),
            ),
        )
        await conn.commit()

    async def get_evidence_snapshot(self, evidence_hash: str) -> EvidenceSnapshot | None:
        conn = self._require_conn()
        async with conn.execute(
            "SELECT payload_json FROM evidence_snapshots WHERE evidence_hash = ?",
            (evidence_hash,),
        ) as cur:
            row = await cur.fetchone()
        if row is None:
            return None
        return EvidenceSnapshot.model_validate_json(str(row["payload_json"]))

    async def save_receipt_with_coalescing(
        self,
        receipt: DecisionReceipt,
        *,
        evidence: EvidenceSnapshot | None = None,
    ) -> DecisionReceipt:
        """Persist a DecisionReceipt, coalescing identical consecutive HOLD/MARKET_CLOSED ticks."""
        conn = self._require_conn()
        if evidence is not None:
            await self.save_evidence_snapshot(evidence)

        coalescable = {
            DecisionOutcome.HOLD_NO_SIGNAL,
            DecisionOutcome.HOLD_POSITION_UNCHANGED,
            DecisionOutcome.SKIPPED_MARKET_CLOSED,
        }
        if receipt.outcome in coalescable and receipt.schedule_id is not None:
            sym_val = receipt.symbol.canonical if receipt.symbol is not None else None
            async with conn.execute(
                """
                SELECT * FROM decision_receipts
                WHERE schedule_id = ?
                  AND COALESCE(workflow_id, '') = COALESCE(?, '')
                  AND COALESCE(symbol, '') = COALESCE(?, '')
                ORDER BY decided_at_utc DESC
                LIMIT 1
                """,
                (receipt.schedule_id, receipt.workflow_id, sym_val),
            ) as cur:
                prev = await cur.fetchone()
            if (
                prev is not None
                and str(prev["outcome"]) == receipt.outcome.value
                and str(prev["primary_reason_code"]) == receipt.primary_reason_code.value
                and (prev["evidence_hash"] or None) == receipt.evidence_hash
                and str(prev["decided_at_utc"])[:10] == receipt.decided_at_utc.isoformat()[:10]
            ):
                new_count = int(prev["repeat_count"]) + 1
                obs_iso = receipt.last_observed_at_utc.isoformat()
                await conn.execute(
                    """
                    UPDATE decision_receipts
                    SET repeat_count = ?, last_observed_at_utc = ?
                    WHERE receipt_id = ?
                    """,
                    (new_count, obs_iso, str(prev["receipt_id"])),
                )
                await conn.commit()
                updated = await self.get_receipt(str(prev["receipt_id"]))
                assert updated is not None
                return updated

        await conn.execute(
            """
            INSERT OR REPLACE INTO decision_receipts (
                receipt_id, schema_version, run_id, schedule_id, workflow_id,
                order_idempotency_key, approval_id, mode, channel, execution_policy,
                symbol, side, quantity, reference_price, outcome, primary_reason_code,
                reason_params_json, evidence_hash, repeat_count, decided_at_utc,
                last_observed_at_utc, tags_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                receipt.receipt_id,
                receipt.schema_version,
                receipt.run_id,
                receipt.schedule_id,
                receipt.workflow_id,
                receipt.order_idempotency_key,
                receipt.approval_id,
                receipt.mode.value,
                receipt.channel.value,
                receipt.execution_policy.value if receipt.execution_policy is not None else None,
                receipt.symbol.canonical if receipt.symbol is not None else None,
                receipt.side.value if receipt.side is not None else None,
                str(receipt.quantity) if receipt.quantity is not None else None,
                str(receipt.reference_price) if receipt.reference_price is not None else None,
                receipt.outcome.value,
                receipt.primary_reason_code.value,
                json.dumps(receipt.reason_params, sort_keys=True),
                receipt.evidence_hash,
                receipt.repeat_count,
                receipt.decided_at_utc.isoformat(),
                receipt.last_observed_at_utc.isoformat(),
                json.dumps(list(receipt.tags)),
            ),
        )
        await conn.commit()
        return receipt

    async def get_receipt(self, receipt_id: str) -> DecisionReceipt | None:
        conn = self._require_conn()
        async with conn.execute(
            "SELECT * FROM decision_receipts WHERE receipt_id = ?", (receipt_id,)
        ) as cur:
            row = await cur.fetchone()
        return _row_to_receipt(row) if row is not None else None

    async def list_receipts(
        self,
        *,
        schedule_id: str | None = None,
        workflow_id: str | None = None,
        symbol: str | None = None,
        order_idempotency_key: str | None = None,
        outcomes: tuple[DecisionOutcome, ...] | None = None,
        since_utc: datetime | None = None,
        limit: int = 50,
    ) -> list[DecisionReceipt]:
        conn = self._require_conn()
        clauses: list[str] = []
        params: list[object] = []
        if schedule_id is not None:
            clauses.append("schedule_id = ?")
            params.append(schedule_id)
        if workflow_id is not None:
            clauses.append("workflow_id = ?")
            params.append(workflow_id)
        if symbol is not None:
            clauses.append("symbol = ?")
            params.append(symbol)
        if order_idempotency_key is not None:
            clauses.append("order_idempotency_key = ?")
            params.append(order_idempotency_key)
        if outcomes:
            placeholders = ", ".join("?" for _ in outcomes)
            clauses.append(f"outcome IN ({placeholders})")
            params.extend(o.value for o in outcomes)
        if since_utc is not None:
            clauses.append("decided_at_utc >= ?")
            params.append(since_utc.astimezone(UTC).isoformat())
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(limit)
        async with conn.execute(
            f"""
            SELECT * FROM decision_receipts
            {where_sql}
            ORDER BY decided_at_utc DESC
            LIMIT ?
            """,
            params,
        ) as cur:
            rows = await cur.fetchall()
        return [_row_to_receipt(r) for r in rows]

    async def update_receipt_for_order(
        self,
        order_idempotency_key: str,
        *,
        outcome: DecisionOutcome,
        reason_params_update: dict[str, str] | None = None,
        observed_at_utc: datetime | None = None,
    ) -> None:
        conn = self._require_conn()
        async with conn.execute(
            "SELECT receipt_id, reason_params_json FROM decision_receipts WHERE order_idempotency_key = ?",
            (order_idempotency_key,),
        ) as cur:
            rows = await cur.fetchall()
        if not rows:
            return
        obs = (observed_at_utc or datetime.now(UTC)).astimezone(UTC).isoformat()
        for r in rows:
            params_dict: dict[str, str] = json.loads(str(r["reason_params_json"]))
            if reason_params_update:
                params_dict.update(reason_params_update)
            await conn.execute(
                """
                UPDATE decision_receipts
                SET outcome = ?, reason_params_json = ?, last_observed_at_utc = ?
                WHERE receipt_id = ?
                """,
                (outcome.value, json.dumps(params_dict, sort_keys=True), obs, str(r["receipt_id"])),
            )
        await conn.commit()

    async def record_intervention(self, event: InterventionEvent) -> None:
        conn = self._require_conn()
        await conn.execute(
            """
            INSERT OR IGNORE INTO intervention_events (
                event_id, schedule_id, workflow_id, symbol, kind,
                linked_receipt_id, order_idempotency_key, approval_id,
                reason, occurred_at_utc
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                event.event_id,
                event.schedule_id,
                event.workflow_id,
                event.symbol.canonical if event.symbol is not None else None,
                event.kind,
                event.linked_receipt_id,
                event.order_idempotency_key,
                event.approval_id,
                event.reason,
                event.occurred_at_utc.isoformat(),
            ),
        )
        await conn.commit()

    async def list_interventions(
        self,
        *,
        schedule_id: str | None = None,
        workflow_id: str | None = None,
        since_utc: datetime | None = None,
        limit: int = 200,
    ) -> list[InterventionEvent]:
        conn = self._require_conn()
        clauses: list[str] = []
        params: list[object] = []
        if schedule_id is not None:
            clauses.append("schedule_id = ?")
            params.append(schedule_id)
        if workflow_id is not None:
            clauses.append("workflow_id = ?")
            params.append(workflow_id)
        if since_utc is not None:
            clauses.append("occurred_at_utc >= ?")
            params.append(since_utc.astimezone(UTC).isoformat())
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(limit)
        async with conn.execute(
            f"""
            SELECT * FROM intervention_events
            {where_sql}
            ORDER BY occurred_at_utc DESC
            LIMIT ?
            """,
            params,
        ) as cur:
            rows = await cur.fetchall()
        return [_row_to_intervention(r) for r in rows]

    async def prune_receipts(
        self,
        *,
        now_utc: datetime | None = None,
        retention_days: int = 90,
    ) -> int:
        """Delete expired receipts not linked to open orders and GC unreferenced evidence."""
        conn = self._require_conn()
        cutoff = (
            (now_utc or datetime.now(UTC)).astimezone(UTC) - timedelta(days=retention_days)
        ).isoformat()
        cur = await conn.execute(
            """
            DELETE FROM decision_receipts
            WHERE decided_at_utc < ?
              AND (
                  order_idempotency_key IS NULL
                  OR order_idempotency_key NOT IN (
                      SELECT idempotency_key FROM orders
                      WHERE status IN (?, ?, ?, ?)
                  )
              )
            """,
            (
                cutoff,
                OrderStatus.PENDING_SUBMIT.value,
                OrderStatus.SUBMITTED.value,
                OrderStatus.PARTIALLY_FILLED.value,
                OrderStatus.UNKNOWN_SUBMIT.value,
            ),
        )
        deleted = cur.rowcount
        await conn.execute(
            """
            DELETE FROM evidence_snapshots
            WHERE evidence_hash NOT IN (
                SELECT DISTINCT evidence_hash FROM decision_receipts
                WHERE evidence_hash IS NOT NULL
            )
            AND source_kind = 'workflow_run'
            AND created_at_utc < ?
            """,
            (cutoff,),
        )
        await conn.commit()
        return deleted

    async def ping(self) -> bool:
        """Verify SQLite connection health for /health/ready (P1-12)."""
        try:
            conn = self._require_conn()
            async with conn.execute("SELECT 1") as cur:
                row = await cur.fetchone()
            return row is not None and int(row[0]) == 1
        except Exception:
            return False

    async def enqueue_alert_outbox(
        self,
        event: AlertEvent,
        *,
        max_attempts: int = 5,
        next_retry_at_utc: datetime,
        last_error: str = "",
    ) -> int:
        """Persist a failed alert for exponential-backoff retry (P1-13)."""
        now_iso = datetime.now(UTC).isoformat()
        async with self.transaction() as conn:
            cur = await conn.execute(
                """
                INSERT INTO alert_outbox (
                    kind, severity, title, message, details_json, occurred_at_utc,
                    attempts, max_attempts, next_retry_at_utc, last_error, status, created_at_utc
                ) VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?, ?, 'pending', ?)
                """,
                (
                    event.kind,
                    event.severity.value,
                    event.title,
                    event.message,
                    json.dumps(event.details, ensure_ascii=False),
                    event.occurred_at_utc.astimezone(UTC).isoformat(),
                    max_attempts,
                    next_retry_at_utc.astimezone(UTC).isoformat(),
                    last_error,
                    now_iso,
                ),
            )
            return int(cur.lastrowid or 0)

    async def list_due_alert_outbox(
        self, *, now_utc: datetime, limit: int = 20
    ) -> list[tuple[int, AlertEvent, int, int]]:
        """Fetch pending outbox alerts whose retry time has arrived (P1-13)."""
        from app.notifications.base import AlertEvent, AlertSeverity

        conn = self._require_conn()
        async with conn.execute(
            """
            SELECT id, kind, severity, title, message, details_json, occurred_at_utc,
                   attempts, max_attempts
            FROM alert_outbox
            WHERE status = 'pending' AND next_retry_at_utc <= ?
            ORDER BY id ASC
            LIMIT ?
            """,
            (now_utc.astimezone(UTC).isoformat(), limit),
        ) as cur:
            rows = await cur.fetchall()
        out: list[tuple[int, AlertEvent, int, int]] = []
        for r in rows:
            raw_details = json.loads(str(r["details_json"]))
            details = (
                {str(k): str(v) for k, v in raw_details.items()}
                if isinstance(raw_details, dict)
                else {}
            )
            ev = AlertEvent(
                kind=str(r["kind"]),
                severity=AlertSeverity(str(r["severity"])),
                title=str(r["title"]),
                message=str(r["message"]),
                details=details,
                occurred_at_utc=datetime.fromisoformat(str(r["occurred_at_utc"])),
            )
            out.append((int(r["id"]), ev, int(r["attempts"]), int(r["max_attempts"])))
        return out

    async def mark_alert_outbox_delivered(
        self, row_id: int, *, delivered_at_utc: datetime
    ) -> None:
        async with self.transaction() as conn:
            await conn.execute(
                """
                UPDATE alert_outbox
                SET status = 'delivered', delivered_at_utc = ?
                WHERE id = ?
                """,
                (delivered_at_utc.astimezone(UTC).isoformat(), row_id),
            )

    async def mark_alert_outbox_retry(
        self,
        row_id: int,
        *,
        attempts: int,
        next_retry_at_utc: datetime,
        last_error: str,
        exhausted: bool,
    ) -> None:
        status = "dead_letter" if exhausted else "pending"
        async with self.transaction() as conn:
            await conn.execute(
                """
                UPDATE alert_outbox
                SET attempts = ?, next_retry_at_utc = ?, last_error = ?, status = ?
                WHERE id = ?
                """,
                (
                    attempts,
                    next_retry_at_utc.astimezone(UTC).isoformat(),
                    last_error,
                    status,
                    row_id,
                ),
            )

    async def prune_operational_history(
        self,
        *,
        now_utc: datetime | None = None,
        retention_days: int = 30,
    ) -> dict[str, int]:
        """Bound disk growth for high-frequency operational logs while preserving order audit rows (P1-15)."""
        cutoff = (
            (now_utc or datetime.now(UTC)).astimezone(UTC) - timedelta(days=retention_days)
        ).isoformat()
        async with self.transaction() as conn:
            c1 = await conn.execute(
                "DELETE FROM workflow_runs WHERE created_at_utc < ?", (cutoff,)
            )
            c2 = await conn.execute(
                "DELETE FROM schedule_claims WHERE created_at_utc < ?", (cutoff,)
            )
            c3 = await conn.execute(
                "DELETE FROM alert_outbox WHERE status IN ('delivered', 'dead_letter') AND created_at_utc < ?",
                (cutoff,),
            )
            return {
                "workflow_runs": max(0, c1.rowcount),
                "schedule_claims": max(0, c2.rowcount),
                "alert_outbox": max(0, c3.rowcount),
            }

    # --- A2UI Copilot Thread Persistence ---

    async def upsert_copilot_thread(
        self,
        thread_id: str,
        *,
        title: str,
        page: str = "/",
        model: str | None = None,
    ) -> None:
        """Create a Copilot thread if missing, or bump its `updated_at_utc` and optional model."""
        conn = self._require_conn()
        now_iso = datetime.now(UTC).isoformat()
        clean_title = " ".join(title.split())[:64] or "새 대화"
        await conn.execute(
            """
            INSERT INTO copilot_threads (thread_id, title, model, page, created_at_utc, updated_at_utc)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(thread_id) DO UPDATE SET
                model = COALESCE(excluded.model, copilot_threads.model),
                page = excluded.page,
                updated_at_utc = excluded.updated_at_utc
            """,
            (thread_id, clean_title, model, page, now_iso, now_iso),
        )
        await conn.commit()

    async def append_copilot_message(
        self,
        *,
        thread_id: str,
        message_id: str,
        role: Literal["user", "assistant"],
        text: str,
        intent: str | None = None,
        model_used: str | None = None,
        surfaces_json: str = "[]",
        suggestions_json: str = "[]",
        tool_calls_json: str = "[]",
        skills_used_json: str = "[]",
        order_draft_json: str | None = None,
        proposal_id: str | None = None,
    ) -> None:
        """Append a single Copilot message to `thread_id` in strict monotonic `seq` order."""
        conn = self._require_conn()
        now_iso = datetime.now(UTC).isoformat()
        async with conn.execute(
            "SELECT COALESCE(MAX(seq), 0) AS max_seq FROM copilot_messages WHERE thread_id = ?",
            (thread_id,),
        ) as cur:
            row = await cur.fetchone()
            next_seq = int(row["max_seq"]) + 1 if row is not None else 1
        await conn.execute(
            """
            INSERT OR REPLACE INTO copilot_messages (
                message_id, thread_id, seq, role, text, intent, model_used,
                surfaces_json, suggestions_json, tool_calls_json, skills_used_json,
                order_draft_json, proposal_id, created_at_utc
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                message_id,
                thread_id,
                next_seq,
                role,
                text,
                intent,
                model_used,
                surfaces_json,
                suggestions_json,
                tool_calls_json,
                skills_used_json,
                order_draft_json,
                proposal_id,
                now_iso,
            ),
        )
        await conn.execute(
            "UPDATE copilot_threads SET updated_at_utc = ? WHERE thread_id = ?",
            (now_iso, thread_id),
        )
        await conn.commit()

    async def list_copilot_threads(self, *, limit: int = 30) -> list[dict[str, object]]:
        """List recent Copilot threads ordered newest-first with message count and preview."""
        conn = self._require_conn()
        capped = max(1, min(limit, 100))
        async with conn.execute(
            """
            SELECT
                t.thread_id,
                t.title,
                t.model,
                t.page,
                t.created_at_utc,
                t.updated_at_utc,
                COUNT(m.message_id) AS message_count,
                (
                    SELECT m2.text
                    FROM copilot_messages m2
                    WHERE m2.thread_id = t.thread_id
                    ORDER BY m2.seq DESC
                    LIMIT 1
                ) AS last_preview
            FROM copilot_threads t
            LEFT JOIN copilot_messages m ON m.thread_id = t.thread_id
            GROUP BY t.thread_id
            ORDER BY t.updated_at_utc DESC
            LIMIT ?
            """,
            (capped,),
        ) as cur:
            rows = await cur.fetchall()
        results: list[dict[str, object]] = []
        for r in rows:
            preview_raw = str(r["last_preview"] or "").replace("\n", " ").strip()
            results.append(
                {
                    "thread_id": str(r["thread_id"]),
                    "title": str(r["title"]),
                    "model": str(r["model"]) if r["model"] is not None else None,
                    "page": str(r["page"]),
                    "message_count": int(r["message_count"]),
                    "last_message_preview": preview_raw[:120],
                    "created_at_utc": str(r["created_at_utc"]),
                    "updated_at_utc": str(r["updated_at_utc"]),
                }
            )
        return results

    async def get_copilot_thread(self, thread_id: str) -> dict[str, object] | None:
        """Load a Copilot thread with all ordered messages, or None if not found."""
        conn = self._require_conn()
        async with conn.execute(
            """
            SELECT thread_id, title, model, page, created_at_utc, updated_at_utc
            FROM copilot_threads
            WHERE thread_id = ?
            """,
            (thread_id,),
        ) as cur:
            t_row = await cur.fetchone()
        if t_row is None:
            return None

        async with conn.execute(
            """
            SELECT message_id, seq, role, text, intent, model_used,
                   surfaces_json, suggestions_json, tool_calls_json, skills_used_json,
                   order_draft_json, proposal_id, created_at_utc
            FROM copilot_messages
            WHERE thread_id = ?
            ORDER BY seq ASC
            """,
            (thread_id,),
        ) as cur:
            m_rows = await cur.fetchall()

        messages: list[dict[str, object]] = [
            {
                "message_id": str(m["message_id"]),
                "seq": int(m["seq"]),
                "role": str(m["role"]),
                "text": str(m["text"]),
                "intent": str(m["intent"]) if m["intent"] is not None else None,
                "model_used": str(m["model_used"]) if m["model_used"] is not None else None,
                "surfaces_json": str(m["surfaces_json"]),
                "suggestions_json": str(m["suggestions_json"]),
                "tool_calls_json": str(m["tool_calls_json"]),
                "skills_used_json": str(m["skills_used_json"]),
                "order_draft_json": (
                    str(m["order_draft_json"]) if m["order_draft_json"] is not None else None
                ),
                "proposal_id": str(m["proposal_id"]) if m["proposal_id"] is not None else None,
                "created_at_utc": str(m["created_at_utc"]),
            }
            for m in m_rows
        ]
        return {
            "thread_id": str(t_row["thread_id"]),
            "title": str(t_row["title"]),
            "model": str(t_row["model"]) if t_row["model"] is not None else None,
            "page": str(t_row["page"]),
            "created_at_utc": str(t_row["created_at_utc"]),
            "updated_at_utc": str(t_row["updated_at_utc"]),
            "messages": messages,
        }

    async def delete_copilot_thread(self, thread_id: str) -> bool:
        """Delete a Copilot thread and cascade-delete its messages."""
        conn = self._require_conn()
        cur = await conn.execute(
            "DELETE FROM copilot_threads WHERE thread_id = ?",
            (thread_id,),
        )
        await conn.commit()
        return cur.rowcount > 0


def _row_to_schedule_dict(row: aiosqlite.Row) -> dict[str, object]:
    return {
        "schedule_id": str(row["schedule_id"]),
        "workflow_id": str(row["workflow_id"]),
        "name": str(row["name"]),
        "enabled": bool(row["enabled"]),
        "interval_seconds": int(row["interval_seconds"]),
        "market_hours_only": bool(row["market_hours_only"]),
        "execution_policy": str(row["execution_policy"]),
        "last_run_at_utc": (
            str(row["last_run_at_utc"]) if row["last_run_at_utc"] is not None else None
        ),
        "last_status": str(row["last_status"]) if row["last_status"] is not None else None,
        "last_error": str(row["last_error"]) if row["last_error"] is not None else None,
        "created_at_utc": str(row["created_at_utc"]),
        "updated_at_utc": str(row["updated_at_utc"]),
    }


def _row_to_order(row: aiosqlite.Row) -> OrderRecord:
    order_kind = cast(Literal["market", "limit"], str(row["order_kind"]))
    raw_limit = row["limit_price"]
    row_cols = set(row.keys())
    raw_ref = row["reference_price"] if "reference_price" in row_cols else None
    raw_filled = row["filled_qty"]
    raw_avg = row["avg_fill_price"]
    return OrderRecord(
        idempotency_key=str(row["idempotency_key"]),
        strategy_id=str(row["strategy_id"]),
        run_id=str(row["run_id"]),
        symbol=Symbol.parse(str(row["symbol"])),
        side=OrderSide(str(row["side"])),
        quantity=Decimal(str(row["quantity"])),
        order_kind=order_kind,
        limit_price=Decimal(str(raw_limit)) if raw_limit is not None else None,
        reference_price=Decimal(str(raw_ref)) if raw_ref is not None else None,
        status=OrderStatus(str(row["status"])),
        broker_order_id=(
            str(row["broker_order_id"]) if row["broker_order_id"] is not None else None
        ),
        filled_qty=Decimal(str(raw_filled)) if raw_filled is not None else Decimal("0"),
        avg_fill_price=Decimal(str(raw_avg)) if raw_avg is not None else None,
        rejection_reason=(
            str(row["rejection_reason"]) if row["rejection_reason"] is not None else None
        ),
        rationale=str(row["rationale"]),
        created_at_utc=datetime.fromisoformat(str(row["created_at_utc"])),
        updated_at_utc=datetime.fromisoformat(str(row["updated_at_utc"])),
        submit_started_at_utc=(
            datetime.fromisoformat(str(row["submit_started_at_utc"]))
            if row["submit_started_at_utc"] is not None
            else None
        ),
    )


def _row_to_receipt(row: aiosqlite.Row) -> DecisionReceipt:
    raw_sym = row["symbol"]
    raw_side = row["side"]
    raw_qty = row["quantity"]
    raw_ref = row["reference_price"]
    raw_policy = row["execution_policy"]
    raw_params = json.loads(str(row["reason_params_json"]))
    raw_tags = json.loads(str(row["tags_json"]))
    return DecisionReceipt(
        schema_version=1,
        receipt_id=str(row["receipt_id"]),
        run_id=str(row["run_id"]) if row["run_id"] is not None else None,
        schedule_id=str(row["schedule_id"]) if row["schedule_id"] is not None else None,
        workflow_id=str(row["workflow_id"]) if row["workflow_id"] is not None else None,
        order_idempotency_key=(
            str(row["order_idempotency_key"])
            if row["order_idempotency_key"] is not None
            else None
        ),
        approval_id=str(row["approval_id"]) if row["approval_id"] is not None else None,
        mode=TradingMode(str(row["mode"])),
        channel=ExecutionChannel(str(row["channel"])),
        execution_policy=ExecutionPolicy(str(raw_policy)) if raw_policy is not None else None,
        symbol=Symbol.parse(str(raw_sym)) if raw_sym is not None else None,
        side=OrderSide(str(raw_side)) if raw_side is not None else None,
        quantity=Decimal(str(raw_qty)) if raw_qty is not None else None,
        reference_price=Decimal(str(raw_ref)) if raw_ref is not None else None,
        outcome=DecisionOutcome(str(row["outcome"])),
        primary_reason_code=ReasonCode(str(row["primary_reason_code"])),
        reason_params={str(k): str(v) for k, v in raw_params.items()},
        evidence_hash=str(row["evidence_hash"]) if row["evidence_hash"] is not None else None,
        repeat_count=int(row["repeat_count"]),
        decided_at_utc=datetime.fromisoformat(str(row["decided_at_utc"])),
        last_observed_at_utc=datetime.fromisoformat(str(row["last_observed_at_utc"])),
        tags=tuple(str(t) for t in raw_tags),
    )


def _row_to_intervention(row: aiosqlite.Row) -> InterventionEvent:
    raw_sym = row["symbol"]
    kind = cast(
        Literal[
            "schedule_paused",
            "schedule_resumed",
            "kill_switch_on",
            "kill_switch_off",
            "approval_declined",
            "approval_expired",
            "manual_order",
            "manual_cancel",
            "unknown_order_resolved",
        ],
        str(row["kind"]),
    )
    return InterventionEvent(
        event_id=str(row["event_id"]),
        schedule_id=str(row["schedule_id"]) if row["schedule_id"] is not None else None,
        workflow_id=str(row["workflow_id"]) if row["workflow_id"] is not None else None,
        symbol=Symbol.parse(str(raw_sym)) if raw_sym is not None else None,
        kind=kind,
        linked_receipt_id=(
            str(row["linked_receipt_id"]) if row["linked_receipt_id"] is not None else None
        ),
        order_idempotency_key=(
            str(row["order_idempotency_key"])
            if row["order_idempotency_key"] is not None
            else None
        ),
        approval_id=str(row["approval_id"]) if row["approval_id"] is not None else None,
        reason=str(row["reason"]),
        occurred_at_utc=datetime.fromisoformat(str(row["occurred_at_utc"])),
    )


def _row_to_pending_approval(row: aiosqlite.Row) -> PendingApproval:
    raw_decided = row["decided_at_utc"]
    raw_idem = row["order_idempotency_key"]
    return PendingApproval(
        approval_id=str(row["approval_id"]),
        schedule_id=str(row["schedule_id"]),
        schedule_name=str(row["schedule_name"]),
        workflow_id=str(row["workflow_id"]),
        intent=OrderIntent.model_validate_json(str(row["intent_json"])),
        status=ApprovalStatus(str(row["status"])),
        decision_reason=str(row["decision_reason"]),
        order_idempotency_key=str(raw_idem) if raw_idem is not None else None,
        created_at_utc=datetime.fromisoformat(str(row["created_at_utc"])),
        expires_at_utc=datetime.fromisoformat(str(row["expires_at_utc"])),
        decided_at_utc=(
            datetime.fromisoformat(str(raw_decided)) if raw_decided is not None else None
        ),
    )
