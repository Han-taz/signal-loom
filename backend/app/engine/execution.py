"""Stateful ExecutionEngine enforcing B.1, idempotency, and Kill Switch re-checks."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Sequence
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import Protocol

from app.brokers.base import BrokerAdapter, OrderFillProvider, StockOrderProvider
from app.db.share_records import ListState, ShareRecords
from app.db.store import INTERRUPTED, NOT_AT_BROKER, StateStore
from app.domain.errors import (
    BrokerAuthError,
    BrokerError,
    BrokerRateLimitError,
    BrokerRejectedError,
    KillSwitchActiveError,
    OrderResolutionError,
    RiskRejectedError,
)
from app.domain.models import (
    AccountSnapshot,
    ApprovalStatus,
    BrokerOrderAck,
    BrokerOrderFill,
    LimitOrderSpec,
    MarketOrderSpec,
    OrderIntent,
    OrderRecord,
    OrderSide,
    OrderStatus,
    PendingApproval,
    ReconciliationSummary,
    RiskRejected,
    Symbol,
    TradingMode,
)
from app.domain.receipts import (
    DecisionOutcome,
    DecisionReceipt,
    ExecutionChannel,
    ReasonCode,
)
from app.engine.market_calendar import MARKETS, market_of, market_timezone, session_end
from app.engine.market_hours import (
    exchange_trading_date,
    is_regular_market_open,
    session_open_utc,
)
from app.engine.order_pricing import order_for_exchange
from app.engine.receipt_builder import (
    build_intervention_event,
    build_order_risk_receipt,
    compute_receipt_id,
    refusal_words,
)
from app.engine.risk import RiskManager, compute_idempotency_key
from app.engine.risk_state import AccountRiskHydrator, compute_open_order_exposure
from app.engine.sleep_mode import (
    SleepModeStore,
    ensure_sleep_mode_schema,
    evaluate_sleep_guard,
)
from app.notifications.base import AlertEvent, AlertSeverity, CompositeNotifier, Notifier
from app.notifications.wording import MODE_WORD, SIDE_WORD, broker_words, order_words, shares
from app.workflow.exit_signal import ExitUrgency, exit_urgency
from app.workflow.models import ExecutionPolicy

_TERMINAL_ORDER_STATUSES = frozenset(
    {OrderStatus.FILLED, OrderStatus.CANCELLED, OrderStatus.REJECTED}
)
_ADOPTED_OUTCOMES = {
    OrderStatus.CANCELLED: DecisionOutcome.ORDER_CANCELLED,
    OrderStatus.REJECTED: DecisionOutcome.BROKER_REJECTED,
}
# The broker may list an order late. Until this has passed, its list proves nothing about an
# unconfirmed order. That it never arrived is only believed after `ListState.patience`.
_SUBMIT_SETTLE_TIME = timedelta(minutes=2)
# Allowed difference between our clock and the broker's order time. Keep it to seconds: an
# identical order placed by hand outside this window must not be taken for ours.
_SUBMIT_CLOCK_SLACK = timedelta(seconds=10)
_INTERRUPTED_REQUEST = timedelta(seconds=30)
# How long a cancel request waits for the shares filled before it. Reconciliation asks again later.
_FINAL_FILL_SECONDS = 10.0
# KIS restarts its order numbers every day, so a number identifies an order only near its own time.
_ORDER_NUMBER_REUSE = timedelta(hours=12)

# The list may call an order cancelled before it shows the last fills. Sold shares must not be sold
# again, so its count is final only this long after the cancellation, or later when the list has been
# slower than this in the last days.
_CANCEL_SETTLE_TIME = timedelta(seconds=60)
# Two complete lists this far apart must agree that an order never arrived.
_ABSENCE_PROOF = timedelta(seconds=60)

# Run IDs of the scheduler: a planned run, a run by hand, and a run that finishes an exit.
SCHEDULED_RUN, FORCED_RUN, FINISHING_RUN = "sc-", "sf-", "sr-"
STRATEGY_RUN_PREFIXES = (SCHEDULED_RUN, FORCED_RUN, FINISHING_RUN)
# A sale that has not filled after this long needs attention.
_EXIT_PATIENCE = timedelta(seconds=60)
# A price that keeps falling below every limit. After this many orders without a fill the owner hears
# it, and each next one waits twice as long, up to this.
_MISSED_LIMITS = 3
_LONGEST_EXIT_PATIENCE = timedelta(minutes=5)
# Reconciliation looks for the open orders of so many stocks one stock at a time.
_STOCKS_ONE_BY_ONE = 3
# Reconciliation settles the orders of earlier sessions in the first seconds of a session.
_UNSETTLED_PATIENCE = timedelta(minutes=5)
# KRX collects orders without trading in the last ten minutes and fills them all at the close.
_KR_CLOSING_AUCTION = timedelta(minutes=10)
# A strategy gone wild stops buying after this many orders of one day, or this many for each stock.
MAX_ORDERS_A_DAY, MAX_ORDERS_A_DAY_PER_STOCK = 20, 4
EXPIRED_WITH_SESSION = "expired_with_session"

logger = logging.getLogger(__name__)


def _is_in_session(order: OrderRecord, now: datetime) -> bool:
    """The order belongs to a session that is open now. Later ones know nothing of it."""
    exchange = order.symbol.exchange
    return exchange_trading_date(exchange, order.created_at_utc) == exchange_trading_date(
        exchange, now
    ) and is_regular_market_open(exchange, now)


def day_start_utc(symbol: Symbol, now: datetime) -> datetime:
    """Midnight of the exchange's current date. Orders expire with it."""
    exchange = symbol.exchange
    zone = market_timezone(market_of(exchange))
    return datetime.combine(exchange_trading_date(exchange, now), time(), zone).astimezone(UTC)


def is_strategy_sale(order: OrderRecord) -> bool:
    return order.side is OrderSide.SELL and order.run_id.startswith(STRATEGY_RUN_PREFIXES)


def is_cancelled_here(order: OrderRecord) -> bool:
    """By a person in this app. Only that is a decision about the strategy."""
    return order.status is OrderStatus.CANCELLED and order.cancel_requested_by == "user"


def is_cancelled_elsewhere(order: OrderRecord) -> bool:
    """By the exchange, another program that cancels every order, or a person in the broker's app."""
    return (
        order.status is OrderStatus.CANCELLED
        and order.cancel_requested_by is None
        and order.rejection_reason != EXPIRED_WITH_SESSION
    )


def _is_claimed(row: BrokerOrderFill, claimed: Sequence[tuple[str, datetime]]) -> bool:
    """Tell whether another local order already owns the broker order in `row`."""
    number = _normalize_odno(row.broker_order_id)
    return any(
        number == owned
        and (row.ordered_at_utc is None or abs(row.ordered_at_utc - at) < _ORDER_NUMBER_REUSE)
        for owned, at in claimed
    )


def _submit_ended(order: OrderRecord) -> datetime:
    """The latest moment at which the broker can have received an unconfirmed order."""
    started = order.submit_started_at_utc
    if order.rejection_reason == INTERRUPTED and started is not None:
        # The crash left no time. A request ends by itself within this.
        return started + _INTERRUPTED_REQUEST
    return order.updated_at_utc


def _placed_at_another_time(order: OrderRecord, row: BrokerOrderFill) -> bool:
    """Only for KR, where the timezone of the list is confirmed."""
    return (
        order.symbol.exchange.is_domestic_kr
        and row.ordered_at_utc is not None
        and order.submit_started_at_utc is not None
        and not (
            order.submit_started_at_utc - _SUBMIT_CLOCK_SLACK
            <= row.ordered_at_utc
            <= _submit_ended(order) + _SUBMIT_SETTLE_TIME
        )
    )


def _all_accounted_for(order: OrderRecord, row: BrokerOrderFill) -> bool:
    """Filled and cancelled shares add up to the order, so no fill can follow."""
    return row.cancelled_qty is not None and row.filled_qty + row.cancelled_qty >= order.quantity


def _in_closing_auction(symbol: Symbol, now: datetime) -> bool:
    end = session_end(market_of(symbol.exchange), exchange_trading_date(symbol.exchange, now))
    return (
        symbol.exchange.is_domestic_kr
        and end is not None
        and end - _KR_CLOSING_AUCTION <= now < end
    )


def _normalize_odno(broker_order_id: str) -> str:
    stripped = broker_order_id.strip().lstrip("0")
    return stripped or "0"


class SaleGuard(Protocol):
    """Knows how many shares a strategy may sell, from the account and the orders of this moment."""

    async def limit(self, intent: OrderIntent, account: AccountSnapshot, *, now: datetime) -> Decimal:
        """Shares that may be sold now. Raises RiskRejectedError while nobody can say."""
        ...

    async def covers(self, order: OrderRecord, *, now: datetime) -> bool:
        """Whether the strategy still has the shares that its open sale would take."""
        ...


class ExecutionEngine:
    """Sole authorized component allowed to submit or cancel orders on a BrokerAdapter (B.1)."""

    def __init__(
        self,
        broker: BrokerAdapter,
        risk_manager: RiskManager,
        store: StateStore,
        notifier: Notifier | None = None,
    ) -> None:
        self._broker = broker
        self._risk = risk_manager
        self._store = store
        self._notifier: Notifier = notifier or CompositeNotifier()
        self._hydrator = AccountRiskHydrator(store)
        self._sleep_store = SleepModeStore(store)
        self._sleep_schema_ready = False
        self._submit_lock = asyncio.Lock()
        self._reconcile_lock = asyncio.Lock()
        self._approval_lock = asyncio.Lock()
        self._exit_lock = asyncio.Lock()
        # Set by the scheduler, which knows the strategies.
        self.sale_guard: SaleGuard | None = None
        self._records = ShareRecords(store, broker.mode)
        self._reported_exits: set[str] = set()
        self._reported_caps: set[tuple[str, date]] = set()
        # When a complete list first did not contain an unconfirmed order.
        self._absent_since: dict[str, datetime] = {}
        self._lists: dict[str, ListState] = {}

    async def _ensure_sleep_ready(self) -> None:
        if not self._sleep_schema_ready:
            await ensure_sleep_mode_schema(self._store)
            self._sleep_schema_ready = True

    def _is_of_other_account(self, order: OrderRecord) -> bool:
        return order.mode is not None and order.mode != self._broker.mode

    async def process_intent(
        self,
        intent: OrderIntent,
        *,
        now_utc: datetime | None = None,
        channel: ExecutionChannel = ExecutionChannel.MANUAL_UI,
        lease_owner: str | None = None,
    ) -> OrderRecord:
        """Evaluate risk, persist idempotently, re-check Kill Switch, and submit to broker.

        `channel` says who wanted the order and decides the reason on its receipt. `lease_owner` is
        the run that must still hold the strategy when the order is stored.
        """
        ts = now_utc or datetime.now(UTC)
        idem_key = compute_idempotency_key(intent)
        limit_price = (
            intent.spec.limit_price if isinstance(intent.spec, LimitOrderSpec) else None
        )

        # Serialize risk evaluation + PENDING_SUBMIT reservation to prevent concurrent cap bypass
        async with self._submit_lock:
            # 1. Idempotency replay protection: never submit twice for the same key
            existing = await self._store.get_order(idem_key)
            if existing is not None:
                if self._is_of_other_account(existing):
                    # Returning it would report an order as sent that this account never got.
                    raise RiskRejectedError(["idempotency_key_used_in_other_trading_mode"])
                return existing

            # 1b. Block practice-only strategies in LIVE mode server-side (P0-03)
            if self._broker.mode == TradingMode.LIVE and intent.strategy_id.startswith("radar-practice"):
                raise RiskRejectedError(["practice_order_blocked_in_live_mode"])

            # 1c. Block new BUY submissions while an UNKNOWN_SUBMIT exists for the same symbol (P0-05)
            if (
                self._broker.mode != TradingMode.BACKTEST
                and intent.side == OrderSide.BUY
                and await self._store.has_unresolved_unknown_submit(
                    intent.symbol, mode=self._broker.mode
                )
            ):
                raise RiskRejectedError([f"unresolved_unknown_submit_for_symbol:{intent.symbol.canonical}"])

            by_strategy = (
                self._broker.mode != TradingMode.BACKTEST
                and intent.run_id.startswith(STRATEGY_RUN_PREFIXES)
            )
            if by_strategy and intent.side is OrderSide.BUY:
                await self._check_daily_cap(intent, ts)

            # 2. Fetch persisted Kill Switch, hydrated broker snapshot (HWM/daily PnL), & open exposure
            kill_switch = await self._store.get_kill_switch()
            guarded = by_strategy and intent.side is OrderSide.SELL and self.sale_guard is not None
            if guarded:
                self._forget_account()
            raw_account = await self._broker.get_account_snapshot()
            if guarded and self.sale_guard is not None:
                # A proposal or a long run may be older than the last trade of the account.
                limit = await self.sale_guard.limit(intent, raw_account, now=ts)
                if limit <= 0:
                    raise RiskRejectedError(["holding_changed_since_proposal"])
                if limit < intent.quantity:
                    intent = intent.model_copy(update={"quantity": limit})
            account = await self._hydrator.hydrate(
                raw_account, mode=self._broker.mode, now_utc=ts
            )
            open_exposure = await compute_open_order_exposure(
                self._store,
                mode=self._broker.mode,
                exclude_idempotency_key=idem_key,
                now_utc=ts if self._broker.mode != TradingMode.BACKTEST else None,
                account=raw_account,
            )

            # 2b. Verify market-order reference_price against live broker quote (fail closed on broker error; P0-08)
            eval_intent = intent
            last_price = intent.reference_price
            if isinstance(intent.spec, MarketOrderSpec) and self._broker.mode != TradingMode.BACKTEST:
                try:
                    live_quote = await self._broker.get_quote(intent.symbol)
                    last_price = live_quote.last_price
                    if intent.side == OrderSide.BUY and live_quote.last_price > intent.reference_price:
                        eval_intent = intent.model_copy(
                            update={"reference_price": live_quote.last_price}
                        )
                except NotImplementedError:
                    # Minimal test stub without quote capability keeps supplied reference_price
                    pass
                except (BrokerError, Exception) as exc:
                    if intent.side == OrderSide.BUY:
                        raise RiskRejectedError(
                            [f"market_order_quote_unavailable:{exc.__class__.__name__}"]
                        ) from exc

            # 2c. Sleep Mode & Macro Blackout guard (non-BACKTEST, BUY-only; SELL exits always allowed)
            sleep_capped_receipt: DecisionReceipt | None = None
            if self._broker.mode != TradingMode.BACKTEST:
                await self._ensure_sleep_ready()
                sleep_cfg = await self._sleep_store.get_config()
                if sleep_cfg.enabled:
                    macro_events = await self._sleep_store.list_events(include_disabled=False)
                    sleep_decision = evaluate_sleep_guard(
                        eval_intent, sleep_cfg, macro_events, ts
                    )
                    if sleep_decision.action == "block":
                        block_outcome = (
                            sleep_decision.outcome or DecisionOutcome.SLEEP_MODE_BLOCKED
                        )
                        block_reason = (
                            sleep_decision.reason_code or ReasonCode.SLEEP_MODE_BLOCKED
                        )
                        detail = sleep_decision.reason_detail or block_reason.value
                        rejected_record = OrderRecord(
                            idempotency_key=idem_key,
                            mode=self._broker.mode,
                            strategy_id=intent.strategy_id,
                            run_id=intent.run_id,
                            symbol=intent.symbol,
                            side=intent.side,
                            quantity=intent.quantity,
                            order_kind=intent.spec.kind,
                            limit_price=limit_price,
                            reference_price=eval_intent.estimated_price,
                            status=OrderStatus.REJECTED,
                            rejection_reason=detail,
                            rationale=intent.rationale,
                            created_at_utc=ts,
                            updated_at_utc=ts,
                        )
                        await self._store.insert_order(rejected_record)
                        sleep_receipt = DecisionReceipt(
                            receipt_id=compute_receipt_id(("sleep", idem_key, ts.isoformat())),
                            run_id=intent.run_id,
                            workflow_id=intent.strategy_id,
                            order_idempotency_key=idem_key,
                            mode=self._broker.mode,
                            channel=channel,
                            symbol=intent.symbol,
                            side=intent.side,
                            quantity=intent.quantity,
                            reference_price=eval_intent.estimated_price,
                            outcome=block_outcome,
                            primary_reason_code=block_reason,
                            reason_params={
                                "original_qty": str(intent.quantity),
                                "executed_qty": "0",
                                "reason": detail,
                                **(
                                    {"macro_event_id": sleep_decision.active_event.event_id}
                                    if sleep_decision.active_event is not None
                                    else {}
                                ),
                            },
                            decided_at_utc=ts,
                            last_observed_at_utc=ts,
                            tags=("sleep_mode", block_outcome.value),
                        )
                        await self._store.save_receipt_with_coalescing(sleep_receipt)
                        raise RiskRejectedError([detail])
                    if (
                        sleep_decision.action == "cap"
                        and sleep_decision.effective_quantity > 0
                    ):
                        eval_intent = eval_intent.model_copy(
                            update={"quantity": sleep_decision.effective_quantity}
                        )
                        cap_detail = sleep_decision.reason_detail or "sleep_mode_capped"
                        sleep_capped_receipt = DecisionReceipt(
                            receipt_id=compute_receipt_id(("sleep-cap", idem_key, ts.isoformat())),
                            run_id=intent.run_id,
                            workflow_id=intent.strategy_id,
                            order_idempotency_key=idem_key,
                            mode=self._broker.mode,
                            channel=channel,
                            symbol=intent.symbol,
                            side=intent.side,
                            quantity=sleep_decision.effective_quantity,
                            reference_price=eval_intent.estimated_price,
                            outcome=DecisionOutcome.SLEEP_MODE_CAPPED,
                            primary_reason_code=ReasonCode.SLEEP_MODE_CAPPED,
                            reason_params={
                                "original_qty": str(intent.quantity),
                                "executed_qty": str(sleep_decision.effective_quantity),
                                "reason": cap_detail,
                            },
                            decided_at_utc=ts,
                            last_observed_at_utc=ts,
                            tags=("sleep_mode", "sleep_mode_capped"),
                        )

            # 3. Deterministic RiskManager evaluation
            verdict, checks = self._risk.evaluate_with_checks(
                eval_intent,
                account,
                kill_switch,
                now_utc=ts,
                open_exposure=open_exposure,
            )

            if isinstance(verdict, RiskRejected):
                rejected_record = OrderRecord(
                    idempotency_key=idem_key,
                    mode=self._broker.mode,
                    strategy_id=intent.strategy_id,
                    run_id=intent.run_id,
                    symbol=intent.symbol,
                    side=intent.side,
                    quantity=eval_intent.quantity,
                    order_kind=intent.spec.kind,
                    limit_price=limit_price,
                    reference_price=eval_intent.estimated_price,
                    status=OrderStatus.REJECTED,
                    rejection_reason="; ".join(verdict.reasons),
                    rationale=intent.rationale,
                    created_at_utc=ts,
                    updated_at_utc=ts,
                )
                await self._store.insert_order(rejected_record)
                if self._broker.mode != TradingMode.BACKTEST:
                    rej_receipt, rej_ev = build_order_risk_receipt(
                        eval_intent,
                        account,
                        verdict,
                        checks,
                        mode=self._broker.mode,
                        channel=channel,
                        open_exposure=open_exposure,
                        order=rejected_record,
                        decided_at_utc=ts,
                    )
                    await self._store.save_receipt_with_coalescing(rej_receipt, evidence=rej_ev)
                await self._notifier.send(
                    AlertEvent(
                        kind="order_rejected_risk",
                        severity=AlertSeverity.WARNING,
                        title=f"주문하지 않음: {order_words(intent.side, intent.symbol, eval_intent.quantity)}",
                        message=f"이유: {refusal_words(verdict.reasons)}.",
                        details={
                            "strategy_id": intent.strategy_id,
                            "quantity": str(eval_intent.quantity),
                            "idempotency_key": idem_key[:12],
                        },
                        occurred_at_utc=ts,
                    )
                )
                raise RiskRejectedError(list(verdict.reasons))

            # 3b. The order as this exchange takes it: no US market orders, valid price steps.
            sent = verdict.approved_order.intent
            if self._broker.mode != TradingMode.BACKTEST:
                currency = intent.symbol.exchange.currency
                balance = account.balances.get(currency)
                sent = order_for_exchange(
                    sent,
                    last_price=last_price,
                    cash=(
                        balance.cash_available - open_exposure.reserved_buy_cash(currency)
                        if balance is not None
                        else None
                    ),
                )
            limit_price = (
                sent.spec.limit_price if isinstance(sent.spec, LimitOrderSpec) else None
            )
            approved = verdict.approved_order.model_copy(
                update={"idempotency_key": idem_key, "intent": sent}
            )

            # 4. Persist PENDING_SUBMIT before touching external broker (while still holding _submit_lock)
            pending = OrderRecord(
                idempotency_key=approved.idempotency_key,
                mode=self._broker.mode,
                strategy_id=intent.strategy_id,
                run_id=intent.run_id,
                symbol=intent.symbol,
                side=intent.side,
                quantity=sent.quantity,
                order_kind=sent.spec.kind,
                limit_price=limit_price,
                reference_price=eval_intent.estimated_price,
                status=OrderStatus.PENDING_SUBMIT,
                rationale=intent.rationale,
                created_at_utc=ts,
                updated_at_utc=ts,
                submit_started_at_utc=datetime.now(UTC),
                held_qty_before=account.underlying_quantity(intent.symbol),
            )
            one_at_a_time = by_strategy and intent.side is OrderSide.SELL
            inserted = await self._store.insert_order(
                pending,
                unless_open_sale_since=day_start_utc(intent.symbol, ts) if one_at_a_time else None,
                lease_owner=lease_owner,
            )
            if not inserted:
                raced = await self._store.get_order(approved.idempotency_key)
                if raced is not None:
                    return raced
                raise RiskRejectedError(["sale_already_open" if one_at_a_time else "strategy_lease_lost"])
            if sleep_capped_receipt is not None:
                await self._store.save_receipt_with_coalescing(sleep_capped_receipt)
            elif self._broker.mode != TradingMode.BACKTEST:
                ok_receipt, ok_ev = build_order_risk_receipt(
                    eval_intent,
                    account,
                    verdict,
                    checks,
                    mode=self._broker.mode,
                    channel=channel,
                    open_exposure=open_exposure,
                    order=pending,
                    decided_at_utc=ts,
                )
                await self._store.save_receipt_with_coalescing(ok_receipt, evidence=ok_ev)

        # 5. Re-read Kill Switch right before broker dispatch (defensive pattern)
        latest_ks = await self._store.get_kill_switch()
        if latest_ks.active:
            await self._store.update_order_status(
                approved.idempotency_key,
                status=OrderStatus.REJECTED,
                rejection_reason=f"kill_switch_active_pre_submit ({latest_ks.reason})",
            )
            await self._store.update_receipt_for_order(
                approved.idempotency_key,
                outcome=DecisionOutcome.BLOCKED_KILL_SWITCH,
                observed_at_utc=ts,
            )
            await self._notifier.send(
                AlertEvent(
                    kind="kill_switch_blocked",
                    severity=AlertSeverity.CRITICAL,
                    title=f"전체 정지로 막음: {order_words(intent.side, intent.symbol, approved.intent.quantity)}",
                    message="주문을 보내기 직전에 전체 정지가 켜져 보내지 않았습니다.",
                    details={"idempotency_key": approved.idempotency_key[:12]},
                    occurred_at_utc=ts,
                )
            )
            raise KillSwitchActiveError(
                f"Order blocked by Kill Switch right before broker submission: {latest_ks.reason}"
            )

        # 6. Dispatch to broker; handle explicit rejection vs pre-dispatch halt vs ambiguous timeout (P0-06, P0-07, P1-10)
        try:
            ack = await self._broker.submit_order(approved)
        except KillSwitchActiveError as exc:
            await self._store.update_order_status(
                approved.idempotency_key,
                status=OrderStatus.REJECTED,
                rejection_reason=f"kill_switch_active_pre_post ({exc})",
            )
            await self._store.update_receipt_for_order(
                approved.idempotency_key,
                outcome=DecisionOutcome.BLOCKED_KILL_SWITCH,
                observed_at_utc=ts,
            )
            raise
        except (BrokerRejectedError, BrokerRateLimitError, BrokerAuthError) as exc:
            await self._store.update_order_status(
                approved.idempotency_key,
                status=OrderStatus.REJECTED,
                rejection_reason=str(exc),
            )
            await self._store.update_receipt_for_order(
                approved.idempotency_key,
                outcome=DecisionOutcome.BROKER_REJECTED,
                observed_at_utc=ts,
            )
            await self._notifier.send(
                AlertEvent(
                    kind="order_rejected_broker",
                    severity=AlertSeverity.WARNING,
                    title=f"증권사가 거절함: {order_words(intent.side, intent.symbol, sent.quantity)}",
                    message=broker_words(exc),
                    details={"idempotency_key": approved.idempotency_key[:12]},
                    occurred_at_utc=ts,
                )
            )
            raise
        except Exception as exc:
            await self._store.update_order_status(
                approved.idempotency_key,
                status=OrderStatus.UNKNOWN_SUBMIT,
                rejection_reason=f"transport_uncertain: {exc}",
            )
            await self._store.update_receipt_for_order(
                approved.idempotency_key,
                outcome=DecisionOutcome.HALTED_ERROR,
                observed_at_utc=ts,
            )
            await self._notifier.send(
                AlertEvent(
                    kind="order_unknown_submit",
                    severity=AlertSeverity.CRITICAL,
                    title=f"접수 확인 안 됨: {order_words(intent.side, intent.symbol, sent.quantity)}",
                    message=(
                        "주문을 보냈지만 증권사 답을 받지 못했습니다. 접수됐을 수 있습니다. 앱의 주문 "
                        "목록에서 확인하세요. 그때까지 이 종목은 새로 사지 않습니다."
                    ),
                    details={"idempotency_key": approved.idempotency_key[:12]},
                    occurred_at_utc=ts,
                )
            )
            raise

        submitted = await self.record_ack(approved.idempotency_key, ack)
        await self._notifier.send(
            AlertEvent(
                kind="order_submitted",
                severity=AlertSeverity.INFO,
                title=f"주문 접수: {order_words(intent.side, intent.symbol, sent.quantity)}",
                message=f"{MODE_WORD[self._broker.mode]} 계좌에서 접수됐습니다. 아직 체결된 것은 아닙니다.",
                details={
                    "broker_order_id": ack.broker_order_id,
                    "mode": self._broker.mode.value,
                    "idempotency_key": approved.idempotency_key[:12],
                },
                occurred_at_utc=ack.submitted_at_utc,
            )
        )
        return submitted

    async def record_ack(self, idempotency_key: str, ack: BrokerOrderAck) -> OrderRecord:
        """Store the number and the branch, which a cancellation has to name after a restart too."""
        if ack.branch:
            await self._store.set_broker_branch(idempotency_key, ack.branch)
        return await self._store.update_order_status(
            idempotency_key, status=ack.status, broker_order_id=ack.broker_order_id
        )

    def _forget_account(self) -> None:
        invalidate = getattr(self._broker, "invalidate_account_cache", None)
        if callable(invalidate):
            invalidate()

    async def _check_daily_cap(self, intent: OrderIntent, now: datetime) -> None:
        """Stop a strategy that trades far more than any rule intends. Its sales always pass."""
        sent, stocks = await self._store.count_strategy_orders(
            intent.strategy_id,
            mode=self._broker.mode,
            since=day_start_utc(intent.symbol, now),
        )
        cap = max(MAX_ORDERS_A_DAY, MAX_ORDERS_A_DAY_PER_STOCK * stocks)
        if sent < cap:
            return
        today = (intent.strategy_id, exchange_trading_date(intent.symbol.exchange, now))
        if today not in self._reported_caps:
            self._reported_caps.add(today)
            await self._notifier.send(
                AlertEvent(
                    kind="strategy_order_cap",
                    severity=AlertSeverity.CRITICAL,
                    title=f"오늘은 더 사지 않는 전략이 있음 ({intent.symbol.ticker})",
                    message=(
                        f"이 전략이 오늘 주문을 이미 {sent}번 냈습니다. 보통 규칙이면 이렇게 많을 수 없어 "
                        "새 매수를 막았습니다. 매도는 그대로 합니다. 다음 장 전에 조건을 확인하세요."
                    ),
                    details={"strategy_id": intent.strategy_id, "orders": str(sent)},
                    occurred_at_utc=now,
                )
            )
        raise RiskRejectedError([f"strategy_daily_order_cap:{sent}>={cap}"])

    async def request_cancel(
        self, idempotency_key: str, *, now_utc: datetime | None = None
    ) -> OrderRecord:
        """Cancel a submitted order on the broker, then record the shares filled before that.

        If the broker does not say at once, the order is closed with `final_fill_unknown` and
        reconcile_open_orders() settles it.
        """
        record = await self._store.get_order(idempotency_key)
        if record is None:
            raise KeyError(f"Order not found: {idempotency_key!r}")
        if self._is_of_other_account(record):
            raise BrokerRejectedError(f"Order {idempotency_key!r} belongs to another trading mode.")
        if await self._store.claim_engine_cancel(idempotency_key):
            # The engine ended it to sell the rest at another price. Now nobody does.
            await self._tell_withheld(record, now_utc or datetime.now(UTC))
            return record
        if record.status in _TERMINAL_ORDER_STATUSES:
            raise BrokerRejectedError(
                f"Order {idempotency_key!r} is already in terminal state {record.status.value}."
            )
        if record.broker_order_id is None:
            raise ValueError(f"Order {idempotency_key!r} has no broker_order_id to cancel.")

        await self._store.request_cancel_as(idempotency_key, "user")
        try:
            ack = await self._cancel_at_broker(record, now_utc=now_utc)
        except BrokerRejectedError:
            await self._store.withdraw_cancel(idempotency_key, "user")
            raise
        await self._store.record_intervention(
            build_intervention_event(
                kind="manual_cancel",
                occurred_at_utc=ack.submitted_at_utc,
                workflow_id=record.strategy_id,
                symbol=record.symbol,
                order_idempotency_key=idempotency_key,
                reason="operator_cancelled",
            )
        )
        cancelled = await self._read_final_fill(idempotency_key, now_utc=now_utc)
        if cancelled.status is not ack.status:
            return cancelled
        if is_strategy_sale(record):
            await self._tell_withheld(record, ack.submitted_at_utc)
        await self._store.update_receipt_for_order(
            idempotency_key,
            outcome=DecisionOutcome.ORDER_CANCELLED,
            observed_at_utc=ack.submitted_at_utc,
        )
        await self._notifier.send(
            AlertEvent(
                kind="order_cancelled",
                severity=AlertSeverity.INFO,
                title=f"주문 취소: {order_words(record.side, record.symbol, record.quantity)}",
                message="증권사가 취소를 받았습니다.",
                details={"idempotency_key": idempotency_key[:12]},
                occurred_at_utc=ack.submitted_at_utc,
            )
        )
        return cancelled

    async def _tell_withheld(self, order: OrderRecord, now: datetime) -> None:
        await self._notifier.send(
            AlertEvent(
                kind="sale_withheld",
                severity=AlertSeverity.WARNING,
                title=f"취소한 매도를 다시 내지 않음: {order_words(order.side, order.symbol, order.quantity)}",
                message=(
                    "직접 취소한 매도라 전략이 이번 장에서는 다시 내지 않습니다. "
                    + (
                        "손절을 취소했으므로 다음 장까지 이 주식을 지키는 것이 없습니다. "
                        if exit_urgency(order.rationale) is ExitUrgency.STOP_LOSS
                        else "손절처럼 더 급한 이유가 생기면 그때는 팝니다. "
                    )
                    + "지금 팔려면 앱의 운용 탭에서 '지금 한 번 실행'을 누르세요."
                ),
                details={"idempotency_key": order.idempotency_key[:12], "reason": order.rationale[:200]},
                occurred_at_utc=now,
            )
        )

    async def _cancel_at_broker(
        self, record: OrderRecord, *, now_utc: datetime | None
    ) -> BrokerOrderAck:
        """Ask the broker to cancel and close the order here. Its final fill is not known yet."""
        assert record.broker_order_id is not None
        ack = await self._broker.cancel_order(
            Symbol(exchange=record.symbol.exchange, ticker=record.symbol.ticker),
            record.broker_order_id,
        )
        # The order keeps its broker_order_id, not the ODNO of the cancel receipt (P1-02). It is
        # closed before the fills are read, so a crash leaves it to reconciliation.
        await self._store.record_cancel(
            record.idempotency_key,
            status=ack.status,
            final_fill_unknown=isinstance(self._broker, OrderFillProvider),
            at_utc=now_utc or datetime.now(UTC),
        )
        return ack

    async def _read_final_fill(
        self, idempotency_key: str, *, now_utc: datetime | None = None
    ) -> OrderRecord:
        try:
            async with asyncio.timeout(_FINAL_FILL_SECONDS):
                await self.reconcile_open_orders(now_utc=now_utc)
        except Exception:
            logger.exception("The final fill of cancelled order %s is unknown", idempotency_key[:12])
        found = await self._store.get_order(idempotency_key)
        assert found is not None
        return found

    async def follow_up_exits(self, *, now_utc: datetime | None = None) -> int:
        """End strategy sales that can no longer fill. Returns how many orders were cancelled.

        Call after reconcile_open_orders(). Nothing is sent here: once the broker has stated the
        final fill, the scheduler runs the strategy again, which decides how much is left to sell
        (`StrategyScheduler.finish_exits`). Sales that can still fill wait, with one alert each.
        """
        now = (now_utc or datetime.now(UTC)).astimezone(UTC)
        mode = self._broker.mode
        # The full stop also stops exits. Cancelling one now would leave the shares unprotected.
        if mode is TradingMode.BACKTEST or (await self._store.get_kill_switch()).active:
            return 0
        cancelled = 0
        async with self._exit_lock:
            waiting = await self._store.list_reconcilable_orders(mode=mode)
            waiting += await self._store.list_cancels_to_check(mode=mode, since=now)
            for order in waiting:
                exchange = order.symbol.exchange
                if await self._report_unsettled(order, now):
                    continue
                if await self._shares_are_gone(order, now):
                    cancelled += 1
                    continue
                if (
                    not is_strategy_sale(order)
                    or self._is_of_other_account(order)
                    or now - (order.submit_started_at_utc or order.created_at_utc) < _EXIT_PATIENCE
                    or exchange_trading_date(exchange, order.created_at_utc)
                    != exchange_trading_date(exchange, now)
                ):
                    continue
                if order.status is OrderStatus.CANCELLED:
                    # The broker does not say how much was sold, so the rest cannot be sold either.
                    if now - (order.cancelled_at_utc or now) >= 5 * _CANCEL_SETTLE_TIME:
                        await self._alert_unfilled_exit(order, now)
                    continue
                try:
                    if (
                        is_regular_market_open(exchange, now)
                        and await self._may_replace(order, now)
                        and await self._price_fell_through(order)
                    ):
                        cancelled += await self._end_exit(order, now)
                        continue
                except BrokerError as exc:
                    logger.warning("Exit %s stays as it is: %s", order.idempotency_key[:12], exc)
                if not _in_closing_auction(order.symbol, now):
                    await self._alert_unfilled_exit(order, now)
        return cancelled

    async def _report_unsettled(self, order: OrderRecord, now: datetime) -> bool:
        """An order of an earlier session that the broker's list still does not settle. Until then
        its strategy may not sell the shares, because they may be somebody else's."""
        exchange = order.symbol.exchange
        if exchange_trading_date(exchange, order.created_at_utc) >= exchange_trading_date(exchange, now):
            return False
        opened = session_open_utc(exchange, exchange_trading_date(exchange, now))
        if (
            order.run_id.startswith(STRATEGY_RUN_PREFIXES)
            and is_regular_market_open(exchange, now)
            and now - opened >= _UNSETTLED_PATIENCE
            and order.idempotency_key not in self._reported_exits
        ):
            self._reported_exits.add(order.idempotency_key)
            await self._notifier.send(
                AlertEvent(
                    kind="order_unsettled",
                    severity=AlertSeverity.CRITICAL,
                    title=f"전략이 팔 수 없음: {order.symbol.ticker}",
                    message=(
                        f"지난 장의 {order_words(order.side, order.symbol, order.quantity)} 주문이 체결됐는지 "
                        "증권사가 알려 주지 않습니다. 알게 될 때까지 전략은 이 주식을 팔지 않고, 손절도 "
                        "작동하지 않습니다. 증권사 앱에서 확인하세요."
                    ),
                    details={"idempotency_key": order.idempotency_key[:12]},
                    occurred_at_utc=now,
                )
            )
        return True

    async def _shares_are_gone(self, order: OrderRecord, now: datetime) -> bool:
        """End an open sale whose shares were sold outside the app. It would take somebody else's."""
        if (
            self.sale_guard is None
            or not is_strategy_sale(order)
            or order.broker_order_id is None
            or order.status not in (OrderStatus.SUBMITTED, OrderStatus.PARTIALLY_FILLED)
            or not _is_in_session(order, now)
        ):
            return False
        try:
            return not await self.sale_guard.covers(order, now=now) and bool(await self._end_exit(order, now))
        except BrokerError as exc:
            logger.warning("Exit %s stays as it is: %s", order.idempotency_key[:12], exc)
            return False

    async def _end_exit(self, order: OrderRecord, now: datetime) -> int:
        """Cancel for the engine. Who asked is stored first: a cancellation that only the broker's
        list shows later must not be taken for the user's."""
        key = order.idempotency_key
        if not await self._store.request_cancel_as(key, "engine"):
            return 0
        try:
            await self._cancel_at_broker(order, now_utc=now)
        except BrokerRejectedError:
            await self._store.withdraw_cancel(key, "engine")
            raise
        return 1

    async def _may_replace(self, order: OrderRecord, now: datetime) -> bool:
        """Whether the order had its time. The price may fall faster than limits can follow it."""
        missed = 0
        for earlier in reversed(await self._store.list_position_orders(order.symbol, mode=self._broker.mode)):
            if earlier.strategy_id != order.strategy_id or earlier.idempotency_key == order.idempotency_key:
                continue
            if (
                earlier.cancel_requested_by != "engine"
                or earlier.filled_qty
                or exchange_trading_date(order.symbol.exchange, earlier.created_at_utc)
                != exchange_trading_date(order.symbol.exchange, now)
            ):
                break
            missed += 1
        if missed < _MISSED_LIMITS:
            return True
        told = f"missed:{order.strategy_id}:{order.symbol.canonical}:{exchange_trading_date(order.symbol.exchange, now)}"
        if told not in self._reported_exits:
            self._reported_exits.add(told)
            await self._notifier.send(
                AlertEvent(
                    kind="exit_unfilled",
                    severity=AlertSeverity.CRITICAL,
                    title=f"가격이 매도보다 빨리 떨어짐: {order_words(order.side, order.symbol, order.quantity)}",
                    message=(
                        f"지정가 매도 {missed}번이 잇따라 체결되지 않았습니다. 전략은 길게는 "
                        f"{int(_LONGEST_EXIT_PATIENCE.total_seconds() // 60)}분 간격으로 계속 다시 냅니다. 늦다면 직접 파세요."
                    ),
                    details={"idempotency_key": order.idempotency_key[:12]},
                    occurred_at_utc=now,
                )
            )
        patience = min(_EXIT_PATIENCE * (1 << (missed - _MISSED_LIMITS + 1)), _LONGEST_EXIT_PATIENCE)
        return now - (order.submit_started_at_utc or order.created_at_utc) >= patience

    async def _price_fell_through(self, order: OrderRecord) -> bool:
        """Whether a limit sale can no longer fill. A market order already takes any price."""
        if (
            order.limit_price is None
            or order.broker_order_id is None
            or order.status is OrderStatus.UNKNOWN_SUBMIT
        ):
            return False
        return (await self._broker.get_quote(order.symbol)).last_price < order.limit_price

    async def _alert_unfilled_exit(self, order: OrderRecord, now: datetime) -> None:
        if order.idempotency_key in self._reported_exits:
            return
        self._reported_exits.add(order.idempotency_key)
        await self._notifier.send(
            AlertEvent(
                kind="exit_unfilled",
                severity=AlertSeverity.WARNING,
                title=f"아직 다 팔리지 않음: {order.symbol.ticker}",
                message=(
                    f"{shares(order.quantity)}주 중 {shares(order.filled_qty)}주가 팔렸습니다. "
                    "나머지는 장이 끝날 때까지 기다립니다."
                ),
                details={"idempotency_key": order.idempotency_key[:12], "status": order.status.value},
                occurred_at_utc=now,
            )
        )

    async def cancel_open_buys(self, strategy_id: str, symbol: Symbol, *, now_utc: datetime) -> None:
        """Before a strategy sells a stock, take back its own purchases of it that are still open."""
        for order in await self._store.list_reconcilable_orders(mode=self._broker.mode):
            if (
                order.strategy_id == strategy_id
                and order.symbol == symbol
                and order.side is OrderSide.BUY
                and order.broker_order_id is not None
                and not self._is_of_other_account(order)
                and _is_in_session(order, now_utc)
            ):
                try:
                    await self._cancel_at_broker(order, now_utc=now_utc)
                except BrokerError as exc:
                    # Most often it has just filled. The next run sells those shares too.
                    logger.warning("Buy %s stays open: %s", order.idempotency_key[:12], exc)

    async def reconcile_open_orders(
        self,
        *,
        now_utc: datetime | None = None,
    ) -> ReconciliationSummary:
        """Sync non-terminal persisted orders against broker execution history."""
        now = (now_utc or datetime.now(UTC)).astimezone(UTC)
        async with self._reconcile_lock:
            self._lists = {
                market: await self._records.list_state(market, now=now) for market in MARKETS
            }
            open_orders = await self._store.list_reconcilable_orders(
                mode=self._broker.mode, limit=None
            )
            open_orders += [
                order
                for order in await self._store.list_cancels_to_check(
                    mode=self._broker.mode, since=now - timedelta(days=1)
                )
                if order.final_fill_unknown or _is_in_session(order, now)
            ]
            if not open_orders or not isinstance(self._broker, OrderFillProvider):
                return ReconciliationSummary(
                    checked=len(open_orders),
                    updated=0,
                    filled=0,
                    partially_filled=0,
                    cancelled=0,
                    rejected=0,
                    unchanged=len(open_orders),
                    as_of_utc=now,
                )

            numbered = [o for o in open_orders if o.broker_order_id]
            fills_by_key: dict[tuple[bool, str], BrokerOrderFill] = {}
            for domestic in (True, False):
                asked = [o for o in numbered if o.symbol.exchange.is_domestic_kr is domestic]
                for row in await self._listed_with(asked, now) if asked else ():
                    fills_by_key[(domestic, _normalize_odno(row.broker_order_id))] = row

            listings: dict[tuple[bool, date, date], tuple[BrokerOrderFill, ...]] = {}
            updated = 0
            filled_cnt = 0
            partial_cnt = 0
            cancelled_cnt = 0
            rejected_cnt = 0
            unchanged = 0

            for order in open_orders:
                matched: BrokerOrderFill | None = None
                if order.broker_order_id:
                    matched = fills_by_key.get(
                        (order.symbol.exchange.is_domestic_kr, _normalize_odno(order.broker_order_id))
                    )
                elif (
                    order.status == OrderStatus.UNKNOWN_SUBMIT
                    and now >= _submit_ended(order) + _SUBMIT_SETTLE_TIME
                ):
                    try:
                        possible, matched = await self._find_submitted_order(order, listings)
                        if matched is None and await self._never_arrived(order, possible, now, listings):
                            await self._close_as_not_placed(order, now)
                            updated += 1
                            rejected_cnt += 1
                            continue
                    except BrokerError as exc:
                        # No answer is not evidence. The order stays unknown until a later pass.
                        logger.warning("Unconfirmed order lookup failed: %s", exc)
                if matched is None:
                    if order.broker_order_id and _is_in_session(order, now):
                        # The broker gave this number, and its list does not have it yet.
                        waited = now - (order.submit_started_at_utc or order.created_at_utc)
                        await self._records.note_lag(market_of(order.symbol.exchange), waited, now=now)
                    unchanged += 1
                    continue

                if order.status is OrderStatus.CANCELLED:
                    applied = await self._settle_cancel(order, matched, now)
                else:
                    applied = await self._apply_broker_order(order, matched, now)
                if applied is None:
                    unchanged += 1
                    continue
                updated += 1
                if applied == OrderStatus.FILLED:
                    filled_cnt += 1
                elif applied == OrderStatus.PARTIALLY_FILLED:
                    partial_cnt += 1
                elif applied == OrderStatus.CANCELLED:
                    cancelled_cnt += 1
                elif applied == OrderStatus.REJECTED:
                    rejected_cnt += 1

            return ReconciliationSummary(
                checked=len(open_orders),
                updated=updated,
                filled=filled_cnt,
                partially_filled=partial_cnt,
                cancelled=cancelled_cnt,
                rejected=rejected_cnt,
                unchanged=unchanged,
                as_of_utc=now,
            )

    async def _listed_with(self, orders: Sequence[OrderRecord], now: datetime) -> list[BrokerOrderFill]:
        """The broker's list with these orders of one market, in as few pages as possible: other
        programs may send a hundred orders a day."""
        assert isinstance(self._broker, OrderFillProvider)
        overseas = not orders[0].symbol.exchange.is_domestic_kr
        start = min(order.created_at_utc.astimezone(UTC) for order in orders)
        if not all(is_regular_market_open(o.symbol.exchange, o.created_at_utc) for o in orders):
            # At night the broker's date can be another one.
            start -= timedelta(days=1)
        start = max(start, now - timedelta(days=89))
        stocks = {order.symbol.ticker: order.symbol for order in orders}
        if (
            isinstance(self._broker, StockOrderProvider)
            and self._broker.lists_one_stock(overseas=overseas)
            and len(stocks) <= _STOCKS_ONE_BY_ONE
        ):
            return [
                row
                for symbol in stocks.values()
                for row in await self._broker.list_order_fills(
                    start_date_utc=start, end_date_utc=now, overseas=overseas, symbol=symbol
                )
            ]
        return list(
            await self._broker.list_order_fills(start_date_utc=start, end_date_utc=now, overseas=overseas)
        )

    async def _settle_cancel(
        self, order: OrderRecord, matched: BrokerOrderFill, now: datetime
    ) -> OrderStatus | None:
        """Record the fills of a cancelled order; return its status once they are final."""
        exchange = order.symbol.exchange
        if (
            matched.symbol.ticker != order.symbol.ticker
            or matched.side != order.side
            or matched.filled_qty > order.quantity
            or (
                matched.ordered_at_utc is not None
                and abs(matched.ordered_at_utc - order.created_at_utc) > _ORDER_NUMBER_REUSE
            )
        ):
            return None
        filled = max(order.filled_qty, matched.filled_qty)
        settle_time = max(_CANCEL_SETTLE_TIME, self._lists[market_of(exchange)].lag + _CANCEL_SETTLE_TIME / 2)
        waited = now - (order.cancelled_at_utc or order.updated_at_utc) >= settle_time
        final = (
            not order.final_fill_unknown
            or _all_accounted_for(order, matched)
            or (matched.status in _TERMINAL_ORDER_STATUSES and waited)
            # KIS orders expire with their session, so a later list is final whatever it shows.
            or exchange_trading_date(exchange, now)
            > exchange_trading_date(exchange, order.created_at_utc)
        )
        status = OrderStatus.FILLED if filled == order.quantity else OrderStatus.CANCELLED
        if filled == order.filled_qty and not (final and order.final_fill_unknown):
            return None
        final = final or status is OrderStatus.FILLED
        if not await self._store.settle_cancel(
            order.idempotency_key,
            status=status,
            filled_qty=filled,
            avg_fill_price=matched.avg_fill_price,
            final=final,
        ):
            return None
        self._forget_account()
        if not final:
            return None
        if status is OrderStatus.FILLED:
            await self._store.update_receipt_for_order(
                order.idempotency_key, outcome=DecisionOutcome.ORDER_FILLED, observed_at_utc=now
            )
        if filled:
            await self._notifier.send(
                AlertEvent(
                    kind="order_filled",
                    severity=AlertSeverity.INFO,
                    title=f"취소 전에 체결됨: {order.symbol.ticker} {SIDE_WORD[order.side]}",
                    message=f"{shares(order.quantity)}주 중 {shares(filled)}주가 체결됐습니다.",
                    details={"idempotency_key": order.idempotency_key[:12]},
                    occurred_at_utc=now,
                )
            )
        return status

    async def _apply_broker_order(
        self, order: OrderRecord, matched: BrokerOrderFill, now: datetime
    ) -> OrderStatus | None:
        """Persist what the broker reports for one order; return the new status if it changed."""
        broker_order_id = order.broker_order_id or matched.broker_order_id
        # Guard against ODNO collision across different instruments or sides (P0-10)
        if matched.symbol.ticker != order.symbol.ticker or matched.side != order.side:
            id_mismatch = (
                f"reconcile_identity_mismatch:broker={matched.symbol.canonical}/{matched.side.value}"
                f"!=order={order.symbol.canonical}/{order.side.value}"
            )
            if order.rejection_reason != id_mismatch:
                await self._store.update_order_status(
                    order.idempotency_key,
                    status=OrderStatus.UNKNOWN_SUBMIT,
                    rejection_reason=id_mismatch,
                )
                return OrderStatus.UNKNOWN_SUBMIT
            return None

        # Guard against mismatched broker fill records exceeding ordered quantity
        if matched.filled_qty > order.quantity:
            mismatch_reason = (
                f"reconcile_qty_mismatch:broker_filled={matched.filled_qty}>ordered={order.quantity}"
            )
            if order.rejection_reason != mismatch_reason:
                await self._store.update_order_status(
                    order.idempotency_key,
                    status=OrderStatus.UNKNOWN_SUBMIT,
                    rejection_reason=mismatch_reason,
                )
                return OrderStatus.UNKNOWN_SUBMIT
            return None

        next_status = matched.status
        next_reason = matched.rejection_reason or order.rejection_reason
        exchange = order.symbol.exchange
        if (
            next_status not in _TERMINAL_ORDER_STATUSES
            and exchange_trading_date(exchange, now)
            > exchange_trading_date(exchange, order.created_at_utc)
            and (
                matched.ordered_at_utc is None
                or abs(matched.ordered_at_utc - order.created_at_utc) <= _ORDER_NUMBER_REUSE
            )
        ):
            # KIS orders expire with their session and keep their last status in the list.
            next_status, next_reason = OrderStatus.CANCELLED, EXPIRED_WITH_SESSION
        elif next_status is OrderStatus.CANCELLED and not _is_in_session(order, now):
            # First seen after the close or on a later day. Whoever ended it, the session did too.
            next_reason = EXPIRED_WITH_SESSION
        # Never regress a PARTIALLY_FILLED order back to plain SUBMITTED
        if (
            order.status == OrderStatus.PARTIALLY_FILLED
            and next_status == OrderStatus.SUBMITTED
        ):
            next_status = OrderStatus.PARTIALLY_FILLED

        next_filled = max(order.filled_qty, matched.filled_qty)
        next_avg = matched.avg_fill_price or order.avg_fill_price
        if (
            next_status is OrderStatus.CANCELLED
            and next_reason != EXPIRED_WITH_SESSION
            and next_filled < order.quantity
            and order.broker_order_id is not None
        ):
            return await self._apply_cancellation(order, matched, next_filled, next_avg, now)

        changed = (
            next_status != order.status
            or next_filled != order.filled_qty
            or next_avg != order.avg_fill_price
            or next_reason != order.rejection_reason
        )
        if not changed:
            return None

        persisted = await self._store.update_order_status(
            order.idempotency_key,
            status=next_status,
            broker_order_id=broker_order_id,
            filled_qty=next_filled,
            avg_fill_price=next_avg,
            rejection_reason=next_reason,
            only_if_non_terminal=True,
        )
        # If a concurrent cancel/fill already finalized this order, skip stale overwrite (P1-02)
        if persisted.status != next_status:
            return None
        # Invalidate broker account cache on fill/cancel transitions so risk never reads stale holdings (P0-09)
        self._forget_account()
        if next_reason == EXPIRED_WITH_SESSION:
            await self._report_expired(order, next_filled, now)
        if next_status == OrderStatus.FILLED:
            await self._store.update_receipt_for_order(
                order.idempotency_key,
                outcome=DecisionOutcome.ORDER_FILLED,
                reason_params_update={
                    "filled_qty": str(next_filled),
                    **(
                        {"fill_price": str(next_avg)}
                        if next_avg is not None
                        else {}
                    ),
                },
                observed_at_utc=now,
            )
            if order.status != OrderStatus.FILLED:
                price_txt = f" 평균 {shares(next_avg)}에" if next_avg is not None else ""
                await self._notifier.send(
                    AlertEvent(
                        kind="order_filled",
                        severity=AlertSeverity.INFO,
                        title=f"체결: {order_words(order.side, order.symbol, next_filled)}",
                        message=f"{shares(order.quantity)}주 중 {shares(next_filled)}주가{price_txt} 체결됐습니다.",
                        details={
                            "broker_order_id": broker_order_id,
                            "filled_qty": str(next_filled),
                            "avg_fill_price": str(next_avg) if next_avg is not None else "",
                        },
                        occurred_at_utc=now,
                    )
                )
        elif next_status is OrderStatus.REJECTED and is_strategy_sale(order):
            await self._notifier.send(
                AlertEvent(
                    kind="order_rejected_broker",
                    severity=AlertSeverity.WARNING,
                    title=f"증권사가 거절함: {order_words(order.side, order.symbol, order.quantity)}",
                    message=broker_words(next_reason),
                    details={"idempotency_key": order.idempotency_key[:12]},
                    occurred_at_utc=now,
                )
            )
        elif order.broker_order_id is None:
            # The receipt says HALTED_ERROR; the broker has now shown what really happened.
            await self._store.update_receipt_for_order(
                order.idempotency_key,
                outcome=_ADOPTED_OUTCOMES.get(next_status, DecisionOutcome.ORDER_SUBMITTED),
                observed_at_utc=now,
            )
        return next_status

    async def _apply_cancellation(
        self,
        order: OrderRecord,
        matched: BrokerOrderFill,
        filled: Decimal,
        avg_price: Decimal | None,
        now: datetime,
    ) -> OrderStatus | None:
        """The list shows a cancellation that this app did not record: made by somebody else, or the
        answer to our request was lost."""
        if not await self._store.record_cancel(
            order.idempotency_key,
            status=OrderStatus.CANCELLED,
            final_fill_unknown=not _all_accounted_for(order, matched),
            filled_qty=filled,
            avg_fill_price=avg_price,
            at_utc=now,
        ):
            return None
        self._forget_account()
        await self._store.update_receipt_for_order(
            order.idempotency_key, outcome=DecisionOutcome.ORDER_CANCELLED, observed_at_utc=now
        )
        current = await self._store.get_order(order.idempotency_key)
        if current is None or not is_strategy_sale(current):
            return OrderStatus.CANCELLED
        if is_cancelled_here(current):
            await self._tell_withheld(current, now)
        elif is_cancelled_elsewhere(current):
            sold = f"그 전에 {shares(filled)}주가 팔렸습니다." if filled else "한 주도 팔리기 전에 취소됐습니다."
            await self._notifier.send(
                AlertEvent(
                    kind="sale_cancelled_elsewhere",
                    severity=AlertSeverity.WARNING,
                    title=f"앱 밖에서 취소된 매도: {order_words(order.side, order.symbol, order.quantity)}",
                    message=(
                        f"{sold} 전략이 다시 판단해 나머지를 팝니다. 하루에 몇 "
                        "번까지만 그렇게 합니다. 팔지 않으려면 다음 매도를 이 앱에서 취소하거나 전략을 끄세요."
                    ),
                    details={"idempotency_key": order.idempotency_key[:12]},
                    occurred_at_utc=now,
                )
            )
        return OrderStatus.CANCELLED

    async def _report_expired(self, order: OrderRecord, filled: Decimal, now: datetime) -> None:
        await self._store.update_receipt_for_order(
            order.idempotency_key, outcome=DecisionOutcome.ORDER_CANCELLED, observed_at_utc=now
        )
        selling = order.side is OrderSide.SELL
        await self._notifier.send(
            AlertEvent(
                kind="exit_expired_unfilled" if selling else "order_expired_unfilled",
                severity=AlertSeverity.WARNING if selling else AlertSeverity.INFO,
                title=f"다 체결되지 않고 끝남: {order_words(order.side, order.symbol, order.quantity)}",
                message=f"장이 끝날 때까지 {shares(order.quantity)}주 중 {shares(filled)}주가 체결됐습니다.",
                details={"idempotency_key": order.idempotency_key[:12]},
                occurred_at_utc=now,
            )
        )

    async def _find_submitted_order(
        self,
        order: OrderRecord,
        listings: dict[tuple[bool, date, date], tuple[BrokerOrderFill, ...]] | None = None,
    ) -> tuple[list[BrokerOrderFill], BrokerOrderFill | None]:
        """Return broker orders that may be `order`, and the one that provably is it.

        KIS accepts no client order ID, so identity comes from the listed fields. The lookup raises
        rather than return a partial list.
        """
        if not isinstance(self._broker, OrderFillProvider):
            raise OrderResolutionError(
                "broker_lookup_unsupported", "This broker cannot list orders to check against."
            )
        start = order.created_at_utc.astimezone(UTC) - timedelta(days=1)
        end = order.updated_at_utc.astimezone(UTC) + timedelta(days=1)
        domestic = order.symbol.exchange.is_domestic_kr
        listing_key = (domestic, start.date(), end.date())
        rows = listings.get(listing_key) if listings is not None else None
        if rows is None:
            rows = await self._broker.list_order_fills(
                start_date_utc=start, end_date_utc=end, overseas=not domestic, require_complete=True
            )
            if listings is not None:
                listings[listing_key] = rows

        # Read local orders after the broker list, so an order placed meanwhile is already here. The
        # broker lists whole days, so the owner of a row can lie up to a day outside these times.
        claimed: list[tuple[str, datetime]] = []
        rival = False
        for other in await self._store.list_orders_created_between(
            start - timedelta(days=1), end + timedelta(days=1), mode=self._broker.mode
        ):
            if (
                other.idempotency_key == order.idempotency_key
                or other.symbol.ticker != order.symbol.ticker
                or other.side != order.side
            ):
                continue
            if other.broker_order_id is not None:
                claimed.append((_normalize_odno(other.broker_order_id), other.created_at_utc))
            elif other.status not in _TERMINAL_ORDER_STATUSES:
                rival = rival or other.quantity == order.quantity

        possible = [
            row
            for row in rows
            if row.symbol.exchange.is_domestic_kr == domestic
            and row.symbol.ticker == order.symbol.ticker
            and row.side == order.side
            and row.order_qty in (order.quantity, Decimal("0"))
            and not row.is_amendment
            and not _is_claimed(row, claimed)
        ]
        at_that_time = [row for row in possible if not _placed_at_another_time(order, row)]
        if rival or len(at_that_time) != 1:
            return possible, None
        only = at_that_time[0]
        # The adapter sends whole won for KR limit orders.
        sent_price = (
            order.limit_price.quantize(Decimal("1"))
            if order.limit_price is not None and domestic
            else order.limit_price
        )
        proven = (
            only.order_qty == order.quantity
            and (sent_price is None or only.limit_price == sent_price)
            and only.ordered_at_utc is not None
            and order.submit_started_at_utc is not None
            and order.submit_started_at_utc - _SUBMIT_CLOCK_SLACK
            <= only.ordered_at_utc
            <= _submit_ended(order) + _SUBMIT_CLOCK_SLACK
        )
        return possible, only if proven else None

    async def _never_arrived(
        self,
        order: OrderRecord,
        possible: Sequence[BrokerOrderFill],
        now: datetime,
        listings: dict[tuple[bool, date, date], tuple[BrokerOrderFill, ...]],
    ) -> bool:
        """Whether complete lists prove that the broker does not have an unconfirmed order.

        For sales, and for purchases that a crash cut off. Another purchase whose answer was lost
        stays with the operator. Two lists, a minute apart, must agree, the list must have had the
        time that it needed lately, and the account must not have moved by more than the listed
        orders explain.
        """
        key = order.idempotency_key
        if order.side is OrderSide.BUY and order.rejection_reason != INTERRUPTED:
            return False
        if any(not _placed_at_another_time(order, row) for row in possible):
            self._absent_since.pop(key, None)
            return False
        if now - self._absent_since.setdefault(key, now) < _ABSENCE_PROOF:
            return False
        exchange = order.symbol.exchange
        if now - _submit_ended(order) < self._lists[market_of(exchange)].patience:
            return False
        started = order.submit_started_at_utc
        if (
            order.held_qty_before is None
            or started is None
            or exchange_trading_date(exchange, now)
            > exchange_trading_date(exchange, order.created_at_utc)
        ):
            return True
        account = await self._broker.get_account_snapshot()
        domestic = exchange.is_domestic_kr
        rows = next((rows for (kr, _, _), rows in listings.items() if kr == domestic), ())
        explained = sum(
            (
                row.filled_qty if row.side is OrderSide.BUY else -row.filled_qty
                for row in rows
                if row.symbol.ticker == order.symbol.ticker
                and row.ordered_at_utc is not None
                # One from just before is in `held_qty_before` already.
                and row.ordered_at_utc > started
            ),
            Decimal("0"),
        )
        gap = account.underlying_quantity(order.symbol) - order.held_qty_before - explained
        return gap >= 0 if order.side is OrderSide.SELL else gap <= 0

    async def _close_as_not_placed(self, order: OrderRecord, now: datetime) -> None:
        self._absent_since.pop(order.idempotency_key, None)
        await self._store.update_order_status(
            order.idempotency_key,
            status=OrderStatus.REJECTED,
            rejection_reason=NOT_AT_BROKER,
            only_if_non_terminal=True,
        )
        await self._store.update_receipt_for_order(
            order.idempotency_key,
            outcome=DecisionOutcome.HALTED_ERROR,
            reason_params_update={"resolution": NOT_AT_BROKER},
            observed_at_utc=now,
        )
        await self._notifier.send(
            AlertEvent(
                kind="order_unknown_resolved",
                severity=AlertSeverity.WARNING,
                title=f"접수되지 않은 주문: {order_words(order.side, order.symbol, order.quantity)}",
                message=(
                    "답을 받지 못한 주문이 증권사 목록에 없습니다. 접수되지 않은 것으로 보고 전략이 "
                    "다시 판단합니다."
                ),
                details={"idempotency_key": order.idempotency_key[:12]},
                occurred_at_utc=now,
            )
        )

    async def resolve_unknown_submit(
        self,
        idempotency_key: str,
        *,
        reason: str,
        broker_order_id: str | None = None,
        ruled_out: Sequence[str] = (),
        now_utc: datetime | None = None,
    ) -> OrderRecord:
        """Settle an UNKNOWN_SUBMIT order that has no broker number, on the operator's word.

        The broker is asked first, and proof there overrides the operator. A lookup failure, or a
        possible match that the operator has not ruled out by number, refuses the request.
        Nothing is ever resubmitted.
        """
        now = (now_utc or datetime.now(UTC)).astimezone(UTC)
        async with self._reconcile_lock:
            order = await self._store.get_order(idempotency_key)
            if order is None:
                raise KeyError(f"Order not found: {idempotency_key!r}")
            if order.status != OrderStatus.UNKNOWN_SUBMIT or order.broker_order_id is not None:
                raise OrderResolutionError(
                    "order_not_awaiting_resolution",
                    "Only an unconfirmed order without a broker number can be resolved.",
                )
            if self._is_of_other_account(order):
                raise OrderResolutionError(
                    "order_of_other_trading_mode",
                    "This order was sent in another trading mode. Resolve it there.",
                )
            if now < order.updated_at_utc + _SUBMIT_SETTLE_TIME:
                raise OrderResolutionError(
                    "order_outcome_too_recent",
                    "The broker may still list this order. Try again in two minutes.",
                )
            possible, match = await self._find_submitted_order(order)
            if match is None and broker_order_id is not None:
                wanted = _normalize_odno(broker_order_id)
                named = [r for r in possible if _normalize_odno(r.broker_order_id) == wanted]
                if len(named) != 1:
                    raise OrderResolutionError(
                        "broker_order_not_a_match",
                        f"Broker order {broker_order_id!r} does not match this order.",
                        [r.broker_order_id for r in possible],
                    )
                match = named[0]
            if match is None:
                excluded = {_normalize_odno(number) for number in ruled_out}
                open_rows = [
                    r.broker_order_id
                    for r in possible
                    if _normalize_odno(r.broker_order_id) not in excluded
                ]
                if open_rows:
                    raise OrderResolutionError(
                        "order_may_exist_at_broker",
                        "The broker lists an order that may be this one.",
                        open_rows,
                    )

            verdict = f"placed as {match.broker_order_id}" if match is not None else "not_placed"
            if match is None and possible:
                verdict += f", ruled out {', '.join(r.broker_order_id for r in possible)}"
            # Audit first: a crash after this leaves the order unresolved, never resolved unaudited.
            await self._store.record_intervention(
                build_intervention_event(
                    kind="unknown_order_resolved",
                    occurred_at_utc=now,
                    workflow_id=order.strategy_id,
                    symbol=order.symbol,
                    order_idempotency_key=idempotency_key,
                    reason=f"{verdict}: {reason}",
                )
            )
            if match is not None:
                await self._apply_broker_order(order, match, now)
            else:
                await self._store.update_order_status(
                    idempotency_key,
                    status=OrderStatus.REJECTED,
                    rejection_reason=f"operator_confirmed_not_placed ({reason})",
                    only_if_non_terminal=True,
                )
                await self._store.update_receipt_for_order(
                    idempotency_key,
                    outcome=DecisionOutcome.HALTED_ERROR,
                    reason_params_update={"resolution": "operator_confirmed_not_placed"},
                    observed_at_utc=now,
                )
            await self._notifier.send(
                AlertEvent(
                    kind="order_unknown_resolved",
                    severity=AlertSeverity.WARNING,
                    title=f"확인 안 된 주문을 정리함: {order_words(order.side, order.symbol, order.quantity)}",
                    message=(
                        "증권사에 접수된 주문으로 확인했습니다."
                        if match is not None
                        else "접수되지 않은 주문으로 정리했습니다."
                    ),
                    details={"idempotency_key": idempotency_key[:12]},
                    occurred_at_utc=now,
                )
            )
            resolved = await self._store.get_order(idempotency_key)
            assert resolved is not None
            return resolved

    async def expire_stale_approvals(self, now_utc: datetime | None = None) -> int:
        """Close every approval whose time ran out, each with a receipt and an alert.

        Returns 0 while an approval is being decided: that order may be on its way to the broker,
        so its approval must not turn into an expired one. The next call picks up the rest.
        """
        if self._approval_lock.locked():
            return 0
        now = (now_utc or datetime.now(UTC)).astimezone(UTC)
        async with self._approval_lock:
            stale = await self._store.list_stale_approvals(now)
            for approval in stale:
                await self._expire_approval(approval, now)
            return len(stale)

    async def _expire_approval(self, approval: PendingApproval, now: datetime) -> None:
        # Receipt first, with an ID made from the approval: a crash before the next statement
        # repeats this step instead of losing the record.
        intent = approval.intent
        await self._store.save_receipt_with_coalescing(
            DecisionReceipt(
                receipt_id=compute_receipt_id(("approval_expired", approval.approval_id)),
                run_id=intent.run_id,
                schedule_id=approval.schedule_id,
                workflow_id=approval.workflow_id,
                approval_id=approval.approval_id,
                mode=self._broker.mode,
                channel=ExecutionChannel.SCHEDULER,
                execution_policy=ExecutionPolicy.APPROVAL_REQUIRED,
                symbol=intent.symbol,
                side=intent.side,
                quantity=intent.quantity,
                reference_price=intent.reference_price,
                outcome=DecisionOutcome.APPROVAL_EXPIRED,
                primary_reason_code=ReasonCode.APPROVAL_EXPIRED,
                reason_params={
                    "approval_id": approval.approval_id,
                    "expired_at_utc": approval.expires_at_utc.isoformat(),
                },
                decided_at_utc=now,
                last_observed_at_utc=now,
                tags=("approval", DecisionOutcome.APPROVAL_EXPIRED.value),
            )
        )
        expired = await self._store.decide_pending_approval(
            approval.approval_id,
            status=ApprovalStatus.EXPIRED,
            decision_reason="expired",
            decided_at_utc=now,
        )
        if expired is None:
            return
        await self._notifier.send(
            AlertEvent(
                kind="approval_expired",
                severity=AlertSeverity.WARNING,
                title=f"승인 시간이 지남: {approval.schedule_name}"[:160],
                message=(
                    f"{order_words(intent.side, intent.symbol, intent.quantity)} 제안에 답이 없어 "
                    "주문하지 않았습니다."
                ),
                details={
                    "approval_id": approval.approval_id,
                    "schedule_id": approval.schedule_id,
                },
                occurred_at_utc=now,
            )
        )

    async def approve_pending_order(
        self,
        approval_id: str,
        *,
        reason: str = "",
        now_utc: datetime | None = None,
    ) -> tuple[PendingApproval, OrderRecord]:
        """Approve a pending order proposal and execute strictly through process_intent (B.1)."""
        now = (now_utc or datetime.now(UTC)).astimezone(UTC)
        async with self._approval_lock:
            approval = await self._store.get_pending_approval(approval_id)
            if approval is None:
                raise KeyError(f"Approval not found: {approval_id!r}")
            if approval.status != ApprovalStatus.PENDING:
                raise BrokerRejectedError(
                    f"Approval {approval_id!r} is already {approval.status.value}."
                )
            if approval.expires_at_utc <= now:
                await self._expire_approval(approval, now)
                raise BrokerRejectedError(f"Approval {approval_id!r} has expired.")

            # Fail closed on active Kill Switch before creating any order audit record
            ks = await self._store.get_kill_switch()
            if ks.active:
                raise KillSwitchActiveError(
                    f"Approval {approval_id!r} blocked by active Kill Switch ({ks.reason or 'no reason'})."
                )

            if approval.intent.side is OrderSide.SELL:
                if await self._sold_since(approval):
                    raise RiskRejectedError(["holding_changed_since_proposal"])
                await self.cancel_open_buys(
                    approval.intent.strategy_id, approval.intent.symbol, now_utc=now
                )
            # Re-run full RiskManager, Kill Switch, and idempotency checks at approval time
            order = await self.process_intent(
                approval.intent, now_utc=now, channel=ExecutionChannel.APPROVAL_FLOW
            )
            if order.status == OrderStatus.REJECTED:
                raise RiskRejectedError([order.rejection_reason or "order_previously_rejected"])
            decided = await self._store.decide_pending_approval(
                approval_id,
                status=ApprovalStatus.APPROVED,
                decision_reason=reason or "operator_approved",
                order_idempotency_key=order.idempotency_key,
                decided_at_utc=now,
            )
            if decided is None:
                latest = await self._store.get_pending_approval(approval_id)
                assert latest is not None
                return latest, order
            return decided, order

    async def _sold_since(self, approval: PendingApproval) -> bool:
        """Whether the strategy sold this stock after it proposed how much to sell."""
        intent = approval.intent
        return any(
            order.strategy_id == intent.strategy_id
            and order.side is OrderSide.SELL
            and order.created_at_utc > approval.created_at_utc
            and (order.filled_qty > 0 or order.status not in _TERMINAL_ORDER_STATUSES)
            and order.idempotency_key != compute_idempotency_key(intent)
            for order in await self._store.list_position_orders(intent.symbol, mode=self._broker.mode)
        )

    async def reject_pending_order(
        self,
        approval_id: str,
        *,
        reason: str = "",
        now_utc: datetime | None = None,
    ) -> PendingApproval:
        """Decline a pending order proposal without touching the broker."""
        now = (now_utc or datetime.now(UTC)).astimezone(UTC)
        async with self._approval_lock:
            approval = await self._store.get_pending_approval(approval_id)
            if approval is None:
                raise KeyError(f"Approval not found: {approval_id!r}")
            if approval.status != ApprovalStatus.PENDING:
                raise BrokerRejectedError(
                    f"Approval {approval_id!r} is already {approval.status.value}."
                )
            decided = await self._store.decide_pending_approval(
                approval_id,
                status=ApprovalStatus.REJECTED,
                decision_reason=reason or "operator_rejected",
                decided_at_utc=now,
            )
            if decided is None:
                raise BrokerRejectedError(f"Approval {approval_id!r} is no longer pending.")
            await self._store.record_intervention(
                build_intervention_event(
                    kind="approval_declined",
                    occurred_at_utc=now,
                    schedule_id=approval.schedule_id,
                    workflow_id=approval.workflow_id,
                    symbol=approval.intent.symbol,
                    approval_id=approval_id,
                    reason=decided.decision_reason,
                )
            )
            await self._notifier.send(
                AlertEvent(
                    kind="approval_rejected",
                    severity=AlertSeverity.INFO,
                    title="제안 거절: "
                    f"{order_words(approval.intent.side, approval.intent.symbol, approval.intent.quantity)}",
                    message="거절한 제안이라 주문하지 않았습니다.",
                    details={"approval_id": approval_id, "schedule_id": approval.schedule_id},
                    occurred_at_utc=now,
                )
            )
            return decided
