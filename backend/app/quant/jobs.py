"""QuantJobService: one analysis job at a time, on worker processes, with progress in SQLite (B.3)."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import multiprocessing
import os
import tempfile
import time
from collections.abc import Callable, Sequence
from concurrent.futures import ProcessPoolExecutor
from datetime import UTC, datetime
from decimal import Decimal
from functools import partial

from pydantic import TypeAdapter

from app.backtest.models import BacktestResult
from app.db.bar_history import BarHistoryStore
from app.db.store import StateStore
from app.domain.models import Currency
from app.engine.market_hours import exchange_trading_date
from app.quant.models import DatedValue
from app.quant.planning import JobPlan, Planner, digest, resolve_strategy
from app.quant.requests import QuantTask, StrategyRequest
from app.quant.results import Check, QuantJob, QuantResult, TunableParameter
from app.quant.runs import (
    COST_MULTIPLES,
    RunOutcome,
    analyze,
    analyze_plane,
    analyze_walk_forward,
    choose_winners,
    hash_bars,
    run_strategy,
    start_worker,
    write_bars,
)
from app.quant.stats import period_sharpe
from app.quant.storage import PREVIEW, QuantStorage
from app.quant.tuning import tunable_parameters
from app.quant.verdicts import VerdictService
from app.shadow.hashing import compute_workflow_version_hash
from app.workflow.models import WorkflowGraph
from app.workflow.requirements import referenced_symbols

logger = logging.getLogger(__name__)

_RESULT: TypeAdapter[QuantResult] = TypeAdapter(QuantResult)
_IDLE_RECHECK_SECONDS = 60


def default_workers() -> int:
    """Leaves two cores to the scheduler and the API."""
    return max(1, min(4, (os.cpu_count() or 1) - 2))


class _Crew:
    """The worker processes of one job. They start with the job's bars and end with the job."""

    def __init__(self, bars_file: str, workers: int, on_step: Callable[[], object]) -> None:
        self._workers = workers
        self._on_step = on_step
        self._pool = ProcessPoolExecutor(
            max_workers=workers,
            mp_context=multiprocessing.get_context("spawn"),
            initializer=start_worker,
            initargs=(bars_file,),
        )

    async def run[T](self, calls: Sequence[Callable[[], T]]) -> list[T]:
        """Results in call order. Only as many calls as workers are handed over at a time."""
        loop = asyncio.get_running_loop()
        waiting = list(enumerate(calls))[::-1]
        running: dict[asyncio.Future[T], int] = {}
        results: dict[int, T] = {}
        try:
            while waiting or running:
                while waiting and len(running) < self._workers:
                    index, call = waiting.pop()
                    running[loop.run_in_executor(self._pool, call)] = index
                finished, _ = await asyncio.wait(running, return_when=asyncio.FIRST_COMPLETED)
                for future in finished:
                    results[running.pop(future)] = future.result()
                    self._on_step()
        finally:
            for future in running:
                future.cancel()
        return [results[index] for index in range(len(calls))]

    def dismiss(self, *, abandon: bool) -> None:
        self._pool.shutdown(wait=False, cancel_futures=True)
        if abandon:
            for process in multiprocessing.active_children():
                process.terminate()


class QuantJobService:
    """Owned by lifespan. Backfills have their own worker and are never waited for here."""

    def __init__(
        self,
        *,
        store: StateStore,
        bars: BarHistoryStore,
        workers: int | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._store = store
        self._bars = bars
        self._workers = workers or default_workers()
        self._clock = clock
        self._storage = QuantStorage(store)
        self.planner = Planner(store, bars)
        self.verdicts = VerdictService(store, self._storage)
        self._wake = asyncio.Event()
        self._loop_task: asyncio.Task[None] | None = None
        self._current: tuple[str, asyncio.Task[None]] | None = None
        self._started_at = 0
        self._steps_done = 0

    async def start(self) -> None:
        if self._loop_task is None or self._loop_task.done():
            await self._storage.interrupt_unfinished(self._clock())
            self._loop_task = asyncio.create_task(self._loop(), name="signalloom-quant-jobs")

    async def stop(self) -> None:
        if self._loop_task is None:
            return
        self._loop_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await self._loop_task
        self._loop_task = None
        await self._storage.interrupt_unfinished(self._clock())

    # -- API -----------------------------------------------------------------

    async def submit(self, task: QuantTask) -> QuantJob:
        """Queue a job. An identical one, by input hash, is returned instead of run again."""
        plan = await self.planner.plan(task, now=self._clock())
        job_id = await self._storage.queue(plan, self._clock())
        await self.verdicts.link(job_id)
        self._wake.set()
        return await self.get(job_id)

    async def record_look(self, plan: JobPlan) -> None:
        """A preview shows no return, so it is no attempt, but its trades show the period."""
        await self._storage.record_trial(
            plan.workflow_id,
            plan.spec_hash,
            PREVIEW,
            None,
            self._clock(),
            seen_through=plan.last_day,
            validated=False,
        )

    async def record_backtest(self, graph: WorkflowGraph, result: BacktestResult) -> None:
        """A backtest over stored prices shows the same days as a validation does."""
        exchange = min(referenced_symbols(graph), key=lambda symbol: symbol.canonical).exchange
        krw = exchange.currency is Currency.KRW
        curve = [
            DatedValue(day=day, value=point.equity_krw if krw else point.equity_usd)
            for point in result.equity_curve
            if (day := exchange_trading_date(exchange, point.timestamp_utc))
        ]
        days = {point.day: point for point in curve}
        await self._storage.record_trial(
            graph.id,
            compute_workflow_version_hash(graph),
            digest([result.config.model_dump(mode="json"), min(days), max(days)]),
            period_sharpe(tuple(days.values())).value,
            self._clock(),
            seen_through=max(days),
            validated=True,
        )

    async def parameters(self, request: StrategyRequest) -> tuple[TunableParameter, ...]:
        """Settings a parameter map or walk-forward may vary, with suggested values."""
        graph, _ = await resolve_strategy(self._store, request)
        return tunable_parameters(graph)

    async def get(self, job_id: str) -> QuantJob:
        row = await self._storage.job(job_id)
        done, eta = row.done, None
        if row.state == "running" and self._current is not None and self._current[0] == job_id:
            done = max(done, self._steps_done)
            if done:
                elapsed = time.monotonic_ns() - self._started_at
                eta = elapsed * (row.total - done) // done // 1_000_000_000
        return QuantJob(
            job_id=row.job_id,
            kind=row.kind,
            what_if=row.assumptions_id != "",
            state=row.state,
            workflow_id=row.workflow_id,
            revision=row.revision,
            done=done,
            total=row.total,
            eta_seconds=eta,
            input_hash=row.input_hash,
            seed=row.seed,
            created_at_utc=row.created_at_utc,
            updated_at_utc=row.updated_at_utc,
            result=_RESULT.validate_json(row.result_json) if row.result_json is not None else None,
            error=row.error,
        )

    async def cancel(self, job_id: str) -> QuantJob:
        """Stop a queued or running job and discard its runs. A finished one is returned unchanged."""
        await self._storage.cancel(job_id, self._clock())
        job = await self.get(job_id)
        if job.state == "cancelled" and self._current is not None and self._current[0] == job_id:
            self._current[1].cancel()
        return job

    # -- Worker --------------------------------------------------------------

    async def _loop(self) -> None:
        while True:
            claimed = await self._storage.claim_next(self._clock())
            if claimed is None:
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(self._wake.wait(), _IDLE_RECHECK_SECONDS)
                self._wake.clear()
                continue
            job_id, plan = claimed
            self._steps_done = 0
            self._started_at = time.monotonic_ns()
            work = asyncio.create_task(self._execute(job_id, plan), name=f"quant-{job_id}")
            self._current = (job_id, work)
            try:
                await asyncio.wait({work})
            finally:
                work.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await work
                self._current = None

    async def _execute(self, job_id: str, plan: JobPlan) -> None:
        reporter = asyncio.create_task(self._report_progress(job_id))
        try:
            await self._run_job(job_id, plan)
        except Exception as exc:
            logger.exception("Quant job %s failed", job_id)
            await self._storage.fail(job_id, f"{type(exc).__name__}: {exc}", self._clock())
        finally:
            reporter.cancel()

    async def _report_progress(self, job_id: str) -> None:
        """At most one write a second, however fast the runs finish."""
        written = 0
        while True:
            await asyncio.sleep(1)
            if self._steps_done != written:
                written = self._steps_done
                await self._storage.progress(job_id, written, self._clock())

    def _count_step(self) -> None:
        self._steps_done += 1

    async def _run_job(self, job_id: str, plan: JobPlan) -> None:
        raw = {
            item.symbol.canonical: await self._bars.raw_range(
                item.symbol, start=plan.load_from, end=item.last_day
            )
            for item in plan.symbols
        }
        if plan.market is not None and plan.market.symbol.canonical not in raw:
            raw[plan.market.symbol.canonical] = await self._bars.raw_range(
                plan.market.symbol, start=plan.load_from, end=plan.market.last_day
            )
        bars_hash = await asyncio.to_thread(hash_bars, raw)
        with tempfile.TemporaryDirectory(prefix="signalloom-quant-") as folder:
            bars_file = await asyncio.to_thread(write_bars, raw, folder)
            crew = _Crew(bars_file, min(self._workers, plan.engine_runs), self._count_step)
            finished = False
            try:
                if plan.kind == "validation":
                    result, check, sharpes = await self._validate(crew, plan, bars_hash)
                elif plan.kind == "parameter_plane":
                    result, check, sharpes = await self._map_parameters(crew, plan, bars_hash)
                else:
                    result, check, sharpes = await self._walk_forward(crew, plan, bars_hash)
                finished = True
            finally:
                crew.dismiss(abandon=not finished)

        encoded = await asyncio.to_thread(result.model_dump_json)
        now = self._clock()
        if not await self._storage.succeed(job_id, encoded, check, now):
            return
        for spec_hash, sharpe in sharpes.items():
            await self._storage.record_trial(
                plan.workflow_id,
                spec_hash,
                plan.assumptions_id,
                sharpe,
                now,
                seen_through=plan.last_day,
                validated=plan.kind == "validation",
            )
        await self.verdicts.link(job_id)
        await self._storage.prune()

    async def _validate(
        self, crew: _Crew, plan: JobPlan, bars_hash: str
    ) -> tuple[QuantResult, Check | None, dict[str, Decimal | None]]:
        outcomes = await crew.run(
            [partial(run_strategy, plan, cost_multiple=multiple) for multiple in COST_MULTIPLES]
        )
        [result] = await crew.run([partial(analyze, plan, outcomes, bars_hash)])
        return result, None, {plan.spec_hash: result.summary.sharpe_shape.sharpe.value}

    async def _map_parameters(
        self, crew: _Crew, plan: JobPlan, bars_hash: str
    ) -> tuple[QuantResult, Check | None, dict[str, Decimal | None]]:
        outcomes = await self._run_cells(crew, plan)
        [(result, sharpes)] = await crew.run([partial(analyze_plane, plan, outcomes, bars_hash)])
        return result, result.check, _by_version(plan, sharpes)

    async def _walk_forward(
        self, crew: _Crew, plan: JobPlan, bars_hash: str
    ) -> tuple[QuantResult, Check | None, dict[str, Decimal | None]]:
        assert plan.grid is not None
        outcomes = await self._run_cells(crew, plan)
        [(choices, sharpes)] = await crew.run([partial(choose_winners, plan, outcomes)])
        by_id = {f"{cell.row}-{cell.column}": cell for cell in plan.grid.cells}
        bare = plan.model_copy(update={"grid": None})
        chosen = [
            (index, by_id[choice.cell_id], window)
            for index, (choice, window) in enumerate(zip(choices, plan.folds(), strict=True))
            if choice.cell_id is not None
        ]
        tests = await crew.run(
            [partial(run_strategy, bare, cell, window=window) for _, cell, window in chosen]
        )
        found: dict[int, RunOutcome] = {
            index: outcome for (index, _, _), outcome in zip(chosen, tests, strict=True)
        }
        [result] = await crew.run(
            [
                partial(
                    analyze_walk_forward,
                    plan,
                    choices,
                    [found.get(index) for index in range(len(choices))],
                    bars_hash,
                )
            ]
        )
        return result, None, _by_version(plan, sharpes)

    async def _run_cells(self, crew: _Crew, plan: JobPlan) -> list[RunOutcome]:
        assert plan.grid is not None
        # Every call is pickled, so it carries its own cell and not the whole grid.
        bare = plan.model_copy(update={"grid": None})
        return await crew.run([partial(run_strategy, bare, cell) for cell in plan.grid.cells])


def _by_version(
    plan: JobPlan, sharpes: Sequence[Decimal | None]
) -> dict[str, Decimal | None]:
    assert plan.grid is not None
    return {
        cell.spec_hash: sharpe for cell, sharpe in zip(plan.grid.cells, sharpes, strict=True)
    }
