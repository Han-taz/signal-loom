"""Structured lifespan-owned StrategyScheduler for KR/US paper & live execution (B.1, B.2, B.3)."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import logging
import time
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING

import httpx

from app.brokers.base import BrokerAdapter
from app.db.store import StateStore
from app.domain.errors import BrokerError, KillSwitchActiveError, RiskRejectedError
from app.domain.models import ApprovalStatus, PendingApproval, Symbol
from app.domain.receipts import DecisionOutcome, ExecutionChannel
from app.engine.execution import ExecutionEngine
from app.engine.market_hours import is_regular_market_open
from app.engine.receipt_builder import build_workflow_receipt
from app.engine.risk import compute_idempotency_key
from app.notifications.base import AlertEvent, AlertSeverity, CompositeNotifier, Notifier
from app.scheduler.market_data import LiveBrokerMarketDataProvider
from app.scheduler.models import ScheduleRunStatus, StrategyRunSummary, StrategySchedule
from app.workflow.llm import LLMClient
from app.workflow.models import ExecutionPolicy, WorkflowGraph
from app.workflow.runner import WorkflowRunner

if TYPE_CHECKING:
    from app.notifications.outbox import DurableOutboxNotifier
    from app.radar.service import MarketRadarService
    from app.scheduler.sleep_digest import SleepMorningDigestService
    from app.shadow.service import ShadowArenaService

logger = logging.getLogger(__name__)


_POLICY_STRICTNESS: dict[ExecutionPolicy, int] = {
    ExecutionPolicy.AUTO: 0,
    ExecutionPolicy.APPROVAL_REQUIRED: 1,
    ExecutionPolicy.DRY_RUN: 2,
}


def _effective_execution_policy(
    graph_policy: ExecutionPolicy, schedule_policy: ExecutionPolicy
) -> ExecutionPolicy:
    """Take the stricter of graph and schedule policies so AUTO never bypasses APPROVAL_REQUIRED."""
    if _POLICY_STRICTNESS[graph_policy] >= _POLICY_STRICTNESS[schedule_policy]:
        return graph_policy
    return schedule_policy


def extract_workflow_symbols(graph: WorkflowGraph) -> tuple[Symbol, ...]:
    """Collect all unique canonical Symbols referenced by a WorkflowGraph's node configs."""
    found: dict[str, Symbol] = {}
    for node in graph.nodes:
        raw_sym = node.config.get("symbol")
        if isinstance(raw_sym, dict):
            with contextlib.suppress(Exception):
                sym = Symbol.model_validate(raw_sym)
                found[sym.canonical] = sym
        raw_weights = node.config.get("target_weights")
        if isinstance(raw_weights, dict):
            for key in raw_weights:
                if isinstance(key, str):
                    with contextlib.suppress(Exception):
                        sym = Symbol.parse(key)
                        found[sym.canonical] = sym
    return tuple(found[k] for k in sorted(found))


class StrategyScheduler:
    """Lifespan-owned async scheduler running saved workflows through ExecutionEngine (B.1, B.3)."""

    def __init__(
        self,
        *,
        store: StateStore,
        broker: BrokerAdapter,
        execution: ExecutionEngine,
        notifier: Notifier | None = None,
        runner: WorkflowRunner | None = None,
        market_data: LiveBrokerMarketDataProvider | None = None,
        llm: LLMClient | None = None,
        radar: MarketRadarService | None = None,
        shadow_service: ShadowArenaService | None = None,
        sleep_digest: SleepMorningDigestService | None = None,
        outbox_notifier: DurableOutboxNotifier | None = None,
        heartbeat_ping_url: str = "",
        tick_seconds: float = 5.0,
        reconcile_interval_seconds: float = 30.0,
    ) -> None:
        self._store = store
        self._broker = broker
        self._execution = execution
        self._notifier: Notifier = notifier or CompositeNotifier()
        self._runner = runner or WorkflowRunner(node_timeout_seconds=Decimal("20"))
        self._market_data = market_data or LiveBrokerMarketDataProvider(broker, store)
        self._llm = llm
        self._radar = radar
        self._shadow_service = shadow_service
        self._sleep_digest = sleep_digest
        self._outbox_notifier = outbox_notifier
        self._heartbeat_ping_url = heartbeat_ping_url.strip()
        self._tick_seconds = max(0.05, tick_seconds)
        self._reconcile_interval = max(1.0, reconcile_interval_seconds)
        self._last_reconcile_mono = 0.0
        self._last_moonshot_mono = 0.0
        self._last_prune_mono = 0.0
        self._last_heartbeat_utc: datetime | None = None
        self._stop_event: asyncio.Event | None = None
        self._task: asyncio.Task[None] | None = None
        self._locks: dict[str, asyncio.Lock] = {}

    @property
    def is_running(self) -> bool:
        return self._task is not None and not self._task.done()

    @property
    def last_heartbeat_utc(self) -> datetime | None:
        return self._last_heartbeat_utc

    @property
    def tick_seconds(self) -> float:
        return self._tick_seconds

    async def start(self) -> None:
        """Start the background scheduler loop (must be paired with await stop() in lifespan)."""
        if self.is_running:
            return
        self._last_heartbeat_utc = datetime.now(UTC)
        self._stop_event = asyncio.Event()
        self._task = asyncio.create_task(self._loop(), name="signalloom-strategy-scheduler")

    async def stop(self, *, drain_timeout_seconds: float = 10.0) -> None:
        """Signal shutdown, drain any in-flight tick cleanly, then cancel if needed (P0-01, B.3)."""
        if self._stop_event is not None:
            self._stop_event.set()
        if self._task is not None:
            try:
                await asyncio.wait_for(asyncio.shield(self._task), timeout=max(0.1, drain_timeout_seconds))
            except TimeoutError:
                self._task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await self._task
            except asyncio.CancelledError:
                pass
            self._task = None

    async def _loop(self) -> None:
        assert self._stop_event is not None
        while not self._stop_event.is_set():
            self._last_heartbeat_utc = datetime.now(UTC)
            now_mono = time.monotonic()
            # Reconcile open orders BEFORE evaluating due schedules (P0-01)
            if (
                self._last_reconcile_mono == 0.0
                or now_mono - self._last_reconcile_mono >= self._reconcile_interval
            ):
                self._last_reconcile_mono = now_mono
                try:
                    await self._execution.reconcile_open_orders()
                except asyncio.CancelledError:
                    raise
                except Exception:
                    logger.exception("Unhandled error during background fill reconciliation")
            try:
                await self.tick_due_schedules()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Unhandled error in StrategyScheduler tick loop")
            if now_mono - self._last_moonshot_mono >= 60.0:
                self._last_moonshot_mono = now_mono
                now_utc = datetime.now(UTC)
                if self._radar is not None:
                    try:
                        await self._radar.tick_scheduled_work(now_utc=now_utc)
                    except asyncio.CancelledError:
                        raise
                    except Exception:
                        logger.exception("Unhandled error in MarketRadar scheduled work")
                if self._shadow_service is not None:
                    try:
                        for arena in await self._shadow_service.list_arenas(limit=20):
                            if arena.status == "active":
                                await self._shadow_service.tick_arena(
                                    arena.arena_id, now_utc=now_utc
                                )
                    except asyncio.CancelledError:
                        raise
                    except Exception:
                        logger.exception("Unhandled error in ShadowArena tick")
                if self._sleep_digest is not None:
                    try:
                        await self._sleep_digest.maybe_run_morning_digest(now_utc)
                    except asyncio.CancelledError:
                        raise
                    except Exception:
                        logger.exception("Unhandled error in SleepMorningDigest")
                if self._outbox_notifier is not None:
                    try:
                        await self._outbox_notifier.drain_due(now_utc)
                    except asyncio.CancelledError:
                        raise
                    except Exception:
                        logger.exception("Unhandled error draining alert outbox")
                if self._heartbeat_ping_url:
                    try:
                        async with httpx.AsyncClient(timeout=5.0) as hb_client:
                            await hb_client.get(self._heartbeat_ping_url)
                    except asyncio.CancelledError:
                        raise
                    except Exception:
                        logger.warning("External dead-man's switch heartbeat ping failed")
            if now_mono - self._last_prune_mono >= 3600.0:
                self._last_prune_mono = now_mono
                try:
                    await self._store.prune_receipts()
                    await self._store.prune_operational_history()
                except asyncio.CancelledError:
                    raise
                except Exception:
                    logger.exception("Unhandled error pruning operational history")
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=self._tick_seconds)
            except TimeoutError:
                continue

    async def tick_due_schedules(
        self, *, now_utc: datetime | None = None
    ) -> list[StrategyRunSummary]:
        """Evaluate ALL enabled schedules whose interval has elapsed with per-schedule isolation (P1-08)."""
        now = (now_utc or datetime.now(UTC)).astimezone(UTC)
        rows = await self._store.list_enabled_schedules()
        summaries: list[StrategyRunSummary] = []

        for row in rows:
            sched = StrategySchedule.model_validate(row)
            if not sched.enabled:
                continue
            if sched.last_run_at_utc is not None:
                elapsed = (now - sched.last_run_at_utc).total_seconds()
                if elapsed < sched.interval_seconds:
                    continue
            try:
                summary = await self.execute_schedule(sched.schedule_id, now_utc=now, force=False)
                summaries.append(summary)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception(
                    "Schedule %s failed during tick; continuing remaining schedules",
                    sched.schedule_id,
                )
        return summaries

    async def execute_schedule(
        self,
        schedule_id: str,
        *,
        now_utc: datetime | None = None,
        force: bool = False,
    ) -> StrategyRunSummary:
        """Execute one persisted schedule safely under a per-schedule lock."""
        lock = self._locks.setdefault(schedule_id, asyncio.Lock())
        async with lock:
            return await self._execute_locked(schedule_id, now_utc=now_utc, force=force)

    async def _execute_locked(
        self,
        schedule_id: str,
        *,
        now_utc: datetime | None,
        force: bool,
    ) -> StrategyRunSummary:
        now = (now_utc or datetime.now(UTC)).astimezone(UTC)
        raw_sched = await self._store.get_schedule(schedule_id)
        if raw_sched is None:
            raise KeyError(f"Schedule not found: {schedule_id!r}")
        sched = StrategySchedule.model_validate(raw_sched)
        # Deterministic <=64-char run_id bound to schedule time bucket so restarts cannot duplicate orders (P0-01, P2-02)
        sched_hash = hashlib.sha256(sched.schedule_id.encode("utf-8")).hexdigest()[:12]
        bucket_epoch = int(now.timestamp()) // max(1, sched.interval_seconds)
        if force:
            run_id = f"sf-{sched_hash}-{int(now.timestamp())}"
        else:
            run_id = f"sc-{sched_hash}-{bucket_epoch}"
            claimed = await self._store.claim_schedule_occurrence(
                sched.schedule_id, bucket_epoch, run_id
            )
            if not claimed:
                return StrategyRunSummary(
                    run_id=run_id,
                    workflow_id=sched.workflow_id,
                    schedule_id=sched.schedule_id,
                    mode=self._broker.mode,
                    execution_policy=sched.execution_policy,
                    as_of_utc=now,
                    status="skipped_market_closed",
                    intents_emitted=0,
                    orders_submitted=0,
                    orders_rejected=0,
                    halted_reason="schedule_occurrence_already_claimed",
                    messages=(
                        "Skipped duplicate execution: this scheduled interval occurrence was already claimed.",
                    ),
                )

        raw_wf = await self._store.get_workflow_json(sched.workflow_id)
        if raw_wf is None:
            summary = StrategyRunSummary(
                run_id=run_id,
                workflow_id=sched.workflow_id,
                schedule_id=sched.schedule_id,
                mode=self._broker.mode,
                execution_policy=sched.execution_policy,
                as_of_utc=now,
                status="error",
                intents_emitted=0,
                orders_submitted=0,
                orders_rejected=0,
                halted_reason=f"workflow_not_found:{sched.workflow_id}",
                messages=(f"Workflow {sched.workflow_id!r} not found.",),
            )
            await self._persist_outcome(sched.schedule_id, summary)
            return summary

        graph = WorkflowGraph.model_validate_json(raw_wf)
        effective_policy = _effective_execution_policy(
            graph.execution_policy, sched.execution_policy
        )

        # 1. Fail-closed Kill Switch check before touching broker/quotes in AUTO mode
        ks = await self._store.get_kill_switch()
        if ks.active and effective_policy == ExecutionPolicy.AUTO:
            summary = StrategyRunSummary(
                run_id=run_id,
                workflow_id=graph.id,
                schedule_id=sched.schedule_id,
                mode=self._broker.mode,
                execution_policy=effective_policy,
                as_of_utc=now,
                status="blocked_kill_switch",
                intents_emitted=0,
                orders_submitted=0,
                orders_rejected=0,
                halted_reason=f"kill_switch_active:{ks.reason}",
                messages=(f"Blocked by active Kill Switch ({ks.reason or 'no reason'}).",),
            )
            await self._persist_outcome(sched.schedule_id, summary)
            return summary

        # 2. DST-aware KR/US regular market hours check (B.2)
        if sched.market_hours_only and not force:
            symbols = extract_workflow_symbols(graph)
            if symbols and not any(is_regular_market_open(sym.exchange, now) for sym in symbols):
                exchanges = ", ".join(sorted({sym.exchange.value for sym in symbols}))
                summary = StrategyRunSummary(
                    run_id=run_id,
                    workflow_id=graph.id,
                    schedule_id=sched.schedule_id,
                    mode=self._broker.mode,
                    execution_policy=effective_policy,
                    as_of_utc=now,
                    status="skipped_market_closed",
                    intents_emitted=0,
                    orders_submitted=0,
                    orders_rejected=0,
                    messages=(f"Skipped outside regular market hours ({exchanges}).",),
                )
                await self._persist_outcome(sched.schedule_id, summary)
                return summary

        # 3. Execute WorkflowGraph DAG with historical daily cache + live quote overlay
        wf_result = await self._runner.run(
            graph,
            run_id=run_id,
            mode=self._broker.mode,
            as_of_utc=now,
            market=self._market_data,
            portfolio=self._broker,
            llm=self._llm,
        )

        if wf_result.halted_reason is not None:
            summary = StrategyRunSummary(
                run_id=run_id,
                workflow_id=graph.id,
                schedule_id=sched.schedule_id,
                mode=self._broker.mode,
                execution_policy=effective_policy,
                as_of_utc=now,
                status="halted_node_error",
                intents_emitted=len(wf_result.intents),
                orders_submitted=0,
                orders_rejected=0,
                halted_reason=wf_result.halted_reason,
                messages=(f"Workflow halted: {wf_result.halted_reason}",),
            )
            await self._persist_outcome(sched.schedule_id, summary)
            await self._notifier.send(
                AlertEvent(
                    kind="schedule_halted",
                    severity=AlertSeverity.WARNING,
                    title=f"Scheduled strategy halted: {sched.name}",
                    message=wf_result.halted_reason,
                    details={"schedule_id": sched.schedule_id, "workflow_id": graph.id},
                    occurred_at_utc=now,
                )
            )
            return summary

        # 4. Enforce ExecutionPolicy (DRY_RUN / APPROVAL_REQUIRED / AUTO)
        intents = wf_result.intents
        orders_submitted = 0
        orders_rejected = 0
        msgs: list[str] = []
        status_val: ScheduleRunStatus
        receipt_outcome: DecisionOutcome | None = None

        if effective_policy == ExecutionPolicy.DRY_RUN:
            status_val = "dry_run"
            if intents:
                receipt_outcome = DecisionOutcome.DRY_RUN_SIGNAL
            for intent in intents:
                msgs.append(
                    f"[DRY_RUN] {intent.side.value.upper()} {intent.symbol.canonical} qty={intent.quantity}"
                )
            if intents:
                await self._notifier.send(
                    AlertEvent(
                        kind="schedule_dry_run",
                        severity=AlertSeverity.INFO,
                        title=f"[DRY_RUN] {sched.name} emitted {len(intents)} intent(s)",
                        message="; ".join(msgs),
                        details={"schedule_id": sched.schedule_id, "mode": self._broker.mode.value},
                        occurred_at_utc=now,
                    )
                )
        elif effective_policy == ExecutionPolicy.APPROVAL_REQUIRED:
            await self._store.expire_stale_approvals(now)
            status_val = "awaiting_approval" if intents else "completed"
            if intents:
                receipt_outcome = DecisionOutcome.AWAITING_APPROVAL
            queued_ids: list[str] = []
            for intent in intents:
                approval_id = compute_idempotency_key(intent)[:24]
                proposal = PendingApproval(
                    approval_id=approval_id,
                    schedule_id=sched.schedule_id,
                    schedule_name=sched.name,
                    workflow_id=graph.id,
                    intent=intent,
                    status=ApprovalStatus.PENDING,
                    created_at_utc=now,
                    expires_at_utc=now + timedelta(minutes=30),
                )
                await self._store.insert_pending_approval(proposal)
                queued_ids.append(approval_id)
                msgs.append(
                    f"[APPROVAL_REQUIRED] {intent.side.value.upper()} {intent.symbol.canonical} qty={intent.quantity}"
                )
            if intents:
                await self._notifier.send(
                    AlertEvent(
                        kind="schedule_approval_required",
                        severity=AlertSeverity.WARNING,
                        title=f"Approval needed: {sched.name} ({len(intents)} intent(s))",
                        message="; ".join(msgs),
                        details={
                            "schedule_id": sched.schedule_id,
                            "workflow_id": graph.id,
                            "approval_ids": ",".join(queued_ids),
                        },
                        occurred_at_utc=now,
                    )
                )
        else:
            status_val = "completed"
            for intent in intents:
                try:
                    record = await self._execution.process_intent(intent, now_utc=now)
                    orders_submitted += 1
                    msgs.append(
                        f"Submitted {record.side.value.upper()} {record.symbol.canonical} qty={record.quantity} ({record.status.value})"
                    )
                except (RiskRejectedError, KillSwitchActiveError, BrokerError) as exc:
                    orders_rejected += 1
                    msgs.append(f"Rejected {intent.symbol.canonical}: {exc}")

        wf_receipt, wf_evidence = build_workflow_receipt(
            wf_result,
            schedule_id=sched.schedule_id,
            channel=ExecutionChannel.SCHEDULER,
            execution_policy=effective_policy,
            graph=graph,
            outcome_override=receipt_outcome,
        )
        await self._store.save_receipt_with_coalescing(wf_receipt, evidence=wf_evidence)

        summary = StrategyRunSummary(
            run_id=run_id,
            workflow_id=graph.id,
            schedule_id=sched.schedule_id,
            mode=self._broker.mode,
            execution_policy=effective_policy,
            as_of_utc=now,
            status=status_val,
            intents_emitted=len(intents),
            orders_submitted=orders_submitted,
            orders_rejected=orders_rejected,
            messages=tuple(msgs),
        )
        await self._persist_outcome(sched.schedule_id, summary)
        if not force:
            await self._store.complete_schedule_claim(
                sched.schedule_id, bucket_epoch, status=summary.status
            )
        return summary

    async def _persist_outcome(self, schedule_id: str, summary: StrategyRunSummary) -> None:
        await self._store.save_workflow_run(
            run_id=summary.run_id,
            workflow_id=summary.workflow_id,
            mode=summary.mode,
            as_of_utc=summary.as_of_utc,
            status=summary.status,
            summary_json=summary.model_dump_json(),
        )
        error_note = summary.halted_reason
        if error_note is None and summary.orders_submitted == 0 and summary.orders_rejected > 0:
            error_note = "; ".join(summary.messages) if summary.messages else "order_rejected"
        await self._store.record_schedule_run(
            schedule_id,
            run_at_utc=summary.as_of_utc,
            status=summary.status,
            error=error_note,
        )
