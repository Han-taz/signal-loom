"""SQLite rows of quant jobs, attempts and verdicts. Single statements that commit by themselves."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import cast

from app.db.store import StateStore
from app.quant.planning import ENGINE_VERSION, JobPlan
from app.quant.results import ActiveJob, Check, JobKind, JobState, RecentJob, ValidationSummary

# Finished jobs kept, besides those behind each strategy's newest verdict.
KEPT_JOBS = 200
PREVIEW = "preview"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS quant_jobs (
    job_id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    state TEXT NOT NULL,
    workflow_id TEXT NOT NULL,
    revision INTEGER,
    spec_hash TEXT NOT NULL,
    setup_hash TEXT NOT NULL,
    assumptions_id TEXT NOT NULL,
    input_hash TEXT NOT NULL,
    seed INTEGER NOT NULL,
    plan_json TEXT NOT NULL,
    done INTEGER NOT NULL DEFAULT 0,
    total INTEGER NOT NULL,
    check_json TEXT,
    result_json TEXT,
    error TEXT,
    created_at_utc TEXT NOT NULL,
    updated_at_utc TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_quant_jobs_state ON quant_jobs (state, created_at_utc);
CREATE INDEX IF NOT EXISTS idx_quant_jobs_workflow ON quant_jobs (workflow_id, spec_hash);
CREATE INDEX IF NOT EXISTS idx_quant_jobs_setup ON quant_jobs (setup_hash, kind);

CREATE TABLE IF NOT EXISTS quant_trials (
    lineage_id TEXT NOT NULL,
    spec_hash TEXT NOT NULL,
    assumptions_id TEXT NOT NULL,
    sharpe TEXT,
    seen_through TEXT NOT NULL,
    validated_at_utc TEXT,
    created_at_utc TEXT NOT NULL,
    PRIMARY KEY (lineage_id, spec_hash, assumptions_id)
);

CREATE TABLE IF NOT EXISTS quant_verdicts (
    workflow_id TEXT NOT NULL,
    revision INTEGER NOT NULL,
    spec_hash TEXT NOT NULL,
    setup_hash TEXT NOT NULL,
    job_id TEXT NOT NULL,
    summary_json TEXT NOT NULL,
    tested_at_utc TEXT NOT NULL,
    PRIMARY KEY (workflow_id, revision)
);
"""


async def ensure_quant_schema(store: StateStore) -> None:
    for statement in _SCHEMA.split(";"):
        if statement.strip():
            await store.execute_autocommit(statement)


@dataclass(frozen=True)
class JobRow:
    job_id: str
    kind: JobKind
    state: JobState
    workflow_id: str
    revision: int | None
    spec_hash: str
    setup_hash: str
    assumptions_id: str
    input_hash: str
    seed: int
    done: int
    total: int
    result_json: str | None
    error: str | None
    created_at_utc: datetime
    updated_at_utc: datetime


@dataclass(frozen=True)
class VerdictRow:
    workflow_id: str
    revision: int
    spec_hash: str
    setup_hash: str
    job_id: str
    summary: ValidationSummary
    tested_at_utc: datetime


@dataclass(frozen=True)
class Trial:
    """One version under one set of assumptions whose outcome somebody could see."""

    spec_hash: str
    # As in JobPlan. PREVIEW marks a preview, which is a look and not an attempt.
    assumptions_id: str
    # Per period. None when it was undefined or not shown.
    sharpe: Decimal | None
    # The last day whose outcome was shown, and when it was shown first.
    seen_through: date
    created_at_utc: datetime
    # First full test; None for a cell of a parameter map and for a preview.
    validated_at_utc: datetime | None


class QuantStorage:
    def __init__(self, store: StateStore) -> None:
        self._store = store

    # -- Jobs ----------------------------------------------------------------

    async def queue(self, plan: JobPlan, now: datetime) -> str:
        """Add the job, or rerun one that ended without a result. Others are left as they are.

        Two requests can resolve to the same runs, such as no end date and today's. The job then
        counts as the default one if either of them was.
        """
        job_id = plan.input_hash[:24]
        await self._store.execute_autocommit(
            """
            INSERT INTO quant_jobs (
                job_id, kind, state, workflow_id, revision, spec_hash, setup_hash,
                assumptions_id, input_hash, seed, plan_json, total, created_at_utc, updated_at_utc
            ) VALUES (?, ?, 'queued', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(job_id) DO UPDATE SET
                state = 'queued', revision = excluded.revision, plan_json = excluded.plan_json,
                done = 0, error = NULL,
                created_at_utc = excluded.created_at_utc, updated_at_utc = excluded.updated_at_utc
            WHERE state IN ('failed', 'cancelled', 'interrupted')
            """,
            (
                job_id,
                plan.kind,
                plan.workflow_id,
                plan.revision,
                plan.spec_hash,
                plan.setup_hash,
                plan.assumptions_id,
                plan.input_hash,
                plan.seed,
                plan.model_dump_json(),
                plan.steps,
                now.isoformat(),
                now.isoformat(),
            ),
        )
        if not plan.assumptions_id:
            await self._store.execute_autocommit(
                """
                UPDATE quant_jobs SET assumptions_id = '', revision = COALESCE(?, revision)
                WHERE job_id = ?
                """,
                (plan.revision, job_id),
            )
        return job_id

    async def job(self, job_id: str) -> JobRow:
        rows = await self._store.fetch_all("SELECT * FROM quant_jobs WHERE job_id = ?", (job_id,))
        if not rows:
            raise KeyError(f"Quant job not found: {job_id!r}")
        row = rows[0]
        return JobRow(
            job_id=row["job_id"],
            kind=cast(JobKind, row["kind"]),
            state=cast(JobState, row["state"]),
            workflow_id=row["workflow_id"],
            revision=row["revision"],
            spec_hash=row["spec_hash"],
            setup_hash=row["setup_hash"],
            assumptions_id=row["assumptions_id"],
            input_hash=row["input_hash"],
            seed=int(row["seed"]),
            done=int(row["done"]),
            total=int(row["total"]),
            result_json=row["result_json"],
            error=row["error"],
            created_at_utc=datetime.fromisoformat(row["created_at_utc"]),
            updated_at_utc=datetime.fromisoformat(row["updated_at_utc"]),
        )

    async def claim_next(self, now: datetime) -> tuple[str, JobPlan] | None:
        """Start the next queued job. Validations go first: a person is waiting for the verdict."""
        rows = await self._store.fetch_all(
            """
            UPDATE quant_jobs SET state = 'running', updated_at_utc = ?
            WHERE job_id = (
                SELECT job_id FROM quant_jobs WHERE state = 'queued'
                ORDER BY kind <> 'validation', created_at_utc, job_id LIMIT 1
            )
            RETURNING job_id, plan_json
            """,
            (now.isoformat(),),
        )
        if not rows:
            return None
        return rows[0]["job_id"], JobPlan.model_validate_json(rows[0]["plan_json"])

    async def progress(self, job_id: str, done: int, now: datetime) -> None:
        await self._store.execute_autocommit(
            "UPDATE quant_jobs SET done = ?, updated_at_utc = ? WHERE job_id = ? AND state = 'running'",
            (done, now.isoformat(), job_id),
        )

    async def succeed(self, job_id: str, result_json: str, check: Check | None, now: datetime) -> bool:
        """Store the result unless the job was cancelled meanwhile."""
        changed = await self._store.execute_autocommit(
            """
            UPDATE quant_jobs SET state = 'succeeded', done = total, result_json = ?,
                                  check_json = ?, updated_at_utc = ?
            WHERE job_id = ? AND state = 'running'
            """,
            (
                result_json,
                check.model_dump_json() if check is not None else None,
                now.isoformat(),
                job_id,
            ),
        )
        return changed == 1

    async def fail(self, job_id: str, error: str, now: datetime) -> None:
        await self._store.execute_autocommit(
            """
            UPDATE quant_jobs SET state = 'failed', error = ?, updated_at_utc = ?
            WHERE job_id = ? AND state = 'running'
            """,
            (error[:300], now.isoformat(), job_id),
        )

    async def cancel(self, job_id: str, now: datetime) -> None:
        await self._store.execute_autocommit(
            """
            UPDATE quant_jobs SET state = 'cancelled', updated_at_utc = ?
            WHERE job_id = ? AND state IN ('queued', 'running')
            """,
            (now.isoformat(), job_id),
        )

    async def interrupt_unfinished(self, now: datetime) -> None:
        await self._store.execute_autocommit(
            """
            UPDATE quant_jobs SET state = 'interrupted', updated_at_utc = ?
            WHERE state IN ('queued', 'running')
            """,
            (now.isoformat(),),
        )

    async def active_jobs(self, workflow_id: str, spec_hash: str) -> tuple[ActiveJob, ...]:
        rows = await self._store.fetch_all(
            """
            SELECT job_id, kind, assumptions_id <> '' AS what_if, state, done, total
            FROM quant_jobs
            WHERE workflow_id = ? AND spec_hash = ? AND state IN ('queued', 'running')
            ORDER BY created_at_utc, job_id
            """,
            (workflow_id, spec_hash),
        )
        return tuple(
            ActiveJob.model_validate({**dict(row), "what_if": bool(row["what_if"])}) for row in rows
        )

    async def recent_jobs(self, workflow_id: str, spec_hash: str) -> tuple[RecentJob, ...]:
        rows = await self._store.fetch_all(
            """
            SELECT job_id, kind, state FROM quant_jobs
            WHERE workflow_id = ? AND spec_hash = ?
            ORDER BY updated_at_utc DESC, job_id
            """,
            (workflow_id, spec_hash),
        )
        newest: dict[str, RecentJob] = {}
        for row in rows:
            newest.setdefault(row["kind"], RecentJob.model_validate(dict(row)))
        return tuple(newest.values())

    async def prune(self) -> None:
        await self._store.execute_autocommit(
            """
            DELETE FROM quant_jobs
            WHERE state NOT IN ('queued', 'running')
              AND job_id NOT IN (
                  SELECT job_id FROM quant_jobs ORDER BY updated_at_utc DESC, job_id LIMIT ?
              )
              AND setup_hash NOT IN (
                  SELECT setup_hash FROM quant_verdicts AS v
                  WHERE revision = (
                      SELECT MAX(revision) FROM quant_verdicts WHERE workflow_id = v.workflow_id
                  )
              )
            """,
            (KEPT_JOBS,),
        )

    # -- Attempts ------------------------------------------------------------

    async def record_trial(
        self,
        lineage_id: str,
        spec_hash: str,
        assumptions_id: str,
        sharpe: Decimal | None,
        now: datetime,
        *,
        seen_through: date,
        validated: bool,
    ) -> None:
        """One row per version and assumptions. The first dates are kept, and the latest result."""
        stamp = now.isoformat()
        await self._store.execute_autocommit(
            """
            INSERT INTO quant_trials (
                lineage_id, spec_hash, assumptions_id, sharpe, seen_through, validated_at_utc,
                created_at_utc
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(lineage_id, spec_hash, assumptions_id) DO UPDATE SET
                sharpe = excluded.sharpe,
                seen_through = MAX(seen_through, excluded.seen_through),
                validated_at_utc = COALESCE(validated_at_utc, excluded.validated_at_utc)
            """,
            (
                lineage_id,
                spec_hash,
                assumptions_id,
                str(sharpe) if sharpe is not None else None,
                seen_through.isoformat(),
                stamp if validated else None,
                stamp,
            ),
        )

    async def trials(self, lineage_id: str) -> tuple[Trial, ...]:
        rows = await self._store.fetch_all(
            "SELECT * FROM quant_trials WHERE lineage_id = ? ORDER BY spec_hash, assumptions_id",
            (lineage_id,),
        )
        return tuple(
            Trial(
                spec_hash=row["spec_hash"],
                assumptions_id=row["assumptions_id"],
                sharpe=Decimal(row["sharpe"]) if row["sharpe"] is not None else None,
                seen_through=date.fromisoformat(row["seen_through"]),
                validated_at_utc=(
                    datetime.fromisoformat(row["validated_at_utc"])
                    if row["validated_at_utc"] is not None
                    else None
                ),
                created_at_utc=datetime.fromisoformat(row["created_at_utc"]),
            )
            for row in rows
        )

    # -- Verdicts ------------------------------------------------------------

    async def save_verdict(self, row: VerdictRow) -> None:
        await self._store.execute_autocommit(
            """
            INSERT OR REPLACE INTO quant_verdicts (
                workflow_id, revision, spec_hash, setup_hash, job_id, summary_json, tested_at_utc
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                row.workflow_id,
                row.revision,
                row.spec_hash,
                row.setup_hash,
                row.job_id,
                row.summary.model_dump_json(),
                row.tested_at_utc.isoformat(),
            ),
        )

    async def verdict(self, workflow_id: str, revision: int | None = None) -> VerdictRow | None:
        """The verdict of one revision, or the newest one."""
        rows = await self._store.fetch_all(
            """
            SELECT * FROM quant_verdicts WHERE workflow_id = ? AND (? IS NULL OR revision = ?)
            ORDER BY revision DESC LIMIT 1
            """,
            (workflow_id, revision, revision),
        )
        if not rows:
            return None
        row = rows[0]
        return VerdictRow(
            workflow_id=workflow_id,
            revision=int(row["revision"]),
            spec_hash=row["spec_hash"],
            setup_hash=row["setup_hash"],
            job_id=row["job_id"],
            summary=ValidationSummary.model_validate_json(row["summary_json"]),
            tested_at_utc=datetime.fromisoformat(row["tested_at_utc"]),
        )

    async def finished_validation(self, workflow_id: str, spec_hash: str) -> str | None:
        """The newest successful default validation of exactly this version by today's rules."""
        rows = await self._store.fetch_all(
            """
            SELECT job_id FROM quant_jobs
            WHERE workflow_id = ? AND spec_hash = ? AND kind = 'validation' AND state = 'succeeded'
              AND assumptions_id = ''
              AND json_extract(result_json, '$.summary.assumptions.engine_version') = ?
            ORDER BY updated_at_utc DESC, job_id LIMIT 1
            """,
            (workflow_id, spec_hash, ENGINE_VERSION),
        )
        return str(rows[0]["job_id"]) if rows else None

    async def sensitivity(self, setup_hash: str) -> Check | None:
        rows = await self._store.fetch_all(
            """
            SELECT check_json FROM quant_jobs
            WHERE setup_hash = ? AND kind = 'parameter_plane' AND state = 'succeeded'
            ORDER BY updated_at_utc DESC, job_id LIMIT 1
            """,
            (setup_hash,),
        )
        return Check.model_validate_json(rows[0]["check_json"]) if rows else None
