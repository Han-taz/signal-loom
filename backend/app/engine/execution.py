"""Stateful ExecutionEngine enforcing B.1, idempotency, and Kill Switch re-checks."""

from __future__ import annotations

from datetime import UTC, datetime

from app.brokers.base import BrokerAdapter
from app.db.store import StateStore
from app.domain.errors import (
    BrokerRejectedError,
    BrokerUnavailableError,
    KillSwitchActiveError,
    RiskRejectedError,
)
from app.domain.models import (
    LimitOrderSpec,
    OrderIntent,
    OrderRecord,
    OrderStatus,
    RiskRejected,
    Symbol,
)
from app.engine.risk import RiskManager, compute_idempotency_key


class ExecutionEngine:
    """Sole authorized component allowed to submit or cancel orders on a BrokerAdapter (B.1)."""

    def __init__(
        self,
        broker: BrokerAdapter,
        risk_manager: RiskManager,
        store: StateStore,
    ) -> None:
        self._broker = broker
        self._risk = risk_manager
        self._store = store

    async def process_intent(
        self,
        intent: OrderIntent,
        *,
        now_utc: datetime | None = None,
    ) -> OrderRecord:
        """Evaluate risk, persist idempotently, re-check Kill Switch, and submit to broker."""
        ts = now_utc or datetime.now(UTC)
        idem_key = compute_idempotency_key(intent)

        # 1. Idempotency replay protection: never submit twice for the same key
        existing = await self._store.get_order(idem_key)
        if existing is not None:
            return existing

        # 2. Fetch current persisted Kill Switch + broker account snapshot
        kill_switch = await self._store.get_kill_switch()
        account = await self._broker.get_account_snapshot()

        # 3. Deterministic RiskManager evaluation
        verdict = self._risk.evaluate(intent, account, kill_switch, now_utc=ts)
        limit_price = (
            intent.spec.limit_price if isinstance(intent.spec, LimitOrderSpec) else None
        )

        if isinstance(verdict, RiskRejected):
            rejected_record = OrderRecord(
                idempotency_key=idem_key,
                strategy_id=intent.strategy_id,
                run_id=intent.run_id,
                symbol=intent.symbol,
                side=intent.side,
                quantity=intent.quantity,
                order_kind=intent.spec.kind,
                limit_price=limit_price,
                status=OrderStatus.REJECTED,
                rejection_reason="; ".join(verdict.reasons),
                rationale=intent.rationale,
                created_at_utc=ts,
                updated_at_utc=ts,
            )
            await self._store.insert_order(rejected_record)
            raise RiskRejectedError(list(verdict.reasons))

        approved = verdict.approved_order

        # 4. Persist PENDING_SUBMIT before touching external broker
        pending = OrderRecord(
            idempotency_key=approved.idempotency_key,
            strategy_id=intent.strategy_id,
            run_id=intent.run_id,
            symbol=intent.symbol,
            side=intent.side,
            quantity=intent.quantity,
            order_kind=intent.spec.kind,
            limit_price=limit_price,
            status=OrderStatus.PENDING_SUBMIT,
            rationale=intent.rationale,
            created_at_utc=ts,
            updated_at_utc=ts,
        )
        inserted = await self._store.insert_order(pending)
        if not inserted:
            raced = await self._store.get_order(approved.idempotency_key)
            if raced is not None:
                return raced

        # 5. Re-read Kill Switch right before broker dispatch (defensive pattern)
        latest_ks = await self._store.get_kill_switch()
        if latest_ks.active:
            await self._store.update_order_status(
                approved.idempotency_key,
                status=OrderStatus.REJECTED,
                rejection_reason=f"kill_switch_active_pre_submit ({latest_ks.reason})",
            )
            raise KillSwitchActiveError(
                f"Order blocked by Kill Switch right before broker submission: {latest_ks.reason}"
            )

        # 6. Dispatch to broker; handle explicit rejection vs ambiguous timeout distinctly
        try:
            ack = await self._broker.submit_order(approved)
        except BrokerRejectedError as exc:
            await self._store.update_order_status(
                approved.idempotency_key,
                status=OrderStatus.REJECTED,
                rejection_reason=str(exc),
            )
            raise
        except BrokerUnavailableError as exc:
            await self._store.update_order_status(
                approved.idempotency_key,
                status=OrderStatus.UNKNOWN_SUBMIT,
                rejection_reason=f"transport_uncertain: {exc}",
            )
            raise

        return await self._store.update_order_status(
            approved.idempotency_key,
            status=ack.status,
            broker_order_id=ack.broker_order_id,
        )

    async def request_cancel(self, idempotency_key: str) -> OrderRecord:
        """Cancel a submitted order on the broker and update persisted state."""
        record = await self._store.get_order(idempotency_key)
        if record is None:
            raise KeyError(f"Order not found: {idempotency_key!r}")
        if record.broker_order_id is None:
            raise ValueError(f"Order {idempotency_key!r} has no broker_order_id to cancel.")

        ack = await self._broker.cancel_order(
            Symbol(exchange=record.symbol.exchange, ticker=record.symbol.ticker),
            record.broker_order_id,
        )
        return await self._store.update_order_status(
            idempotency_key,
            status=ack.status,
            broker_order_id=ack.broker_order_id,
        )
