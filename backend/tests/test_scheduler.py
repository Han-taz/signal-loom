"""Deterministic tests for StrategyScheduler policies, market hours, Kill Switch, and lifecycle."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from app.db.store import StateStore
from app.domain.models import (
    AccountSnapshot,
    ApprovedOrder,
    Balance,
    BrokerOrderAck,
    Currency,
    Exchange,
    OrderStatus,
    Quote,
    RiskConfig,
    Symbol,
    TradingMode,
)
from app.engine.execution import ExecutionEngine
from app.engine.risk import RiskManager
from app.notifications.base import AlertEvent
from app.scheduler import StrategyScheduler
from app.workflow import (
    ExecutionPolicy,
    WorkflowEdgeSpec,
    WorkflowGraph,
    WorkflowNodeSpec,
)


class _RecordingNotifier:
    def __init__(self) -> None:
        self.events: list[AlertEvent] = []

    async def send(self, event: AlertEvent) -> None:
        self.events.append(event)

    async def close(self) -> None:
        return None


class _FakePaperBroker:
    name = "kis"
    mode = TradingMode.PAPER

    def __init__(self, quote_price: Decimal = Decimal("75000")) -> None:
        self.quote_price = quote_price
        self.quote_calls = 0
        self.submitted_orders: list[ApprovedOrder] = []

    async def get_quote(self, symbol: Symbol) -> Quote:
        self.quote_calls += 1
        return Quote(
            symbol=symbol,
            last_price=self.quote_price,
            currency=symbol.exchange.currency,
            volume=5000,
            as_of_utc=datetime(2026, 12, 15, 2, 0, tzinfo=UTC),
        )

    async def get_account_snapshot(self) -> AccountSnapshot:
        ts = datetime(2026, 12, 15, 2, 0, tzinfo=UTC)
        return AccountSnapshot(
            balances={
                Currency.KRW: Balance(
                    currency=Currency.KRW,
                    cash_available=Decimal("10000000"),
                    total_equity=Decimal("10000000"),
                    peak_equity=Decimal("10000000"),
                    as_of_utc=ts,
                ),
                Currency.USD: Balance(
                    currency=Currency.USD,
                    cash_available=Decimal("10000"),
                    total_equity=Decimal("10000"),
                    peak_equity=Decimal("10000"),
                    as_of_utc=ts,
                ),
            }
        )

    async def submit_order(self, order: ApprovedOrder) -> BrokerOrderAck:
        self.submitted_orders.append(order)
        return BrokerOrderAck(
            broker_order_id=f"PAPER-{len(self.submitted_orders)}",
            status=OrderStatus.SUBMITTED,
            submitted_at_utc=datetime(2026, 12, 15, 2, 0, tzinfo=UTC),
        )

    async def cancel_order(self, symbol: Symbol, broker_order_id: str) -> BrokerOrderAck:
        return BrokerOrderAck(
            broker_order_id=broker_order_id,
            status=OrderStatus.CANCELLED,
            submitted_at_utc=datetime(2026, 12, 15, 2, 0, tzinfo=UTC),
        )

    async def close(self) -> None:
        return None


def _buy_workflow(symbol: Symbol) -> WorkflowGraph:
    sym_cfg = {"exchange": symbol.exchange.value, "ticker": symbol.ticker}
    return WorkflowGraph(
        id="wf-sched-buy",
        name="Scheduled Buy Test",
        nodes=(
            WorkflowNodeSpec(id="data", type="ohlcv_data", config={"symbol": sym_cfg, "lookback": 5}),
            WorkflowNodeSpec(
                id="sma",
                type="indicator",
                config={"source_node_id": "data", "indicator": "sma", "period": 1},
            ),
            WorkflowNodeSpec(
                id="cond",
                type="condition_filter",
                config={
                    "left_node_id": "sma",
                    "operator": "gt",
                    "threshold": "50000",
                    "emit_direction": "bullish",
                    "else_direction": "neutral",
                },
            ),
            WorkflowNodeSpec(
                id="sizer",
                type="position_sizer",
                config={
                    "signal_node_id": "cond",
                    "sizing_mode": "fixed_qty",
                    "fixed_quantity": "2",
                },
            ),
            WorkflowNodeSpec(
                id="intent",
                type="order_intent",
                config={"source_node_id": "sizer", "order_kind": "market"},
            ),
        ),
        edges=(
            WorkflowEdgeSpec(id="e1", source="data", target="sma"),
            WorkflowEdgeSpec(id="e2", source="sma", target="cond"),
            WorkflowEdgeSpec(id="e3", source="cond", target="sizer"),
            WorkflowEdgeSpec(id="e4", source="sizer", target="intent"),
        ),
    )


def _risk_config() -> RiskConfig:
    return RiskConfig(
        max_order_notional_krw=Decimal("5000000"),
        max_order_notional_usd=Decimal("5000"),
        max_symbol_weight=Decimal("0.5"),
        max_daily_loss_pct=Decimal("0.05"),
        max_drawdown_pct=Decimal("0.15"),
        enforce_market_hours=False,
    )


@pytest.mark.asyncio
async def test_scheduler_enforces_dry_run_approval_and_auto_policies(tmp_path: Path) -> None:
    store = StateStore(tmp_path / "sched.db")
    await store.open()
    broker = _FakePaperBroker()
    notifier = _RecordingNotifier()
    execution = ExecutionEngine(
        broker=broker,
        risk_manager=RiskManager(_risk_config()),
        store=store,
        notifier=notifier,
    )
    scheduler = StrategyScheduler(
        store=store, broker=broker, execution=execution, notifier=notifier
    )

    try:
        wf = _buy_workflow(Symbol(exchange=Exchange.KRX, ticker="005930"))
        await store.save_workflow(
            workflow_id=wf.id,
            name=wf.name,
            schema_version=wf.schema_version,
            graph_json=wf.model_dump_json(),
        )
        # Tuesday 11:00 KST = 02:00 UTC (KRX open)
        krx_open_utc = datetime(2026, 12, 15, 2, 0, tzinfo=UTC)

        # 1. DRY_RUN emits intent + INFO alert, zero broker orders
        await store.upsert_schedule(
            schedule_id="s-dry",
            workflow_id=wf.id,
            name="Dry Run",
            enabled=True,
            interval_seconds=60,
            market_hours_only=True,
            execution_policy=ExecutionPolicy.DRY_RUN.value,
        )
        dry_res = await scheduler.execute_schedule("s-dry", now_utc=krx_open_utc)
        assert dry_res.status == "dry_run"
        assert dry_res.intents_emitted == 1
        assert dry_res.orders_submitted == 0
        assert len(broker.submitted_orders) == 0
        assert any(e.kind == "schedule_dry_run" for e in notifier.events)

        # 2. APPROVAL_REQUIRED emits WARNING alert, zero broker orders
        await store.upsert_schedule(
            schedule_id="s-approve",
            workflow_id=wf.id,
            name="Approval Gate",
            enabled=True,
            interval_seconds=60,
            market_hours_only=True,
            execution_policy=ExecutionPolicy.APPROVAL_REQUIRED.value,
        )
        app_res = await scheduler.execute_schedule("s-approve", now_utc=krx_open_utc)
        assert app_res.status == "awaiting_approval"
        assert app_res.intents_emitted == 1
        assert app_res.orders_submitted == 0
        assert len(broker.submitted_orders) == 0
        assert any(e.kind == "schedule_approval_required" for e in notifier.events)

        # 3. AUTO routes through RiskManager -> ExecutionEngine -> BrokerAdapter
        await store.upsert_schedule(
            schedule_id="s-auto",
            workflow_id=wf.id,
            name="Auto Paper",
            enabled=True,
            interval_seconds=60,
            market_hours_only=True,
            execution_policy=ExecutionPolicy.AUTO.value,
        )
        auto_res = await scheduler.execute_schedule("s-auto", now_utc=krx_open_utc)
        assert auto_res.status == "completed"
        assert auto_res.intents_emitted == 1
        assert auto_res.orders_submitted == 1
        assert len(broker.submitted_orders) == 1
    finally:
        await store.close()


@pytest.mark.asyncio
async def test_scheduler_respects_market_hours_and_kill_switch_fail_closed(tmp_path: Path) -> None:
    store = StateStore(tmp_path / "sched_guard.db")
    await store.open()
    broker = _FakePaperBroker()
    execution = ExecutionEngine(broker=broker, risk_manager=RiskManager(_risk_config()), store=store)
    scheduler = StrategyScheduler(store=store, broker=broker, execution=execution)

    try:
        wf = _buy_workflow(Symbol(exchange=Exchange.KRX, ticker="005930"))
        await store.save_workflow(
            workflow_id=wf.id,
            name=wf.name,
            schema_version=wf.schema_version,
            graph_json=wf.model_dump_json(),
        )
        await store.upsert_schedule(
            schedule_id="s-guard",
            workflow_id=wf.id,
            name="Market Guard",
            enabled=True,
            interval_seconds=60,
            market_hours_only=True,
            execution_policy=ExecutionPolicy.AUTO.value,
        )

        # 1. Tuesday 20:00 KST = 11:00 UTC (KRX closed) -> skipped without calling broker.get_quote!
        krx_closed_utc = datetime(2026, 12, 15, 11, 0, tzinfo=UTC)
        closed_res = await scheduler.execute_schedule("s-guard", now_utc=krx_closed_utc)
        assert closed_res.status == "skipped_market_closed"
        assert broker.quote_calls == 0
        assert len(broker.submitted_orders) == 0

        # 2. Kill Switch active -> blocked fail-closed even when market is open
        await store.set_kill_switch(active=True, reason="emergency-halt")
        krx_open_utc = datetime(2026, 12, 15, 2, 0, tzinfo=UTC)
        ks_res = await scheduler.execute_schedule("s-guard", now_utc=krx_open_utc, force=True)
        assert ks_res.status == "blocked_kill_switch"
        assert broker.quote_calls == 0
        assert len(broker.submitted_orders) == 0
    finally:
        await store.close()


@pytest.mark.asyncio
async def test_scheduler_structured_lifecycle_start_tick_and_clean_stop(tmp_path: Path) -> None:
    store = StateStore(tmp_path / "sched_life.db")
    await store.open()
    broker = _FakePaperBroker()
    execution = ExecutionEngine(broker=broker, risk_manager=RiskManager(_risk_config()), store=store)
    scheduler = StrategyScheduler(
        store=store,
        broker=broker,
        execution=execution,
        tick_seconds=0.05,
    )

    try:
        wf = _buy_workflow(Symbol(exchange=Exchange.KRX, ticker="005930"))
        await store.save_workflow(
            workflow_id=wf.id,
            name=wf.name,
            schema_version=wf.schema_version,
            graph_json=wf.model_dump_json(),
        )
        await store.upsert_schedule(
            schedule_id="s-loop",
            workflow_id=wf.id,
            name="Loop Test",
            enabled=True,
            interval_seconds=60,
            market_hours_only=False,
            execution_policy=ExecutionPolicy.DRY_RUN.value,
        )

        await scheduler.start()
        assert scheduler.is_running is True
        await asyncio.sleep(0.15)
        await scheduler.stop()
        assert scheduler.is_running is False

        runs = await store.list_workflow_runs(workflow_id=wf.id, limit=10)
        assert len(runs) >= 1
        assert runs[0]["status"] == "dry_run"
    finally:
        await scheduler.stop()
        await store.close()


@pytest.mark.asyncio
async def test_scheduler_persists_rejection_reason_in_last_error(tmp_path: Path) -> None:
    store = StateStore(tmp_path / "sched-reject.db")
    await store.open()
    broker = _FakePaperBroker()
    tight_risk = RiskConfig(
        max_order_notional_krw=Decimal("10000"),
        max_order_notional_usd=Decimal("100"),
        max_symbol_weight=Decimal("0.01"),
        max_daily_loss_pct=Decimal("0.05"),
        max_drawdown_pct=Decimal("0.15"),
        enforce_market_hours=False,
    )
    execution = ExecutionEngine(broker=broker, risk_manager=RiskManager(tight_risk), store=store)
    scheduler = StrategyScheduler(store=store, broker=broker, execution=execution)

    try:
        wf = _buy_workflow(Symbol(exchange=Exchange.KRX, ticker="005930"))
        await store.save_workflow(
            workflow_id=wf.id,
            name=wf.name,
            schema_version=wf.schema_version,
            graph_json=wf.model_dump_json(),
        )
        await store.upsert_schedule(
            schedule_id="s-reject",
            workflow_id=wf.id,
            name="Reject Surface Test",
            enabled=True,
            interval_seconds=60,
            market_hours_only=False,
            execution_policy=ExecutionPolicy.AUTO.value,
        )
        summary = await scheduler.execute_schedule(
            "s-reject",
            now_utc=datetime(2026, 12, 15, 2, 0, tzinfo=UTC),
        )
        assert summary.orders_submitted == 0
        assert summary.orders_rejected == 1
        row = await store.get_schedule("s-reject")
        assert row is not None
        assert row["last_error"] is not None
        assert "order_notional_exceeds_limit" in str(row["last_error"])
    finally:
        await store.close()
