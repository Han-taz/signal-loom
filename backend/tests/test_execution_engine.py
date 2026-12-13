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
    ApprovedOrder,
    Balance,
    BrokerOrderAck,
    Currency,
    Exchange,
    LimitOrderSpec,
    OrderIntent,
    OrderSide,
    OrderStatus,
    Quote,
    RiskConfig,
    Symbol,
    TradingMode,
)
from app.engine.execution import ExecutionEngine
from app.engine.risk import RiskManager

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
