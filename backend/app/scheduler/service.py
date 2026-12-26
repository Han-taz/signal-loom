"""Structured lifespan-owned StrategyScheduler for KR/US paper & live execution (B.1, B.2, B.3)."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import logging
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING, cast

import httpx

from app.brokers.base import BrokerAdapter, OrderFillProvider
from app.db.rows import readable
from app.db.share_records import ShareStatus
from app.db.store import NOT_AT_BROKER, StateStore
from app.domain.errors import (
    BrokerError,
    BrokerRejectedError,
    KillSwitchActiveError,
    OutsideTradingUnconfirmedError,
    PauseBeforeChangeError,
    RiskRejectedError,
)
from app.domain.models import (
    ApprovalStatus,
    OrderIntent,
    OrderRecord,
    OrderSide,
    OrderStatus,
    PendingApproval,
    Symbol,
)
from app.domain.receipts import DecisionOutcome, ExecutionChannel, ReasonCode
from app.engine.execution import (
    FINISHING_RUN,
    FORCED_RUN,
    SCHEDULED_RUN,
    ExecutionEngine,
    is_cancelled_elsewhere,
    is_cancelled_here,
    is_strategy_sale,
)
from app.engine.market_hours import exchange_trading_date, is_regular_market_open
from app.engine.receipt_builder import (
    build_workflow_receipt,
    held_back_by,
    outcome_of_refused_order,
)
from app.engine.risk import compute_idempotency_key
from app.notifications.base import AlertEvent, AlertSeverity, CompositeNotifier, Notifier
from app.notifications.wording import (
    OUTSIDE_TRADING_KO,
    OUTSIDE_UNKNOWN_KO,
    order_words,
    orders_words,
    own_shares_not_guarded_words,
    own_shares_turned_on_words,
    partly_guarded_words,
    sale_given_up_words,
    shares,
    ticker,
    trailing_stop_unknown_words,
)
from app.scheduler.market_data import LiveBrokerMarketDataProvider
from app.scheduler.models import (
    OutsideTrading,
    ScheduleRunStatus,
    StrategyRunSummary,
    StrategySchedule,
)
from app.scheduler.ownership import OwnershipService, SaleWaitsError
from app.scheduler.portfolio import RecordedPortfolio
from app.workflow.exit_signal import exit_urgency
from app.workflow.llm import LLMClient
from app.workflow.models import ExecutionPolicy, WorkflowGraph, WorkflowRunResult
from app.workflow.registry import PeakUnknown
from app.workflow.requirements import (
    referenced_symbols,
    runs_once_a_day,
    sells_only_own_shares,
)
from app.workflow.runner import WorkflowRunner

if TYPE_CHECKING:
    from app.notifications.outbox import DurableOutboxNotifier
    from app.radar.service import MarketRadarService
    from app.scheduler.account_history import AccountHistoryRecorder
    from app.scheduler.sleep_digest import SleepMorningDigestService
    from app.shadow.service import ShadowArenaService
    from app.watch.service import WatchService

logger = logging.getLogger(__name__)

_PEAK_UNKNOWN_TEXT: dict[str, str] = {
    PeakUnknown.NO_OPENING_ORDER: "이 앱에서 산 기록이 없음",
    PeakUnknown.HOLDING_NOT_EXPLAINED: "보유 수량이나 산 가격이 이 앱의 주문과 다름",
    PeakUnknown.ORDER_UNCONFIRMED: "아직 확인되지 않은 주문이 있음",
    PeakUnknown.PRICE_HISTORY_UNAVAILABLE: "지난 시세를 읽지 못함",
}
_OWN_SHARES_NOTICE = "own_shares_turned_on"
# Codes of `StrategySchedule.notices`, each followed by a symbol.
SHARES_NOT_GUARDED = "hand_bought_shares_not_guarded"
SALE_WITHHELD = "sale_withheld"
PARTLY_GUARDED = "partly_guarded"
SHARES_DISPUTED = "shares_disputed"
SALE_WAITS = "sale_waits"
SALE_GIVEN_UP = "sale_given_up"

# Texts of what is also sent, once per position. A notice code is its own kind of alert.
_PEAK_ALERT = "trailing_stop_unknown"
_UNPROTECTED_WORDS: dict[str, Callable[[str, str], tuple[str, str]]] = {
    _PEAK_ALERT: trailing_stop_unknown_words,
    SHARES_NOT_GUARDED: own_shares_not_guarded_words,
    PARTLY_GUARDED: partly_guarded_words,
}
_ALERT_TIMEOUT_SECONDS = 10.0
_RECONCILE_SECONDS = 60.0
# The external alarm is raised when the loop has not started a turn for so long.
_LOOP_STANDS_STILL = timedelta(minutes=5)

# One run per strategy, across processes too. A holder renews its lease, so a crash frees it soon.
_LEASE_SECONDS = 60.0
_LEASE_WAIT_SECONDS = 90.0
# A run that could not finish an exit is repeated after this long.
_FINISH_AGAIN = timedelta(minutes=5)
_MAX_FAILURES = 6

# How soon a sale that waits for the broker's list is tried again.
_WAITING_SALE = timedelta(seconds=30)

_POLICY_STRICTNESS: dict[ExecutionPolicy, int] = {
    ExecutionPolicy.AUTO: 0,
    ExecutionPolicy.APPROVAL_REQUIRED: 1,
    ExecutionPolicy.DRY_RUN: 2,
}


def effective_execution_policy(
    graph_policy: ExecutionPolicy, schedule_policy: ExecutionPolicy
) -> ExecutionPolicy:
    """Take the stricter of graph and schedule policies so AUTO never bypasses APPROVAL_REQUIRED."""
    if _POLICY_STRICTNESS[graph_policy] >= _POLICY_STRICTNESS[schedule_policy]:
        return graph_policy
    return schedule_policy


def _unprotected_messages(result: WorkflowRunResult) -> list[str]:
    return [
        f"trailing_stop_unknown:{symbol}:{reason}"
        for symbol, reason in sorted(result.unknown_peaks.items())
    ]


def _strategies_in(alert: dict[str, object]) -> list[str]:
    return str(cast(dict[str, str], alert["details"]).get("strategy_ids", "")).split(",")


def notices_after(
    before: Sequence[str], summary: StrategyRunSummary, finishing: Symbol | None
) -> tuple[str, ...]:
    """What the owner still has to know after a run, given what was known before it.

    A run that did not read the rule, such as one after the close, knows nothing new. The owner looks
    in the evening, so a stop that is off must still be named then. A run that halted knows only what
    it reports. A run that finishes the sale of one stock says nothing about the others.
    """
    if summary.status in ("skipped_market_closed", "blocked_kill_switch"):
        return tuple(before)
    if summary.status in ("halted_node_error", "error"):
        # Who sells is decided by each run, so a sale that waited before is not repeated from here.
        old = [n for n in before if not n.startswith(f"{SALE_WAITS}:")]
        return tuple(dict.fromkeys((*summary.notices, *old)))
    if finishing is None:
        return summary.notices
    kept = [notice for notice in before if notice.rpartition(":")[2] != finishing.ticker]
    return tuple(dict.fromkeys((*summary.notices, *kept)))


class StrategyBusyError(RuntimeError):
    """Another process runs this strategy, for example an old version during a deployment."""


def _schedule_hash(schedule_id: str) -> str:
    return hashlib.sha256(schedule_id.encode("utf-8")).hexdigest()[:12]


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
        account_history: AccountHistoryRecorder | None = None,
        watches: WatchService | None = None,
        heartbeat_ping_url: str = "",
        tick_seconds: float = 5.0,
        outbox_seconds: float = 30.0,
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
        self._account_history = account_history
        self._watches = watches
        self._heartbeat_ping_url = heartbeat_ping_url.strip()
        self._tick_seconds = max(0.05, tick_seconds)
        self._outbox_seconds = max(0.05, outbox_seconds)
        self._reconcile_interval = max(1.0, reconcile_interval_seconds)
        self._last_reconcile_mono = 0.0
        self._last_heartbeat_utc: datetime | None = None
        self._stop_event: asyncio.Event | None = None
        self._task: asyncio.Task[None] | None = None
        self._beside: list[asyncio.Task[None]] = []
        self._locks: dict[str, asyncio.Lock] = {}
        self._strategy_locks: dict[str, asyncio.Lock] = {}
        self._process = uuid.uuid4().hex
        self._finished_at: dict[tuple[str, str], datetime] = {}
        self._given_up: set[tuple[str, str]] = set()
        self._ownership = OwnershipService(store, broker, self._market_data.history, self._notifier)
        execution.sale_guard = self._ownership

    @property
    def is_running(self) -> bool:
        return self._task is not None and not self._task.done()

    @property
    def ownership(self) -> OwnershipService:
        return self._ownership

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
        await self.recover()
        self._stop_event = asyncio.Event()
        self._task = asyncio.create_task(self._loop(), name="signalloom-strategy-scheduler")
        self._beside = [
            asyncio.create_task(self._repeat(what, seconds, work), name=f"signalloom-{what}")
            for what, seconds, work in self._work_beside()
        ]

    async def recover(self) -> None:
        """Take over what the last process left behind. Call before the first run."""
        # A daily run that a restart cut off may run again, because it counts what it had ordered.
        await self._store.release_unfinished_daily_claims()
        await self._store.mark_interrupted_orders_unknown()
        await self._report_unconfirmed()
        await self._report_own_shares_upgrade()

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
        # What is cut off here is done after the next start. An alert is still in the database.
        if self._beside:
            await asyncio.wait(self._beside, timeout=1.0)
        for task in self._beside:
            task.cancel()
        if self._beside:
            await asyncio.wait(self._beside)
        self._beside = []
        if self._watches is not None:
            await self._watches.stop()

    async def _repeat(self, what: str, seconds: float, work: Callable[[], Awaitable[object]]) -> None:
        """Do `work` now and then until the scheduler stops. A failure ends only that turn."""
        assert self._stop_event is not None
        while not self._stop_event.is_set():
            try:
                await work()
            except Exception:
                logger.exception("Unhandled error: %s", what)
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._stop_event.wait(), timeout=seconds)

    def _work_beside(self) -> list[tuple[str, float, Callable[[], Awaitable[object]]]]:
        """Everything that no stop needs, each in a task of its own: name, pause, and work.

        The broker's list, a model or a website can take minutes. None of them may hold up the loop.
        """
        work: list[tuple[str, float, Callable[[], Awaitable[object]]]] = [
            ("shares", 60.0, self.check_shares), ("pruning", 3600.0, self._prune),
        ]  # fmt: skip
        if self._outbox_notifier is not None:
            work.append(("alert-outbox", self._outbox_seconds, self._drain_outbox))
        if self._watches is not None:
            work.append(("watches", self._tick_seconds, self._watches.tick))
        if self._account_history is not None:
            work.append(("account-history", 60.0, self._record_account))
        if self._radar is not None:
            work.append(("radar", 60.0, self._tick_radar))
        if self._shadow_service is not None:
            work.append(("shadow", 60.0, self._tick_shadow))
        if self._sleep_digest is not None:
            work.append(("digest", 60.0, self._send_digest))
        if self._heartbeat_ping_url:
            work.append(("heartbeat-ping", 60.0, self._ping))
        return work

    async def _drain_outbox(self) -> None:
        assert self._outbox_notifier is not None
        await self._outbox_notifier.drain_due(datetime.now(UTC))

    async def _prune(self) -> None:
        await self._store.prune_receipts()
        await self._store.prune_operational_history()

    async def _record_account(self) -> None:
        assert self._account_history is not None
        await self._account_history.maybe_record(datetime.now(UTC))

    async def _tick_radar(self) -> None:
        assert self._radar is not None
        await self._radar.tick_scheduled_work(now_utc=datetime.now(UTC))

    async def _tick_shadow(self) -> None:
        assert self._shadow_service is not None
        for arena in await self._shadow_service.list_arenas(limit=20):
            if arena.status == "active":
                await self._shadow_service.tick_arena(arena.arena_id, now_utc=datetime.now(UTC))

    async def _send_digest(self) -> None:
        assert self._sleep_digest is not None
        await self._sleep_digest.maybe_run_morning_digest(datetime.now(UTC))

    async def _ping(self) -> None:
        """Only while the loop turns, so a stop that is not evaluated raises the external alarm."""
        beat = self._last_heartbeat_utc
        if beat is None or datetime.now(UTC) - beat > _LOOP_STANDS_STILL:
            return
        async with httpx.AsyncClient(timeout=5.0) as client:
            await client.get(self._heartbeat_ping_url)

    async def _reconcile(self) -> None:
        # What is cut off here starts again at the next turn. Every order it had read is stored.
        async with asyncio.timeout(_RECONCILE_SECONDS):
            await self._execution.reconcile_open_orders()

    async def _loop(self) -> None:
        """What stops need, and nothing else: see `_work_beside`."""
        assert self._stop_event is not None
        while not self._stop_event.is_set():
            self._last_heartbeat_utc = datetime.now(UTC)
            now_mono = time.monotonic()
            work: list[Callable[[], Awaitable[object]]] = []
            # Reconcile open orders BEFORE evaluating due schedules (P0-01)
            if (
                self._last_reconcile_mono == 0.0
                or now_mono - self._last_reconcile_mono >= self._reconcile_interval
            ):
                self._last_reconcile_mono = now_mono
                # The follow-up also reports what a failed reconciliation leaves open.
                work += [self._reconcile, self._execution.follow_up_exits]
            work += [self.finish_exits, self._execution.expire_stale_approvals, self.tick_due_schedules]
            for step in work:
                try:
                    await step()
                except Exception:
                    logger.exception("Unhandled error in the strategy loop: %r", step)
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._stop_event.wait(), timeout=self._tick_seconds)

    async def check_shares(self, *, now_utc: datetime | None = None) -> None:
        """Between the runs: read the broker's order list, tell the owner at once when a stop can no
        longer sell all its shares, and once a day that a stock is traded outside the app."""
        now = (now_utc or datetime.now(UTC)).astimezone(UTC)
        trading: list[tuple[StrategySchedule, WorkflowGraph]] = []
        for sched in readable(await self._store.list_enabled_schedules(), StrategySchedule.model_validate, "schedule"):
            graph = await self.graph_of(sched.workflow_id)
            if (
                graph is not None
                and sells_only_own_shares(graph)
                and effective_execution_policy(graph.execution_policy, sched.execution_policy)
                is not ExecutionPolicy.DRY_RUN
            ):
                trading.append((sched, graph))
        watched = {
            symbol
            for _, graph in trading
            for symbol in referenced_symbols(graph)
            if is_regular_market_open(symbol.exchange, now)
        }
        if isinstance(self._broker, OrderFillProvider) and watched:
            await self._ownership.read_lists(watched, now)
            await self._ownership.report_lists(now)
        for sched, graph in trading:
            # Reading the list may have taken a while.
            now = (now_utc or datetime.now(UTC)).astimezone(UTC)
            try:
                await self._ownership.check(sched.schedule_id, sched.name, graph, now)
            except Exception:
                logger.exception("Could not check the shares of schedule %s", sched.schedule_id)

    async def confirm_start(self, workflow_id: str, policy: ExecutionPolicy, *, confirmed: bool) -> None:
        """Before a strategy starts to trade: the owner knows that others trade its stocks.

        A dry run sends no orders. Without an answer from the broker the owner has to confirm too.
        """
        graph = await self.graph_of(workflow_id)
        if (
            confirmed
            or graph is None
            or effective_execution_policy(graph.execution_policy, policy) is ExecutionPolicy.DRY_RUN
            or not isinstance(self._broker, OrderFillProvider)
        ):
            return
        stocks = await self._ownership.outside_trading(graph, datetime.now(UTC))
        if stocks is None:
            raise OutsideTradingUnconfirmedError(OUTSIDE_UNKNOWN_KO, [])
        if stocks:
            raise OutsideTradingUnconfirmedError(
                OUTSIDE_TRADING_KO, [OutsideTrading.of(s).model_dump(mode="json") for s in stocks]
            )

    async def confirm_change(self, graph: WorkflowGraph) -> None:
        """Before a rule is saved that runs already: a change that would sell shares or trade stocks
        for the first time is a start, and a start on a shared stock is asked about there."""
        before = await self.graph_of(graph.id)
        if before is None or not isinstance(self._broker, OrderFillProvider):
            return
        for row in await self._store.list_enabled_schedules():
            if row["workflow_id"] != graph.id:
                continue
            policy = ExecutionPolicy(str(row["execution_policy"]))
            if effective_execution_policy(graph.execution_policy, policy) is ExecutionPolicy.DRY_RUN:
                continue
            starts = (
                effective_execution_policy(before.execution_policy, policy) is ExecutionPolicy.DRY_RUN
                or (sells_only_own_shares(before) and not sells_only_own_shares(graph))
                or not set(referenced_symbols(graph)) <= set(referenced_symbols(before))
            )
            if starts and await self._ownership.outside_trading(graph, datetime.now(UTC)) != []:
                raise PauseBeforeChangeError(
                    "이 전략은 지금 실행 중이고, 바꾼 규칙이 거래할 종목은 앱 밖에서도 거래되거나 그런지 확인하지 "
                    "못했습니다. 운용 탭에서 먼저 멈춘 뒤 저장하고, 다시 시작할 때 확인하세요."
                )

    async def state_own_shares(
        self, workflow_id: str, symbol: Symbol, shares: Decimal, *, seen: str
    ) -> Sequence[ShareStatus]:
        async with self._only_run_of(workflow_id):
            return await self._ownership.state_shares(
                workflow_id, symbol, shares, datetime.now(UTC), seen=seen
            )

    async def graph_of(self, workflow_id: str) -> WorkflowGraph | None:
        raw = await self._store.get_workflow_json(workflow_id)
        graphs = readable([raw] if raw is not None else [], WorkflowGraph.model_validate_json, "workflow")
        return graphs[0] if graphs else None

    async def tick_due_schedules(
        self, *, now_utc: datetime | None = None
    ) -> list[StrategyRunSummary]:
        """Evaluate ALL enabled schedules whose interval has elapsed with per-schedule isolation (P1-08)."""
        now = (now_utc or datetime.now(UTC)).astimezone(UTC)
        rows = await self._store.list_enabled_schedules()
        summaries: list[StrategyRunSummary] = []

        # One schedule that cannot be read must not stop the others.
        for sched in readable(rows, StrategySchedule.model_validate, "schedule"):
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
        by_hand: bool = False,
        finishing: Symbol | None = None,
    ) -> StrategyRunSummary:
        """Execute one persisted schedule safely under a per-schedule lock.

        `by_hand`: a person asked for this run, which also permits a sale that they cancelled.
        `finishing`: the run only sells this stock, whose sale ended or had to wait.
        """
        lock = self._locks.setdefault(schedule_id, asyncio.Lock())
        async with lock:
            raw = await self._store.get_schedule(schedule_id)
            if raw is None:
                raise KeyError(f"Schedule not found: {schedule_id!r}")
            async with self._only_run_of(str(raw["workflow_id"])) as lease:
                try:
                    return await self._execute_locked(
                        schedule_id, now_utc=now_utc, force=force, by_hand=by_hand,
                        finishing=finishing, lease=lease,
                    )  # fmt: skip
                finally:
                    # A run that was halted, blocked or cut off decided nothing, so its trading
                    # date is free again. What it did order is left alone by the next run.
                    await self._store.release_unfinished_daily_claims(schedule_id)

    @asynccontextmanager
    async def _only_run_of(self, strategy_id: str) -> AsyncIterator[str]:
        """Hold the strategy from reading its shares until its orders are stored.

        Two runs at once would both sell the same shares, and the second sale would take somebody
        else's. Yields the name under which the lease is held.
        """
        owner = f"{self._process}:{uuid.uuid4().hex}"

        async def renew() -> None:
            while True:
                await asyncio.sleep(_LEASE_SECONDS / 4)
                with contextlib.suppress(Exception):
                    await self._store.keep_lease(strategy_id, owner, seconds=_LEASE_SECONDS)

        async with self._strategy_locks.setdefault(strategy_id, asyncio.Lock()):
            deadline = time.monotonic() + _LEASE_WAIT_SECONDS
            while not await self._store.take_lease(strategy_id, owner, seconds=_LEASE_SECONDS):
                if time.monotonic() >= deadline:
                    raise StrategyBusyError(f"Strategy {strategy_id!r} runs in another process.")
                await asyncio.sleep(0.5)
            renewal = asyncio.create_task(renew(), name="signalloom-strategy-lease")
            try:
                yield owner
            finally:
                renewal.cancel()
                await asyncio.wait({renewal})
                await self._store.release_lease(strategy_id, owner)

    async def finish_exits(self, *, now_utc: datetime | None = None) -> list[StrategyRunSummary]:
        """Run the strategies again whose sale ended, was refused or had to wait.

        The run computes the sale from the orders and the account as they are now, so repeating it
        after a crash or beside a planned run sells nothing twice. The full stop only delays it.
        """
        now = (now_utc or datetime.now(UTC)).astimezone(UTC)
        ended = await self._store.list_unfinished_exits(
            mode=self._broker.mode, since=now - timedelta(days=1)
        )
        waiting = [
            (str(row["schedule_id"]), str(row["workflow_id"]), Symbol.parse(notice.split(":", 1)[1]))
            for row in await self._store.list_enabled_schedules()
            for notice in cast(list[str], row["notices"])
            if notice.startswith(f"{SALE_WAITS}:")
        ]
        if not (ended or waiting) or (await self._store.get_kill_switch()).active:
            return []
        summaries: list[StrategyRunSummary] = []
        done: set[tuple[str, str]] = set()
        for order in ended:
            exchange, key = order.symbol.exchange, order.idempotency_key
            if not is_strategy_sale(order) or exchange_trading_date(
                exchange, order.created_at_utc
            ) != exchange_trading_date(exchange, now):
                continue
            exit_of = (order.strategy_id, order.symbol.ticker)
            if exit_of in done:
                # The newest sale of this stock speaks for the earlier ones.
                await self._store.mark_decided_again(key)
                continue
            done.add(exit_of)
            # A refusal is repeated soon enough by asking again after a pause, and not all day.
            refused = order.status is OrderStatus.REJECTED and order.rejection_reason != NOT_AT_BROKER
            tried = self._finished_at.get(exit_of) or (order.created_at_utc if refused else None)
            if not is_regular_market_open(exchange, now) or (
                tried is not None and now - tried < _FINISH_AGAIN
            ):
                continue
            if (refused or is_cancelled_elsewhere(order)) and await self._failures_today(
                order.strategy_id, order.symbol, now
            ) > _MAX_FAILURES:
                await self._store.mark_decided_again(key)
                await self._report_given_up(order.strategy_id, order.symbol, now, refused=refused)
                continue
            self._finished_at[exit_of] = now
            schedule_id = await self._schedule_of(order)
            if schedule_id is None:
                await self._store.mark_decided_again(key)
                await self._report_abandoned(order, now, "전략이 멈춰 있어 나머지를 파는 곳이 없습니다. 직접 파세요.")
                continue
            summary = await self._finish(schedule_id, order.symbol, now)
            if summary is None:
                continue
            summaries.append(summary)
            waits = f"{SALE_WAITS}:{order.symbol.canonical}" in summary.notices
            if summary.halted_reason is None or summary.orders_submitted or summary.orders_rejected:
                # A refused sale of this run is an unfinished exit of its own.
                await self._store.mark_decided_again(key)
                if not summary.orders_rejected:
                    self._finished_at.pop(exit_of, None)
                    if not (summary.orders_submitted or waits or summary.intents_emitted):
                        await self._report_abandoned(
                            order, now, "전략이 다시 판단했고 지금은 나머지를 팔지 않습니다."
                        )
        for schedule_id, strategy_id, symbol in waiting:
            exit_of = (strategy_id, symbol.ticker)
            tried = self._finished_at.get(exit_of)
            if (
                exit_of in done
                or not is_regular_market_open(symbol.exchange, now)
                or (tried is not None and now - tried < _WAITING_SALE)
            ):
                continue
            self._finished_at[exit_of] = now
            summary = await self._finish(schedule_id, symbol, now)
            if summary is not None:
                summaries.append(summary)
        return summaries

    async def _finish(self, schedule_id: str, symbol: Symbol, now: datetime) -> StrategyRunSummary | None:
        try:
            return await self.execute_schedule(schedule_id, now_utc=now, finishing=symbol)
        except Exception:
            logger.exception("Schedule %s failed while finishing an exit", schedule_id)
            return None

    async def _failures_today(self, strategy_id: str, symbol: Symbol, now: datetime) -> int:
        """Sales that the broker refused or somebody else cancelled."""
        exchange = symbol.exchange
        return sum(
            other.strategy_id == strategy_id
            and other.side is OrderSide.SELL
            and (other.status is OrderStatus.REJECTED or is_cancelled_elsewhere(other))
            and exchange_trading_date(exchange, other.created_at_utc)
            == exchange_trading_date(exchange, now)
            for other in await self._store.list_position_orders(symbol, mode=self._broker.mode)
        )

    async def _schedule_of(self, order: OrderRecord) -> str | None:
        """The schedule that sent the order, unless it was switched off since."""
        rows = [
            row
            for row in await self._store.list_schedules(limit=1000)
            if row["workflow_id"] == order.strategy_id
        ]
        sender = order.run_id[3:15]
        rows.sort(key=lambda row: _schedule_hash(str(row["schedule_id"])) != sender)
        for row in rows:
            started_by_hand = (
                order.run_id.startswith(FORCED_RUN)
                and _schedule_hash(str(row["schedule_id"])) == sender
            )
            if row["enabled"] or started_by_hand:
                return str(row["schedule_id"])
        return None

    async def _execute_locked(
        self,
        schedule_id: str,
        *,
        now_utc: datetime | None,
        force: bool,
        by_hand: bool,
        finishing: Symbol | None,
        lease: str,
    ) -> StrategyRunSummary:
        now = (now_utc or datetime.now(UTC)).astimezone(UTC)
        raw_sched = await self._store.get_schedule(schedule_id)
        if raw_sched is None:
            raise KeyError(f"Schedule not found: {schedule_id!r}")
        sched = StrategySchedule.model_validate(raw_sched)
        # Deterministic <=64-char run_id bound to schedule time bucket so restarts cannot duplicate orders (P0-01, P2-02)
        sched_hash = _schedule_hash(sched.schedule_id)
        bucket_epoch = int(now.timestamp()) // max(1, sched.interval_seconds)
        raw_wf = await self._store.get_workflow_json(sched.workflow_id)
        graph = WorkflowGraph.model_validate_json(raw_wf) if raw_wf is not None else None
        once_a_day = graph is not None and runs_once_a_day(graph)
        policy = (
            effective_execution_policy(graph.execution_policy, sched.execution_policy)
            if graph is not None
            else sched.execution_policy
        )
        # Asking for a run does not make a second one of a daily strategy safe. A dry run places no
        # orders. Every other run counts the open orders, so it can be repeated.
        claims = finishing is None and (
            not (force or by_hand) or (once_a_day and policy is not ExecutionPolicy.DRY_RUN)
        )
        if finishing is not None:
            run_id = f"{FINISHING_RUN}{sched_hash}-{finishing.ticker[:12]}-{int(now.timestamp())}"
        elif not claims:
            run_id = f"{FORCED_RUN}{sched_hash}-{int(now.timestamp())}"
        else:
            if graph is not None and once_a_day:
                symbols = referenced_symbols(graph)
                if sched.market_hours_only and not self._any_market_open(symbols, now):
                    # Neither claimed nor recorded, so the next tick tries again: a recorded skip
                    # would push a daily interval to the same closed hour of the next day.
                    return StrategyRunSummary(
                        run_id=f"{SCHEDULED_RUN}{sched_hash}-waiting",
                        workflow_id=sched.workflow_id,
                        schedule_id=sched.schedule_id,
                        mode=self._broker.mode,
                        execution_policy=sched.execution_policy,
                        as_of_utc=now,
                        status="skipped_market_closed",
                        intents_emitted=0,
                        orders_submitted=0,
                        orders_rejected=0,
                        messages=("Waiting for regular market hours.",),
                    )
                # One occurrence per trading date, whatever the interval. Negative, so that it never
                # equals an interval bucket.
                bucket_epoch = -exchange_trading_date(symbols[0].exchange, now).toordinal()
            run_id = f"{SCHEDULED_RUN}{sched_hash}-{bucket_epoch}"
            claimed = await self._store.claim_schedule_occurrence(
                sched.schedule_id, bucket_epoch, run_id
            )
            if not claimed and by_hand:
                cancelled = await self._sale_cancelled_today(graph, now)
                if cancelled is not None:
                    return await self._execute_locked(
                        schedule_id, now_utc=now, force=force, by_hand=True, finishing=cancelled.symbol,
                        lease=lease,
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
                        "This strategy trades once per trading date and has already run today."
                        if once_a_day
                        else "Skipped duplicate execution: this scheduled interval occurrence was already claimed.",
                    ),
                )

        if graph is None:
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
            await self._persist_outcome(sched, summary, finishing=finishing)
            return summary

        effective_policy = policy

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
            await self._persist_outcome(sched, summary, finishing=finishing)
            return summary

        # 2. DST-aware KR/US regular market hours check (B.2)
        if sched.market_hours_only and not force:
            symbols = referenced_symbols(graph)
            if symbols and not self._any_market_open(symbols, now):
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
                await self._persist_outcome(sched, summary, finishing=finishing)
                return summary

        own_shares = sells_only_own_shares(graph)
        if not own_shares:
            await self._ownership.records.forget_status(graph.id)
        # 3. Execute WorkflowGraph DAG with historical daily cache + live quote overlay
        wf_result = await self._runner.run(
            graph,
            run_id=run_id,
            mode=self._broker.mode,
            as_of_utc=now,
            market=self._market_data,
            portfolio=RecordedPortfolio(
                self._broker,
                self._store,
                self._market_data.history,
                sends_orders=effective_policy is ExecutionPolicy.AUTO,
                own_shares=own_shares,
            ),
            llm=self._llm,
        )

        # 4. Enforce ExecutionPolicy (DRY_RUN / APPROVAL_REQUIRED / AUTO). A halted run holds only
        # the sales that do not depend on the failure.
        intents = wf_result.intents
        if finishing is not None:
            intents = tuple(
                intent
                for intent in intents
                if intent.side is OrderSide.SELL
                and intent.symbol.ticker == finishing.ticker
                and intent.symbol.exchange.currency == finishing.exchange.currency
            )
        withheld: list[str] = []
        waiting = wf_result.waiting_sales
        if not by_hand and effective_policy is not ExecutionPolicy.DRY_RUN:
            intents, withheld = await self._without_cancelled_sales(intents, now)
        # The rule wants a sale that is not sent. Its record must not call it an order.
        held_back = withheld[0].partition(":")[0] if withheld and not intents else None
        orders_submitted = 0
        orders_rejected = 0
        msgs: list[str] = []
        status_val: ScheduleRunStatus
        receipt_outcome: DecisionOutcome | None = None
        receipt_reason: ReasonCode | None = None
        if held_back is not None:
            receipt_outcome = DecisionOutcome.HOLD_POSITION_UNCHANGED
            receipt_reason = ReasonCode.CONDITION_NOT_MET
        # The order that the receipt of this run is about: the first one sent, else the first refused.
        first_sent: OrderIntent | None = None
        first_refused: OrderIntent | None = None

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
                        title=f"신호만 기록: {sched.name}"[:160],
                        message=f"{orders_words((i.side, i.symbol, i.quantity) for i in intents)}. 주문은 보내지 않았습니다."[:2000],
                        details={"schedule_id": sched.schedule_id, "mode": self._broker.mode.value},
                        occurred_at_utc=now,
                    )
                )
        elif effective_policy == ExecutionPolicy.APPROVAL_REQUIRED:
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
                        title=f"승인 필요: {sched.name}"[:160],
                        message=f"{orders_words((i.side, i.symbol, i.quantity) for i in intents)}. 앱의 오늘 화면에서 승인하거나 거절하세요."[:2000],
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
                    if intent.side is OrderSide.SELL:
                        await self._execution.cancel_open_buys(
                            intent.strategy_id, intent.symbol, now_utc=now
                        )
                    record = await self._execution.process_intent(
                        intent, now_utc=now, channel=ExecutionChannel.SCHEDULER, lease_owner=lease
                    )
                    if record.status == OrderStatus.REJECTED:
                        # A replayed intent returns its stored refusal.
                        raise BrokerRejectedError(record.rejection_reason or "previously rejected")
                    orders_submitted += 1
                    first_sent = first_sent or intent
                    msgs.append(
                        f"Submitted {record.side.value.upper()} {record.symbol.canonical} qty={record.quantity} ({record.status.value})"
                    )
                except (RiskRejectedError, KillSwitchActiveError, BrokerError) as exc:
                    orders_rejected += 1
                    if isinstance(exc, SaleWaitsError):
                        waiting.append(intent.symbol.canonical)
                    msgs.append(f"Rejected {intent.symbol.canonical}: {exc}")
                    if first_refused is None:
                        first_refused = intent
                        held_back = held_back_by(exc)
                        receipt_outcome, receipt_reason = (
                            (DecisionOutcome.HOLD_POSITION_UNCHANGED, ReasonCode.CONDITION_NOT_MET)
                            if held_back is not None
                            else outcome_of_refused_order(exc)
                        )
            if orders_submitted:
                receipt_outcome = receipt_reason = held_back = None

        halted = wf_result.halted_reason
        explained = ""
        if halted is not None:
            status_val = "halted_node_error"
            cause = next((r.error for r in wf_result.node_records if r.error), None)
            explained = f"{halted}: {cause}" if cause else halted
            msgs.insert(0, f"Workflow halted: {explained}")
        if halted is None or intents:
            wf_receipt, wf_evidence = build_workflow_receipt(
                wf_result,
                intent=first_sent or first_refused,
                schedule_id=sched.schedule_id,
                channel=ExecutionChannel.SCHEDULER,
                execution_policy=effective_policy,
                graph=graph,
                outcome_override=receipt_outcome,
                reason_override=receipt_reason,
                reason_params_override={"detail": held_back} if held_back is not None else None,
            )
            await self._store.save_receipt_with_coalescing(wf_receipt, evidence=wf_evidence)

        if effective_policy is ExecutionPolicy.DRY_RUN:
            waiting = []
        notices = (
            *withheld,
            *(f"{SALE_WAITS}:{symbol}" for symbol in dict.fromkeys(waiting)),
            *await self._share_notices(graph.id, wf_result),
        )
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
            halted_reason=halted,
            messages=(*msgs, *withheld, *_unprotected_messages(wf_result)),
            notices=notices,
        )
        await self._persist_outcome(sched, summary, finishing=finishing)
        if claims and not (once_a_day and halted is not None):
            await self._store.complete_schedule_claim(
                sched.schedule_id, bucket_epoch, status=summary.status
            )
        if halted is not None:
            await self._notifier.send(
                AlertEvent(
                    kind="schedule_halted",
                    severity=AlertSeverity.WARNING,
                    title=f"전략을 확인하지 못함: {sched.name}"[:160],
                    message="규칙을 끝까지 계산하지 못해 주문하지 않았습니다. 어디서 막혔는지는 앱의 판단 기록에 있습니다.",
                    details={"schedule_id": sched.schedule_id, "workflow_id": graph.id},
                    occurred_at_utc=now,
                )
            )
        await self._report_unprotected(sched, wf_result, notices)
        return summary

    async def _without_cancelled_sales(
        self, intents: tuple[OrderIntent, ...], now: datetime
    ) -> tuple[tuple[OrderIntent, ...], list[str]]:
        """Leave out a sale that a person cancelled here in this session, or that others cancelled
        too often, unless it got more urgent. The notices say which."""
        kept: list[OrderIntent] = []
        notices: list[str] = []
        for intent in intents:
            last = (
                await self._last_sale_today(intent.strategy_id, intent.symbol, now)
                if intent.side is OrderSide.SELL
                else None
            )
            if last is None or exit_urgency(intent.rationale) > exit_urgency(last.rationale):
                kept.append(intent)
            elif is_cancelled_here(last):
                notices.append(f"{SALE_WITHHELD}:{intent.symbol.canonical}")
            elif (
                is_cancelled_elsewhere(last)
                and await self._failures_today(intent.strategy_id, intent.symbol, now) > _MAX_FAILURES
            ):
                notices.append(f"{SALE_GIVEN_UP}:{intent.symbol.canonical}")
            else:
                kept.append(intent)
        return tuple(kept), notices

    async def _last_sale_today(
        self, strategy_id: str, symbol: Symbol, now: datetime
    ) -> OrderRecord | None:
        today = exchange_trading_date(symbol.exchange, now)
        orders = await self._store.list_position_orders(symbol, mode=self._broker.mode)
        return next(
            (
                order
                for order in reversed(orders)
                if order.strategy_id == strategy_id
                and order.side is OrderSide.SELL
                and exchange_trading_date(symbol.exchange, order.created_at_utc) == today
            ),
            None,
        )

    async def _sale_cancelled_today(
        self, graph: WorkflowGraph | None, now: datetime
    ) -> OrderRecord | None:
        if graph is None:
            return None
        for symbol in referenced_symbols(graph):
            last = await self._last_sale_today(graph.id, symbol, now)
            if last is not None and is_cancelled_here(last):
                return last
        return None

    async def _share_notices(self, workflow_id: str, result: WorkflowRunResult) -> list[str]:
        """Shares that no stop of this strategy protects."""
        upgraded = workflow_id in await self._store.list_own_shares_upgrades()
        statuses = {s.symbol: s for s in await self._ownership.records.statuses(workflow_id)}
        found = [f"{SHARES_DISPUTED}:{s}" for s, status in statuses.items() if status.reason == "outside_sale"]
        for symbol, guarded in sorted(result.guarded_parts.items()):
            if guarded:
                if symbol in statuses and statuses[symbol].reason:
                    continue  # The account may hold no more than it bought. The dispute says what is not guarded.
                found.append(f"{PARTLY_GUARDED}:{symbol}")
            elif upgraded and symbol not in statuses:
                # A strategy that guarded the shares for their owner until the upgrade stopped that.
                found.append(f"{SHARES_NOT_GUARDED}:{symbol}")
        return found

    async def _report_unconfirmed(self) -> None:
        """Also those of before: the last process may have died before its alert went out."""
        for order in await self._store.list_reconcilable_orders(mode=self._broker.mode):
            if order.status is not OrderStatus.UNKNOWN_SUBMIT or order.broker_order_id is not None:
                continue
            await self._notifier.send(
                AlertEvent(
                    kind="order_unknown_submit",
                    severity=AlertSeverity.CRITICAL,
                    title=f"접수 확인 안 됨: {order_words(order.side, order.symbol, order.quantity)}",
                    message=(
                        "주문을 보내는 중에 앱이 꺼졌습니다. 접수됐는지 증권사 주문 목록에서 찾고 있습니다."
                    ),
                    details={"idempotency_key": order.idempotency_key[:12]},
                    occurred_at_utc=datetime.now(UTC),
                )
            )

    async def _report_own_shares_upgrade(self) -> None:
        """Tell the user that saved strategies now sell only the shares they bought.

        It counts as told once a channel took it or the app showed it (`POST /owner-notices/seen`).
        """
        try:
            await self.settle_own_shares_notice()
            kept = {key for alert in await self._own_shares_alerts() for key in _strategies_in(alert)}
            untold = await self._store.list_own_shares_upgrades(untold_only=True)
            names = {key: name for key, name in untold.items() if key not in kept}
            if not names:
                return
            title, message = own_shares_turned_on_words(list(names.values()))
            event = AlertEvent(
                kind=_OWN_SHARES_NOTICE,
                severity=AlertSeverity.WARNING,
                title=title,
                message=message,
                details={"strategy_ids": ",".join(names)},
                occurred_at_utc=datetime.now(UTC),
            )

            before = len(await self._own_shares_alerts())
            await self._notifier.send(event)
            if len(await self._own_shares_alerts()) == before:
                # A plain notifier keeps nothing. It has the message.
                await self._store.mark_own_shares_told(names)
            await self.settle_own_shares_notice()
        except Exception:
            logger.exception("Could not report the new setting of saved strategies")

    async def _own_shares_alerts(self) -> list[dict[str, object]]:
        alerts = await self._store.list_alerts(limit=1000)
        return [alert for alert in alerts if alert["kind"] == _OWN_SHARES_NOTICE]

    async def settle_own_shares_notice(self) -> None:
        """Mark the strategies as told whose notice arrived or was seen."""
        for alert in await self._own_shares_alerts():
            if alert["status"] == "delivered" or alert["seen_at_utc"]:
                await self._store.mark_own_shares_told(_strategies_in(alert))

    async def _report_given_up(self, strategy_id: str, symbol: Symbol, now: datetime, *, refused: bool) -> None:
        """A planned run still tries a refused sale. One that others keep cancelling waits for a person."""
        today = (strategy_id, f"{symbol.canonical}:{exchange_trading_date(symbol.exchange, now)}")
        if today in self._given_up:
            return
        self._given_up.add(today)
        title, message = sale_given_up_words(symbol, _MAX_FAILURES, refused=refused)
        await self._notifier.send(
            AlertEvent(
                kind=SALE_GIVEN_UP,
                severity=AlertSeverity.CRITICAL,
                title=title,
                message=message,
                details={"strategy_id": strategy_id, "symbol": symbol.canonical},
                occurred_at_utc=now,
            )
        )

    async def _report_abandoned(self, order: OrderRecord, now: datetime, why: str) -> None:
        await self._notifier.send(
            AlertEvent(
                kind="exit_unfilled",
                severity=AlertSeverity.CRITICAL,
                title=f"다 팔리지 않고 끝남: {order_words(order.side, order.symbol, order.quantity)}",
                message=f"{shares(order.quantity)}주 중 {shares(order.filled_qty)}주가 팔렸습니다. {why}",
                details={"idempotency_key": order.idempotency_key[:12]},
                occurred_at_utc=now,
            )
        )

    async def _report_unprotected(
        self, sched: StrategySchedule, result: WorkflowRunResult, notices: Sequence[str]
    ) -> None:
        """Alert once per position and reason that a stop or an exit cannot work.

        A trailing stop is reported again if its peak was known in between.

        Runs after the orders and never raises.
        """
        mode = self._broker.mode
        try:
            async with asyncio.timeout(_ALERT_TIMEOUT_SECONDS):
                reported = await self._store.list_trailing_stop_alerts(mode)
                await self._ownership.report(
                    result.workflow_id, sched.name, result.as_of_utc,
                    waiting=[n.split(":", 1)[1] for n in notices if n.startswith(SALE_WAITS)],
                )  # fmt: skip
                unknown = set(result.unknown_peaks.items())
                for notice in notices:
                    code, symbol = notice.split(":", 1)
                    if code in _UNPROTECTED_WORDS:
                        unknown.add((symbol, code))
                if not reported and not unknown:
                    return
                account = await self._broker.get_account_snapshot()
                held = {position.symbol.canonical for position in account.positions}
                for symbol in {symbol for symbol, _ in reported}:
                    if symbol not in held or symbol in result.known_peaks:
                        await self._store.clear_trailing_stop_alerts(mode, symbol)
                new = [
                    (symbol, reason)
                    for symbol, reason in sorted(unknown)
                    if symbol in held and (symbol, reason) not in reported
                ]
                if not new:
                    return
                for kind, words in _UNPROTECTED_WORDS.items():
                    concerned = [
                        f"{ticker(sym)}: {_PEAK_UNKNOWN_TEXT[why]}" if why in _PEAK_UNKNOWN_TEXT else ticker(sym)
                        for sym, why in new
                        if (why if why in _UNPROTECTED_WORDS else _PEAK_ALERT) == kind
                    ]
                    if not concerned:
                        continue
                    title, message = words(sched.name, ", ".join(concerned))
                    await self._notifier.send(
                        AlertEvent(
                            kind=kind,
                            severity=AlertSeverity.WARNING,
                            title=title,
                            message=message,
                            details={
                                "schedule_id": sched.schedule_id, "strategy_id": result.workflow_id,
                                "mode": mode.value,
                            },
                            occurred_at_utc=result.as_of_utc,
                        )
                    )
                for symbol, reason in new:
                    await self._store.record_trailing_stop_alert(
                        mode, symbol, reason, alerted_at_utc=result.as_of_utc
                    )
        except Exception:
            logger.exception("Could not report trailing stops without a known peak")

    @staticmethod
    def _any_market_open(symbols: tuple[Symbol, ...], now: datetime) -> bool:
        return any(is_regular_market_open(symbol.exchange, now) for symbol in symbols)

    async def _persist_outcome(
        self, sched: StrategySchedule, summary: StrategyRunSummary, *, finishing: Symbol | None
    ) -> None:
        await self._store.save_workflow_run(
            run_id=summary.run_id,
            workflow_id=summary.workflow_id,
            mode=summary.mode,
            as_of_utc=summary.as_of_utc,
            status=summary.status,
            summary_json=summary.model_dump_json(),
        )
        notices = notices_after(sched.notices, summary, finishing)
        if finishing is not None:
            # A run that finishes an exit must not move the times of the planned runs.
            await self._store.set_schedule_notices(sched.schedule_id, notices)
            return
        error_note = summary.halted_reason
        if error_note is None and summary.orders_submitted == 0 and summary.orders_rejected > 0:
            error_note = "; ".join(summary.messages) if summary.messages else "order_rejected"
        await self._store.record_schedule_run(
            sched.schedule_id,
            run_at_utc=summary.as_of_utc,
            status=summary.status,
            error=error_note,
            notices=notices,
        )
