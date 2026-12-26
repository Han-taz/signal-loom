"""Behavioral tests for ExecutionEngine: idempotency, Kill Switch re-check, timeout safety."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from app.db.store import StateStore
from app.domain.errors import (
    BrokerRejectedError,
    BrokerUnavailableError,
    KillSwitchActiveError,
    RiskRejectedError,
)
from app.domain.models import (
    AccountSnapshot,
    ApprovalStatus,
    ApprovedOrder,
    Balance,
    BrokerOrderAck,
    BrokerOrderFill,
    Currency,
    Exchange,
    LimitOrderSpec,
    OrderIntent,
    OrderSide,
    OrderStatus,
    PendingApproval,
    Quote,
    RiskConfig,
    Symbol,
    TradingMode,
)
from app.domain.receipts import ExecutionChannel, ReasonCode
from app.engine.execution import ExecutionEngine
from app.engine.risk import RiskManager
from app.notifications.base import AlertEvent

KRX_OPEN_UTC = datetime(2026, 12, 14, 1, 0, tzinfo=UTC)


class FakeBroker:
    name = "fake"
    mode = TradingMode.PAPER

    def __init__(
        self,
        *,
        on_account: StateStore | None = None,
        activate_ks_during_account_fetch: bool = False,
        fail_with: Exception | None = None,
    ) -> None:
        self.submitted: list[ApprovedOrder] = []
        self.cancelled: list[tuple[Symbol, str]] = []
        self._store = on_account
        self._activate_ks = activate_ks_during_account_fetch
        self._fail_with = fail_with

    async def get_quote(self, symbol: Symbol) -> Quote:
        return Quote(
            symbol=symbol,
            last_price=Decimal("70000"),
            currency=symbol.exchange.currency,
            volume=1000,
            as_of_utc=KRX_OPEN_UTC,
        )

    async def get_account_snapshot(self) -> AccountSnapshot:
        if self._activate_ks and self._store is not None:
            await self._store.set_kill_switch(active=True, reason="mid-run-emergency")
        return AccountSnapshot(
            balances={
                Currency.KRW: Balance(
                    currency=Currency.KRW,
                    cash_available=Decimal("5000000"),
                    total_equity=Decimal("10000000"),
                    peak_equity=Decimal("10000000"),
                    as_of_utc=KRX_OPEN_UTC,
                )
            }
        )

    async def submit_order(self, order: ApprovedOrder) -> BrokerOrderAck:
        self.submitted.append(order)
        if self._fail_with is not None:
            raise self._fail_with
        return BrokerOrderAck(
            broker_order_id=f"ORD-{len(self.submitted)}",
            status=OrderStatus.SUBMITTED,
            submitted_at_utc=KRX_OPEN_UTC,
        )

    async def cancel_order(self, symbol: Symbol, broker_order_id: str) -> BrokerOrderAck:
        self.cancelled.append((symbol, broker_order_id))
        return BrokerOrderAck(
            broker_order_id=broker_order_id,
            status=OrderStatus.CANCELLED,
            submitted_at_utc=KRX_OPEN_UTC,
        )

    async def close(self) -> None:
        return None


def _risk_manager() -> RiskManager:
    return RiskManager(
        RiskConfig(
            max_order_notional_krw=Decimal("1000000"),
            max_order_notional_usd=Decimal("1000"),
            max_symbol_weight=Decimal("0.20"),
            max_daily_loss_pct=Decimal("0.03"),
            max_drawdown_pct=Decimal("0.10"),
            enforce_market_hours=True,
        )
    )


def _intent(run_id: str = "run-1") -> OrderIntent:
    return OrderIntent(
        strategy_id="strat-1",
        run_id=run_id,
        symbol=Symbol(exchange=Exchange.KRX, ticker="005930"),
        side=OrderSide.BUY,
        quantity=Decimal("5"),
        spec=LimitOrderSpec(limit_price=Decimal("70000")),
        reference_price=Decimal("70000"),
    )


async def test_idempotent_replay_does_not_submit_duplicate_order(tmp_path: Path) -> None:
    store = StateStore(tmp_path / "state.db")
    await store.open()
    try:
        broker = FakeBroker()
        engine = ExecutionEngine(broker=broker, risk_manager=_risk_manager(), store=store)

        first = await engine.process_intent(_intent(), now_utc=KRX_OPEN_UTC)
        second = await engine.process_intent(_intent(), now_utc=KRX_OPEN_UTC)

        assert first.status == OrderStatus.SUBMITTED
        assert first.broker_order_id == "ORD-1"
        assert second.idempotency_key == first.idempotency_key
        assert second.broker_order_id == "ORD-1"
        assert len(broker.submitted) == 1
    finally:
        await store.close()


async def test_kill_switch_activated_mid_run_blocks_broker_call(tmp_path: Path) -> None:
    store = StateStore(tmp_path / "state.db")
    await store.open()
    try:
        broker = FakeBroker(on_account=store, activate_ks_during_account_fetch=True)
        engine = ExecutionEngine(broker=broker, risk_manager=_risk_manager(), store=store)

        with pytest.raises(KillSwitchActiveError):
            await engine.process_intent(_intent(), now_utc=KRX_OPEN_UTC)

        assert broker.submitted == []
        orders = await store.list_orders()
        assert len(orders) == 1
        assert orders[0].status == OrderStatus.REJECTED
    finally:
        await store.close()


async def test_transport_timeout_marks_unknown_submit_and_blocks_blind_retry(
    tmp_path: Path,
) -> None:
    store = StateStore(tmp_path / "state.db")
    await store.open()
    try:
        broker = FakeBroker(fail_with=BrokerUnavailableError("read timeout"))
        engine = ExecutionEngine(broker=broker, risk_manager=_risk_manager(), store=store)

        with pytest.raises(BrokerUnavailableError):
            await engine.process_intent(_intent("run-timeout"), now_utc=KRX_OPEN_UTC)

        # Second call with same idempotency_key returns UNKNOWN_SUBMIT without re-calling broker
        replayed = await engine.process_intent(_intent("run-timeout"), now_utc=KRX_OPEN_UTC)
        assert replayed.status == OrderStatus.UNKNOWN_SUBMIT
        assert len(broker.submitted) == 1
    finally:
        await store.close()


async def test_broker_rejection_and_risk_rejection_persist_rejected_audit(
    tmp_path: Path,
) -> None:
    store = StateStore(tmp_path / "state.db")
    await store.open()
    try:
        broker = FakeBroker(fail_with=BrokerRejectedError("invalid tick size"))
        engine = ExecutionEngine(broker=broker, risk_manager=_risk_manager(), store=store)

        with pytest.raises(BrokerRejectedError):
            await engine.process_intent(_intent("run-rej"), now_utc=KRX_OPEN_UTC)

        await store.set_kill_switch(active=True, reason="halt")
        with pytest.raises(RiskRejectedError):
            await engine.process_intent(_intent("run-ks"), now_utc=KRX_OPEN_UTC)

        orders = await store.list_orders()
        assert len(orders) == 2
        assert all(o.status == OrderStatus.REJECTED for o in orders)
    finally:
        await store.close()


async def test_cancel_order_updates_status_to_cancelled(tmp_path: Path) -> None:
    store = StateStore(tmp_path / "state.db")
    await store.open()
    try:
        broker = FakeBroker()
        engine = ExecutionEngine(broker=broker, risk_manager=_risk_manager(), store=store)

        submitted = await engine.process_intent(_intent("run-cancel"), now_utc=KRX_OPEN_UTC)
        cancelled = await engine.request_cancel(submitted.idempotency_key)

        assert cancelled.status == OrderStatus.CANCELLED
        assert len(broker.cancelled) == 1
        assert broker.cancelled[0][1] == "ORD-1"
    finally:
        await store.close()


class _ReconcilingBroker(FakeBroker):
    def __init__(self) -> None:
        super().__init__()
        self.fill_calls = 0
        self.next_fills: list[tuple[str, OrderStatus, Decimal, Decimal, Decimal | None]] = []

    async def submit_order(self, order: ApprovedOrder) -> BrokerOrderAck:
        self.submitted.append(order)
        return BrokerOrderAck(
            broker_order_id="0000013718",
            status=OrderStatus.SUBMITTED,
            submitted_at_utc=KRX_OPEN_UTC,
        )

    async def list_order_fills(
        self,
        *,
        start_date_utc: datetime,
        end_date_utc: datetime,
        overseas: bool = False,
        require_complete: bool = False,
    ) -> tuple[BrokerOrderFill, ...]:
        _ = (start_date_utc, end_date_utc, overseas)
        self.fill_calls += 1
        return tuple(
            BrokerOrderFill(
                broker_order_id=odno,
                symbol=Symbol(exchange=Exchange.KRX, ticker="005930"),
                side=OrderSide.BUY,
                order_qty=Decimal("10"),
                filled_qty=fqty,
                remaining_qty=rqty,
                avg_fill_price=avg,
                status=st,
                as_of_utc=KRX_OPEN_UTC,
            )
            for odno, st, fqty, rqty, avg in self.next_fills
        )


class _RecordingNotifier:
    def __init__(self) -> None:
        self.events: list[str] = []

    async def send(self, event: AlertEvent) -> None:
        self.events.append(event.kind)

    async def close(self) -> None:
        return None


async def test_reconcile_open_orders_transitions_and_blocks_cancel_after_fill(
    tmp_path: Path,
) -> None:
    store = StateStore(tmp_path / "reconcile.db")
    await store.open()
    try:
        broker = _ReconcilingBroker()
        notifier = _RecordingNotifier()
        engine = ExecutionEngine(
            broker=broker,
            risk_manager=_risk_manager(),
            store=store,
            notifier=notifier,
        )

        submitted = await engine.process_intent(
            _intent("run-rec").model_copy(update={"quantity": Decimal("10")}),
            now_utc=KRX_OPEN_UTC,
        )
        assert submitted.status == OrderStatus.SUBMITTED
        assert submitted.broker_order_id == "0000013718"

        # 1. Partial fill (leading-zero normalized ODNO "13718" matches "0000013718")
        broker.next_fills = [
            ("13718", OrderStatus.PARTIALLY_FILLED, Decimal("4"), Decimal("6"), Decimal("70100"))
        ]
        s1 = await engine.reconcile_open_orders(now_utc=KRX_OPEN_UTC)
        assert s1.checked == 1 and s1.updated == 1 and s1.partially_filled == 1
        rec1 = await store.get_order(submitted.idempotency_key)
        assert rec1 is not None
        assert rec1.status == OrderStatus.PARTIALLY_FILLED
        assert rec1.filled_qty == Decimal("4")
        assert rec1.avg_fill_price == Decimal("70100")

        # 2. Full fill -> transitions to FILLED and emits order_filled alert
        broker.next_fills = [
            ("0000013718", OrderStatus.FILLED, Decimal("10"), Decimal("0"), Decimal("70250"))
        ]
        s2 = await engine.reconcile_open_orders(now_utc=KRX_OPEN_UTC)
        assert s2.checked == 1 and s2.updated == 1 and s2.filled == 1
        assert "order_filled" in notifier.events
        rec2 = await store.get_order(submitted.idempotency_key)
        assert rec2 is not None
        assert rec2.status == OrderStatus.FILLED
        assert rec2.filled_qty == Decimal("10")
        assert rec2.avg_fill_price == Decimal("70250")

        # 3. Attempting to cancel an already-FILLED order fails closed without hitting broker
        with pytest.raises(BrokerRejectedError):
            await engine.request_cancel(submitted.idempotency_key)
        assert len(broker.cancelled) == 0

        # 4. Subsequent reconcile with zero open orders makes zero broker API calls
        calls_before = broker.fill_calls
        s3 = await engine.reconcile_open_orders(now_utc=KRX_OPEN_UTC)
        assert s3.checked == 0 and s3.updated == 0
        assert broker.fill_calls == calls_before
    finally:
        await store.close()


async def test_sqlite_store_migrates_legacy_orders_table_without_fill_columns(
    tmp_path: Path,
) -> None:
    import aiosqlite

    db_file = tmp_path / "legacy.db"
    async with aiosqlite.connect(db_file) as raw_conn:
        await raw_conn.execute(
            """
            CREATE TABLE orders (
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
            )
            """
        )
        await raw_conn.execute(
            """
            INSERT INTO orders VALUES (
                'legacy-key-123456', 's1', 'r1', 'KRX:005930', 'buy', '1',
                'market', NULL, 'submitted', '0000013718', NULL, 'legacy',
                '2026-12-17T01:00:00+00:00', '2026-12-17T01:00:00+00:00'
            )
            """
        )
        await raw_conn.commit()

    store = StateStore(db_file)
    await store.open()
    try:
        rec = await store.get_order("legacy-key-123456")
        assert rec is not None
        assert rec.filled_qty == Decimal("0")
        assert rec.avg_fill_price is None
    finally:
        await store.close()


async def test_pending_approval_approve_reject_expiry_and_kill_switch_guards(
    tmp_path: Path,
) -> None:
    from datetime import timedelta

    store = StateStore(tmp_path / "approvals.db")
    await store.open()
    try:
        broker = FakeBroker()
        engine = ExecutionEngine(broker=broker, risk_manager=_risk_manager(), store=store)

        # 1. Queue an approval and verify Kill Switch blocks approval fail-closed
        p1 = PendingApproval(
            approval_id="appr-test-0001",
            schedule_id="sched-1",
            schedule_name="Samsung Approval",
            workflow_id="wf-1",
            intent=_intent("run-appr-1"),
            status=ApprovalStatus.PENDING,
            created_at_utc=KRX_OPEN_UTC,
            expires_at_utc=KRX_OPEN_UTC + timedelta(minutes=30),
        )
        assert await store.insert_pending_approval(p1) is True
        await store.set_kill_switch(active=True, reason="halt")
        with pytest.raises(KillSwitchActiveError):
            await engine.approve_pending_order("appr-test-0001", now_utc=KRX_OPEN_UTC)
        assert len(broker.submitted) == 0

        # Disarm Kill Switch -> approval executes via process_intent & prevents double approve
        await store.set_kill_switch(active=False, reason="clear")
        decided, order = await engine.approve_pending_order(
            "appr-test-0001", reason="looks good", now_utc=KRX_OPEN_UTC
        )
        assert decided.status == ApprovalStatus.APPROVED
        assert decided.order_idempotency_key == order.idempotency_key
        assert order.status == OrderStatus.SUBMITTED
        assert len(broker.submitted) == 1

        with pytest.raises(BrokerRejectedError):
            await engine.approve_pending_order("appr-test-0001", now_utc=KRX_OPEN_UTC)
        assert len(broker.submitted) == 1

        # 2. Expired approval fails closed and marks EXPIRED without touching broker
        p_exp = PendingApproval(
            approval_id="appr-test-exp",
            schedule_id="sched-1",
            schedule_name="Expired Approval",
            workflow_id="wf-1",
            intent=_intent("run-appr-exp"),
            status=ApprovalStatus.PENDING,
            created_at_utc=KRX_OPEN_UTC - timedelta(hours=1),
            expires_at_utc=KRX_OPEN_UTC - timedelta(minutes=1),
        )
        await store.insert_pending_approval(p_exp)
        with pytest.raises(BrokerRejectedError):
            await engine.approve_pending_order("appr-test-exp", now_utc=KRX_OPEN_UTC)
        exp_rec = await store.get_pending_approval("appr-test-exp")
        assert exp_rec is not None and exp_rec.status == ApprovalStatus.EXPIRED
        assert len(broker.submitted) == 1

        # 3. Operator reject marks REJECTED with zero broker calls
        p_rej = PendingApproval(
            approval_id="appr-test-rej",
            schedule_id="sched-1",
            schedule_name="Declined Approval",
            workflow_id="wf-1",
            intent=_intent("run-appr-rej"),
            status=ApprovalStatus.PENDING,
            created_at_utc=KRX_OPEN_UTC,
            expires_at_utc=KRX_OPEN_UTC + timedelta(minutes=30),
        )
        await store.insert_pending_approval(p_rej)
        rejected = await engine.reject_pending_order(
            "appr-test-rej", reason="skip today", now_utc=KRX_OPEN_UTC
        )
        assert rejected.status == ApprovalStatus.REJECTED
        assert rejected.decision_reason == "skip today"
        assert len(broker.submitted) == 1
    finally:
        await store.close()


@pytest.mark.parametrize(
    ("channel", "reason"),
    [
        (None, ReasonCode.MANUAL_ORDER),
        (ExecutionChannel.SCHEDULER, ReasonCode.CONDITION_MET),
        (ExecutionChannel.APPROVAL_FLOW, ReasonCode.APPROVAL_APPROVED),
    ],
)
async def test_the_receipt_says_who_wanted_the_order(
    tmp_path: Path, channel: ExecutionChannel | None, reason: ReasonCode
) -> None:
    store = StateStore(tmp_path / "channel.db")
    await store.open()
    try:
        engine = ExecutionEngine(broker=FakeBroker(), risk_manager=_risk_manager(), store=store)
        order = await (
            engine.process_intent(_intent(), now_utc=KRX_OPEN_UTC)
            if channel is None
            else engine.process_intent(_intent(), now_utc=KRX_OPEN_UTC, channel=channel)
        )
        (receipt,) = await store.list_receipts(limit=5)
        assert receipt.order_idempotency_key == order.idempotency_key
        assert receipt.primary_reason_code == reason
        assert receipt.channel == (channel or ExecutionChannel.MANUAL_UI)
    finally:
        await store.close()
