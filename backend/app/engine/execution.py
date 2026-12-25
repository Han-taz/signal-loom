"""Stateful ExecutionEngine enforcing B.1, idempotency, and Kill Switch re-checks."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from app.brokers.base import BrokerAdapter, OrderFillProvider
from app.db.store import StateStore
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
    ApprovalStatus,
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
from app.engine.receipt_builder import (
    build_intervention_event,
    build_order_risk_receipt,
    compute_receipt_id,
)
from app.engine.risk import RiskManager, compute_idempotency_key
from app.engine.risk_state import AccountRiskHydrator, compute_open_order_exposure
from app.engine.sleep_mode import (
    SleepModeStore,
    ensure_sleep_mode_schema,
    evaluate_sleep_guard,
)
from app.notifications.base import AlertEvent, AlertSeverity, CompositeNotifier, Notifier

_TERMINAL_ORDER_STATUSES = frozenset(
    {OrderStatus.FILLED, OrderStatus.CANCELLED, OrderStatus.REJECTED}
)
_ADOPTED_OUTCOMES = {
    OrderStatus.CANCELLED: DecisionOutcome.ORDER_CANCELLED,
    OrderStatus.REJECTED: DecisionOutcome.BROKER_REJECTED,
}
# The broker may list an order late. Until this has passed, its list neither proves nor disproves
# that an unconfirmed order exists.
_SUBMIT_SETTLE_TIME = timedelta(minutes=2)
# Allowed difference between our clock and the broker's order time. Keep it to seconds: an
# identical order placed by hand outside this window must not be taken for ours.
_SUBMIT_CLOCK_SLACK = timedelta(seconds=10)
# KIS restarts its order numbers every day, so a number identifies an order only near its own time.
_ORDER_NUMBER_REUSE = timedelta(hours=12)

logger = logging.getLogger(__name__)


def _is_claimed(row: BrokerOrderFill, claimed: Sequence[tuple[str, datetime]]) -> bool:
    """Tell whether another local order already owns the broker order in `row`."""
    number = _normalize_odno(row.broker_order_id)
    return any(
        number == owned
        and (row.ordered_at_utc is None or abs(row.ordered_at_utc - at) < _ORDER_NUMBER_REUSE)
        for owned, at in claimed
    )


def _normalize_odno(broker_order_id: str) -> str:
    stripped = broker_order_id.strip().lstrip("0")
    return stripped or "0"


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

    async def _ensure_sleep_ready(self) -> None:
        if not self._sleep_schema_ready:
            await ensure_sleep_mode_schema(self._store)
            self._sleep_schema_ready = True

    async def process_intent(
        self,
        intent: OrderIntent,
        *,
        now_utc: datetime | None = None,
    ) -> OrderRecord:
        """Evaluate risk, persist idempotently, re-check Kill Switch, and submit to broker."""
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
                return existing

            # 1b. Block practice-only strategies in LIVE mode server-side (P0-03)
            if self._broker.mode == TradingMode.LIVE and intent.strategy_id.startswith("radar-practice"):
                raise RiskRejectedError(["practice_order_blocked_in_live_mode"])

            # 1c. Block new BUY submissions while an UNKNOWN_SUBMIT exists for the same symbol (P0-05)
            if (
                self._broker.mode != TradingMode.BACKTEST
                and intent.side == OrderSide.BUY
                and await self._store.has_unresolved_unknown_submit(intent.symbol)
            ):
                raise RiskRejectedError([f"unresolved_unknown_submit_for_symbol:{intent.symbol.canonical}"])

            # 2. Fetch persisted Kill Switch, hydrated broker snapshot (HWM/daily PnL), & open exposure
            kill_switch = await self._store.get_kill_switch()
            raw_account = await self._broker.get_account_snapshot()
            account = await self._hydrator.hydrate(
                raw_account, mode=self._broker.mode, now_utc=ts
            )
            open_exposure = await compute_open_order_exposure(
                self._store, exclude_idempotency_key=idem_key
            )

            # 2b. Verify market-order reference_price against live broker quote (fail closed on broker error; P0-08)
            eval_intent = intent
            if isinstance(intent.spec, MarketOrderSpec) and self._broker.mode != TradingMode.BACKTEST:
                try:
                    live_quote = await self._broker.get_quote(intent.symbol)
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
                            channel=ExecutionChannel.MANUAL_UI,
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
                            channel=ExecutionChannel.MANUAL_UI,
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
                        open_exposure=open_exposure,
                        order=rejected_record,
                        decided_at_utc=ts,
                    )
                    await self._store.save_receipt_with_coalescing(rej_receipt, evidence=rej_ev)
                await self._notifier.send(
                    AlertEvent(
                        kind="order_rejected_risk",
                        severity=AlertSeverity.WARNING,
                        title=f"Risk rejected {intent.side.value.upper()} {intent.symbol.canonical}",
                        message="; ".join(verdict.reasons),
                        details={
                            "strategy_id": intent.strategy_id,
                            "quantity": str(eval_intent.quantity),
                            "idempotency_key": idem_key[:12],
                        },
                        occurred_at_utc=ts,
                    )
                )
                raise RiskRejectedError(list(verdict.reasons))

            approved = verdict.approved_order.model_copy(
                update={"idempotency_key": idem_key}
            )

            # 4. Persist PENDING_SUBMIT before touching external broker (while still holding _submit_lock)
            pending = OrderRecord(
                idempotency_key=approved.idempotency_key,
                strategy_id=intent.strategy_id,
                run_id=intent.run_id,
                symbol=intent.symbol,
                side=intent.side,
                quantity=eval_intent.quantity,
                order_kind=intent.spec.kind,
                limit_price=limit_price,
                reference_price=eval_intent.estimated_price,
                status=OrderStatus.PENDING_SUBMIT,
                rationale=intent.rationale,
                created_at_utc=ts,
                updated_at_utc=ts,
                submit_started_at_utc=datetime.now(UTC),
            )
            inserted = await self._store.insert_order(pending)
            if not inserted:
                raced = await self._store.get_order(approved.idempotency_key)
                if raced is not None:
                    return raced
            if sleep_capped_receipt is not None:
                await self._store.save_receipt_with_coalescing(sleep_capped_receipt)
            elif self._broker.mode != TradingMode.BACKTEST:
                ok_receipt, ok_ev = build_order_risk_receipt(
                    eval_intent,
                    account,
                    verdict,
                    checks,
                    mode=self._broker.mode,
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
                    title=f"Kill Switch blocked {intent.symbol.canonical}",
                    message=latest_ks.reason or "Global Kill Switch active prior to broker dispatch.",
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
                    title=f"Broker rejected {intent.side.value.upper()} {intent.symbol.canonical}",
                    message=str(exc),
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
                    title=f"UNKNOWN_SUBMIT for {intent.symbol.canonical}",
                    message=f"Transport failure after dispatch; reconcile open orders manually: {exc}",
                    details={"idempotency_key": approved.idempotency_key[:12]},
                    occurred_at_utc=ts,
                )
            )
            raise

        submitted = await self._store.update_order_status(
            approved.idempotency_key,
            status=ack.status,
            broker_order_id=ack.broker_order_id,
        )
        await self._notifier.send(
            AlertEvent(
                kind="order_submitted",
                severity=AlertSeverity.INFO,
                title=f"Order submitted: {intent.side.value.upper()} {intent.symbol.canonical}",
                message=f"Qty {intent.quantity} ({intent.spec.kind}) submitted to {self._broker.name.upper()}.",
                details={
                    "broker_order_id": ack.broker_order_id,
                    "mode": self._broker.mode.value,
                    "idempotency_key": approved.idempotency_key[:12],
                },
                occurred_at_utc=ack.submitted_at_utc,
            )
        )
        return submitted

    async def request_cancel(self, idempotency_key: str) -> OrderRecord:
        """Cancel a submitted order on the broker and update persisted state."""
        record = await self._store.get_order(idempotency_key)
        if record is None:
            raise KeyError(f"Order not found: {idempotency_key!r}")
        if record.status in _TERMINAL_ORDER_STATUSES:
            raise BrokerRejectedError(
                f"Order {idempotency_key!r} is already in terminal state {record.status.value}."
            )
        if record.broker_order_id is None:
            raise ValueError(f"Order {idempotency_key!r} has no broker_order_id to cancel.")

        ack = await self._broker.cancel_order(
            Symbol(exchange=record.symbol.exchange, ticker=record.symbol.ticker),
            record.broker_order_id,
        )
        # Preserve original order broker_order_id rather than overwriting with cancel-receipt ODNO (P1-02)
        cancelled = await self._store.update_order_status(
            idempotency_key,
            status=ack.status,
            broker_order_id=record.broker_order_id,
        )
        await self._store.update_receipt_for_order(
            idempotency_key,
            outcome=DecisionOutcome.ORDER_CANCELLED,
            observed_at_utc=ack.submitted_at_utc,
        )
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
        await self._notifier.send(
            AlertEvent(
                kind="order_cancelled",
                severity=AlertSeverity.INFO,
                title=f"Order cancelled: {record.symbol.canonical}",
                message=f"Cancelled broker order {ack.broker_order_id}.",
                details={"idempotency_key": idempotency_key[:12]},
                occurred_at_utc=ack.submitted_at_utc,
            )
        )
        return cancelled

    async def reconcile_open_orders(
        self,
        *,
        now_utc: datetime | None = None,
    ) -> ReconciliationSummary:
        """Sync non-terminal persisted orders against broker execution history."""
        now = (now_utc or datetime.now(UTC)).astimezone(UTC)
        async with self._reconcile_lock:
            open_orders = await self._store.list_reconcilable_orders(limit=None)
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
            earliest = min((o.created_at_utc.astimezone(UTC) for o in numbered), default=now)
            start_utc = max(earliest - timedelta(days=1), now - timedelta(days=89))
            has_kr = any(o.symbol.exchange.is_domestic_kr for o in numbered)
            has_us = any(not o.symbol.exchange.is_domestic_kr for o in numbered)

            fills_by_key: dict[tuple[bool, str], BrokerOrderFill] = {}
            if has_kr:
                for kr_fill in await self._broker.list_order_fills(
                    start_date_utc=start_utc, end_date_utc=now, overseas=False
                ):
                    fills_by_key[(True, _normalize_odno(kr_fill.broker_order_id))] = kr_fill
            if has_us:
                for us_fill in await self._broker.list_order_fills(
                    start_date_utc=start_utc, end_date_utc=now, overseas=True
                ):
                    fills_by_key[(False, _normalize_odno(us_fill.broker_order_id))] = us_fill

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
                    and now >= order.updated_at_utc + _SUBMIT_SETTLE_TIME
                ):
                    try:
                        _, matched = await self._find_submitted_order(order, listings)
                    except BrokerError as exc:
                        # No answer is not evidence. The order stays unknown until a later pass.
                        logger.warning("Unconfirmed order lookup failed: %s", exc)
                if matched is None:
                    unchanged += 1
                    continue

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
        # Never regress a PARTIALLY_FILLED order back to plain SUBMITTED
        if (
            order.status == OrderStatus.PARTIALLY_FILLED
            and next_status == OrderStatus.SUBMITTED
        ):
            next_status = OrderStatus.PARTIALLY_FILLED

        next_filled = max(order.filled_qty, matched.filled_qty)
        next_avg = matched.avg_fill_price or order.avg_fill_price
        next_reason = matched.rejection_reason or order.rejection_reason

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
        invalidate_cache = getattr(self._broker, "invalidate_account_cache", None)
        if callable(invalidate_cache):
            invalidate_cache()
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
                price_txt = f" @ {next_avg}" if next_avg is not None else ""
                await self._notifier.send(
                    AlertEvent(
                        kind="order_filled",
                        severity=AlertSeverity.INFO,
                        title=f"Order filled: {order.side.value.upper()} {order.symbol.canonical}",
                        message=f"Filled {next_filled}/{order.quantity}{price_txt}.",
                        details={
                            "broker_order_id": broker_order_id,
                            "filled_qty": str(next_filled),
                            "avg_fill_price": str(next_avg) if next_avg is not None else "",
                        },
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

        # Read local orders after the broker list, so an order placed meanwhile is already here.
        claimed: list[tuple[str, datetime]] = []
        rival = False
        for other in await self._store.list_orders_created_between(start, end):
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
        if rival or len(possible) != 1:
            return possible, None
        only = possible[0]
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
            <= order.updated_at_utc + _SUBMIT_CLOCK_SLACK
        )
        return possible, only if proven else None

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
                    title=f"Unconfirmed order resolved: {order.symbol.canonical}",
                    message=f"{verdict}: {reason}",
                    details={"idempotency_key": idempotency_key[:12]},
                    occurred_at_utc=now,
                )
            )
            resolved = await self._store.get_order(idempotency_key)
            assert resolved is not None
            return resolved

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
                await self._store.decide_pending_approval(
                    approval_id,
                    status=ApprovalStatus.EXPIRED,
                    decision_reason="expired",
                    decided_at_utc=now,
                )
                raise BrokerRejectedError(f"Approval {approval_id!r} has expired.")

            # Fail closed on active Kill Switch before creating any order audit record
            ks = await self._store.get_kill_switch()
            if ks.active:
                raise KillSwitchActiveError(
                    f"Approval {approval_id!r} blocked by active Kill Switch ({ks.reason or 'no reason'})."
                )

            # Re-run full RiskManager, Kill Switch, and idempotency checks at approval time
            order = await self.process_intent(approval.intent, now_utc=now)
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
                    title=f"Approval declined: {approval.intent.symbol.canonical}",
                    message=decided.decision_reason,
                    details={"approval_id": approval_id, "schedule_id": approval.schedule_id},
                    occurred_at_utc=now,
                )
            )
            return decided
