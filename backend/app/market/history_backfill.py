"""Persisted, resumable backfill jobs for daily price history (B.3)."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import time
from collections.abc import Callable
from datetime import date, datetime, timedelta
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.brokers.base import yield_to_foreground
from app.db.bar_history import PriceBasis, price_basis_for
from app.db.store import StateStore
from app.domain.errors import BrokerRateLimitError, BrokerUnavailableError
from app.domain.models import Exchange, Symbol
from app.engine.market_hours import is_regular_market_open
from app.market.bar_history import MAX_HISTORY_YEARS, BarHistoryService, pages_between

logger = logging.getLogger(__name__)

# Half of the 0.8 requests a second that KISAdapter allows itself on the paper server.
BACKFILL_SECONDS_PER_REQUEST = 2.5
_MARKET_HOURS_RECHECK_SECONDS = 60.0
_IDLE_RECHECK_SECONDS = 300.0
_RETRY_DELAYS_SECONDS = (30.0, 120.0)
_REPAIR_RETRY_SECONDS = 3600.0

BackfillState = Literal["queued", "running", "succeeded", "failed", "cancelled"]
_ACTIVE = ("queued", "running")


class BarRange(BaseModel):
    """Daily bars of several symbols from start to end, both inclusive exchange dates."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    symbols: tuple[Symbol, ...] = Field(min_length=1, max_length=50)
    start: date
    end: date

    @model_validator(mode="after")
    def _validate_range(self) -> Self:
        if self.start > self.end:
            raise ValueError("start must not be after end.")
        if len(set(self.symbols)) != len(self.symbols):
            raise ValueError("symbols must be unique.")
        return self

    def check_against(self, today: date) -> None:
        """Reject a range the history store cannot hold; `today` is a UTC date."""
        # Asia is ahead of UTC, so an exchange date can be tomorrow's UTC date.
        if self.end > today + timedelta(days=1):
            raise ValueError("end must not be in the future.")
        if self.start < earliest_start(today):
            raise ValueError(f"start must be within the last {MAX_HISTORY_YEARS} years.")


def earliest_start(today: date) -> date:
    return today - timedelta(days=MAX_HISTORY_YEARS * 366)


class SymbolBackfill(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    symbol: Symbol
    basis: PriceBasis
    first_date: date | None
    last_date: date | None
    listed_since: date | None
    done: bool
    error: str | None = None


class BackfillJob(BaseModel):
    """Progress is computed from stored coverage, so it stays right across restarts."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    job_id: str
    state: BackfillState
    paused: bool
    start: date
    end: date
    done_requests: int = Field(ge=0)
    total_requests: int = Field(ge=0)
    eta_seconds: int | None = Field(default=None, ge=0)
    symbols: tuple[SymbolBackfill, ...]
    created_at_utc: datetime
    updated_at_utc: datetime


class _Cancelled(Exception):
    pass


class HistoryBackfillService:
    """One worker, one request in flight, idle while either market is in its regular session."""

    def __init__(
        self,
        *,
        store: StateStore,
        history: BarHistoryService,
        seconds_per_request: float = BACKFILL_SECONDS_PER_REQUEST,
        retry_delays_seconds: tuple[float, ...] = _RETRY_DELAYS_SECONDS,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._store = store
        self._history = history
        self._seconds_per_request = seconds_per_request
        self._retry_delays = retry_delays_seconds
        self._monotonic = monotonic
        self._next_request_at = 0.0
        self._wake = asyncio.Event()
        self._task: asyncio.Task[None] | None = None
        self._repair_not_before: dict[Symbol, float] = {}

    async def start(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._loop(), name="signalloom-history-backfill")

    async def stop(self) -> None:
        """Abandon the page in flight; every stored page survives and the job resumes on start."""
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None

    async def submit(self, bar_range: BarRange) -> BackfillJob:
        """Queue a range. The same range is the same job: active ones are returned, others rerun."""
        canonical = sorted(symbol.canonical for symbol in bar_range.symbols)
        identity = json.dumps([canonical, bar_range.start.isoformat(), bar_range.end.isoformat()])
        job_id = hashlib.sha256(identity.encode()).hexdigest()[:24]
        now_iso = self._history.now().isoformat()
        await self._store.execute_autocommit(
            """
            INSERT INTO history_backfill_jobs (
                job_id, symbols_json, start_date, end_date, state, created_at_utc, updated_at_utc
            ) VALUES (?, ?, ?, ?, 'queued', ?, ?)
            ON CONFLICT(job_id) DO UPDATE SET
                state = 'queued', errors_json = '{}',
                created_at_utc = excluded.created_at_utc, updated_at_utc = excluded.updated_at_utc
            WHERE state NOT IN ('queued', 'running')
            """,
            (
                job_id,
                json.dumps(canonical),
                bar_range.start.isoformat(),
                bar_range.end.isoformat(),
                now_iso,
                now_iso,
            ),
        )
        self._wake.set()
        return await self.get(job_id)

    async def cancel(self, job_id: str) -> BackfillJob:
        """Stop before the next request. Stored pages stay; a finished job is returned unchanged."""
        await self._finish(job_id, "cancelled")
        self._wake.set()
        return await self.get(job_id)

    async def get(self, job_id: str) -> BackfillJob:
        rows = await self._store.fetch_all(
            "SELECT * FROM history_backfill_jobs WHERE job_id = ?", (job_id,)
        )
        if not rows:
            raise KeyError(f"Backfill job not found: {job_id!r}")
        row = rows[0]
        state: BackfillState = row["state"]
        start, end = date.fromisoformat(row["start_date"]), date.fromisoformat(row["end_date"])
        errors: dict[str, str] = json.loads(row["errors_json"])
        items: list[SymbolBackfill] = []
        total = remaining = 0
        for raw in json.loads(row["symbols_json"]):
            symbol = Symbol.parse(raw)
            coverage = await self._history.bars.coverage(symbol)
            needed = await self._history.requests_needed(symbol, start, end)
            if state == "succeeded" or raw in errors:
                needed = 0
            total += max(needed, pages_between(start, end), 1)
            remaining += needed
            items.append(
                SymbolBackfill(
                    symbol=symbol,
                    basis=price_basis_for(symbol.exchange),
                    first_date=coverage.first_date if coverage else None,
                    last_date=coverage.last_date if coverage else None,
                    listed_since=coverage.listed_since if coverage else None,
                    done=needed == 0 and raw not in errors,
                    error=errors.get(raw),
                )
            )
        active = state in _ACTIVE
        return BackfillJob(
            job_id=job_id,
            state=state,
            paused=active and self._market_is_open(),
            start=start,
            end=end,
            done_requests=total - remaining,
            total_requests=total,
            eta_seconds=round(remaining * self._seconds_per_request) if active else None,
            symbols=tuple(items),
            created_at_utc=datetime.fromisoformat(row["created_at_utc"]),
            updated_at_utc=datetime.fromisoformat(row["updated_at_utc"]),
        )

    async def run_next(self) -> bool:
        """Run the oldest active job, or refill one truncated history. False when nothing is due."""
        rows = await self._store.fetch_all(
            """
            SELECT job_id, symbols_json, start_date, end_date FROM history_backfill_jobs
            WHERE state IN ('queued', 'running') ORDER BY created_at_utc, job_id LIMIT 1
            """
        )
        if not rows:
            return await self._refill_truncated()
        row = rows[0]
        job_id: str = row["job_id"]
        await self._store.execute_autocommit(
            "UPDATE history_backfill_jobs SET state = 'running' WHERE job_id = ? AND state = 'queued'",
            (job_id,),
        )
        start, end = date.fromisoformat(row["start_date"]), date.fromisoformat(row["end_date"])
        errors: dict[str, str] = {}
        for raw in json.loads(row["symbols_json"]):
            try:
                await self._load(Symbol.parse(raw), start, end, job_id=job_id)
            except _Cancelled:
                return True
            except Exception as exc:
                logger.warning("History backfill failed for %s: %s", raw, exc)
                errors[raw] = str(exc)[:300]
                await self._store.execute_autocommit(
                    "UPDATE history_backfill_jobs SET errors_json = ? WHERE job_id = ?",
                    (json.dumps(errors), job_id),
                )
        await self._finish(job_id, "failed" if errors else "succeeded")
        return True

    async def _refill_truncated(self) -> bool:
        """Restore the depth a symbol had before a changed price basis replaced its history."""
        for symbol in await self._history.bars.truncated_symbols():
            if self._monotonic() < self._repair_not_before.get(symbol, 0.0):
                continue
            coverage = await self._history.bars.coverage(symbol)
            if coverage is None:
                continue
            try:
                await self._load(symbol, coverage.wanted_from, coverage.last_date, job_id=None)
            except Exception as exc:
                logger.warning("History refill failed for %s: %s", symbol.canonical, exc)
                self._repair_not_before[symbol] = self._monotonic() + _REPAIR_RETRY_SECONDS
            return True
        return False

    async def _load(self, symbol: Symbol, start: date, end: date, *, job_id: str | None) -> None:
        async def gate() -> None:
            await self._wait_for_turn(job_id)

        for delay in (*self._retry_delays, None):
            try:
                with yield_to_foreground():
                    coverage = await self._history.ensure(symbol, start, end, before_request=gate)
                if coverage is None:
                    raise ValueError(f"The broker has no daily bars for {symbol.canonical}.")
                return
            except (BrokerRateLimitError, BrokerUnavailableError):
                if delay is None:
                    raise
                await self._sleep(delay)

    async def _wait_for_turn(self, job_id: str | None) -> None:
        while True:
            if job_id is not None and not await self._is_active(job_id):
                raise _Cancelled
            if self._market_is_open():
                await self._sleep(_MARKET_HOURS_RECHECK_SECONDS)
                continue
            wait = self._next_request_at - self._monotonic()
            if wait <= 0:
                self._next_request_at = self._monotonic() + self._seconds_per_request
                return
            await self._sleep(wait)

    def _market_is_open(self) -> bool:
        now = self._history.now()
        return is_regular_market_open(Exchange.KRX, now) or is_regular_market_open(
            Exchange.NASDAQ, now
        )

    async def _is_active(self, job_id: str) -> bool:
        rows = await self._store.fetch_all(
            "SELECT 1 FROM history_backfill_jobs WHERE job_id = ? AND state IN ('queued', 'running')",
            (job_id,),
        )
        return bool(rows)

    async def _finish(self, job_id: str, state: BackfillState) -> None:
        await self._store.execute_autocommit(
            """
            UPDATE history_backfill_jobs SET state = ?, updated_at_utc = ?
            WHERE job_id = ? AND state IN ('queued', 'running')
            """,
            (state, self._history.now().isoformat(), job_id),
        )

    async def _sleep(self, seconds: float) -> None:
        """Sleep that a new or cancelled job cuts short."""
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(self._wake.wait(), seconds)
        self._wake.clear()

    async def _loop(self) -> None:
        while True:
            try:
                if not await self.run_next():
                    await self._sleep(_IDLE_RECHECK_SECONDS)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Unhandled error in history backfill worker")
                await self._sleep(_MARKET_HOURS_RECHECK_SECONDS)
