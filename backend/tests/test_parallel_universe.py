"""Deterministic verification suite for Parallel Universe (DecisionReceipt & CounterfactualEngine)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Literal
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI

from app.api.receipt_routes import router as receipt_router
from app.api.routes import AppContainer
from app.backtest.broker import BacktestBroker
from app.backtest.counterfactual import (
    CounterfactualEngine,
    RecordedAIVerdict,
    RecordedVerdictLLMClient,
)
from app.backtest.engine import HistoricalMarketDataProvider
from app.backtest.models import FeeModel
from app.db.store import StateStore
from app.domain.models import (
    AccountSnapshot,
    ApprovalStatus,
    Balance,
    Currency,
    KillSwitchState,
    MarketOrderSpec,
    OrderIntent,
    OrderRecord,
    OrderSide,
    OrderStatus,
    PendingApproval,
    Position,
    RiskConfig,
    RiskRejected,
    Symbol,
    TradingMode,
)
from app.domain.receipts import (
    AIEvaluation,
    DecisionOutcome,
    ReasonCode,
)
from app.engine.execution import ExecutionEngine
from app.engine.receipt_builder import (
    build_intervention_event,
    build_order_risk_receipt,
    build_workflow_receipt,
    compute_evidence_hash,
    compute_receipt_id,
)
from app.engine.risk import RiskManager
from app.engine.risk_state import OpenOrderExposure
from app.market.history_backfill import HistoryBackfillService
from app.notifications.base import CompositeNotifier
from app.scheduler import LiveBrokerMarketDataProvider, StrategyScheduler
from app.workflow.llm import LLMDecision
from app.workflow.models import (
    ExecutionPolicy,
    OHLCVBar,
    SignalDirection,
    WorkflowEdgeSpec,
    WorkflowGraph,
    WorkflowNodeSpec,
)
from app.workflow.runner import WorkflowRunner
from tests.bar_seed import seed_daily_bars

KRX_OPEN_UTC = datetime(2026, 12, 14, 1, 0, tzinfo=UTC)  # 10:00 KST Monday
KRX_CLOSED_UTC = datetime(2026, 12, 13, 12, 0, tzinfo=UTC)  # Sunday


def _base_risk_config(**overrides: object) -> RiskConfig:
    defaults: dict[str, object] = {
        "max_order_notional_krw": Decimal("1000000"),
        "max_order_notional_usd": Decimal("1000"),
        "max_symbol_weight": Decimal("0.20"),
        "max_daily_loss_pct": Decimal("0.05"),
        "max_drawdown_pct": Decimal("0.15"),
        "enforce_market_hours": True,
    }
    defaults.update(overrides)
    return RiskConfig.model_validate(defaults)


def _kr_account(
    *,
    cash: Decimal = Decimal("5000000"),
    equity: Decimal = Decimal("5000000"),
    daily_pnl: Decimal = Decimal("0"),
    peak_equity: Decimal | None = None,
    positions: tuple[Position, ...] = (),
) -> AccountSnapshot:
    return AccountSnapshot(
        balances={
            Currency.KRW: Balance(
                currency=Currency.KRW,
                cash_available=cash,
                total_equity=equity,
                daily_pnl=daily_pnl,
                peak_equity=peak_equity if peak_equity is not None else equity,
                as_of_utc=KRX_OPEN_UTC,
            )
        },
        positions=positions,
    )


def _kr_intent(
    *,
    symbol_str: str = "KRX:005930",
    side: OrderSide = OrderSide.BUY,
    qty: Decimal = Decimal("5"),
    price: Decimal = Decimal("70000"),
    run_id: str = "run-001",
) -> OrderIntent:
    return OrderIntent(
        strategy_id="wf-alpha",
        run_id=run_id,
        symbol=Symbol.parse(symbol_str),
        side=side,
        quantity=qty,
        spec=MarketOrderSpec(),
        reference_price=price,
        rationale="test-intent",
        created_at_utc=KRX_OPEN_UTC,
    )


def _buy_above_threshold_graph(
    symbol: Symbol,
    *,
    threshold: str = "95",
    fixed_qty: str = "10",
    workflow_id: str = "wf-rising",
) -> WorkflowGraph:
    return WorkflowGraph(
        id=workflow_id,
        name="Rising Threshold Strategy",
        execution_policy=ExecutionPolicy.APPROVAL_REQUIRED,
        nodes=(
            WorkflowNodeSpec(
                id="data",
                type="ohlcv_data",
                config={"symbol": symbol.model_dump(), "lookback": 30},
            ),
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
                    "left_field": "value",
                    "operator": "gt",
                    "threshold": threshold,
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
                    "fixed_quantity": fixed_qty,
                },
            ),
            WorkflowNodeSpec(
                id="intent",
                type="order_intent",
                config={"source_node_id": "sizer"},
            ),
        ),
        edges=(
            WorkflowEdgeSpec(id="e1", source="data", target="sma"),
            WorkflowEdgeSpec(id="e2", source="sma", target="cond"),
            WorkflowEdgeSpec(id="e3", source="cond", target="sizer"),
            WorkflowEdgeSpec(id="e4", source="sizer", target="intent"),
        ),
    )


def _rising_bars(
    symbol: Symbol,
    *,
    start_utc: datetime,
    count: int = 10,
    start_price: int = 100,
    step: int = 10,
) -> list[tuple[Symbol, str, datetime, Decimal, Decimal, Decimal, Decimal, int]]:
    rows: list[tuple[Symbol, str, datetime, Decimal, Decimal, Decimal, Decimal, int]] = []
    for idx in range(count):
        ts = start_utc + timedelta(days=idx)
        px = Decimal(str(start_price + idx * step))
        rows.append((symbol, ts.date().isoformat(), ts, px, px, px, px, 1000))
    return rows


# ---------------------------------------------------------------------------
# 1. Deterministic hashing & receipt_id stability
# ---------------------------------------------------------------------------


def test_evidence_hash_and_receipt_id_determinism() -> None:
    payload_a: dict[str, object] = {
        "b": Decimal("70000.00"),
        "a": "KRX:005930",
        "ts": datetime(2026, 12, 14, 1, 0, tzinfo=UTC),
    }
    payload_b: dict[str, object] = {
        "ts": datetime(2026, 12, 14, 1, 0, tzinfo=UTC),
        "a": "KRX:005930",
        "b": Decimal("70000"),
    }
    hash_a = compute_evidence_hash(payload_a)
    hash_b = compute_evidence_hash(payload_b)
    assert len(hash_a) == 64
    assert hash_a == hash_b

    payload_c = dict(payload_a, b=Decimal("70001"))
    assert compute_evidence_hash(payload_c) != hash_a

    rid_1 = compute_receipt_id(("wf", "run-1", "sched-1", "KRX:005930"))
    rid_2 = compute_receipt_id(("wf", "run-1", "sched-1", "KRX:005930"))
    rid_3 = compute_receipt_id(("wf", "run-2", "sched-1", "KRX:005930"))
    assert len(rid_1) == 32
    assert rid_1 == rid_2
    assert rid_1 != rid_3

    iv_1 = build_intervention_event(
        kind="approval_declined",
        occurred_at_utc=KRX_OPEN_UTC,
        schedule_id="sched-1",
        approval_id="ap-001",
    )
    iv_2 = build_intervention_event(
        kind="approval_declined",
        occurred_at_utc=KRX_OPEN_UTC,
        schedule_id="sched-1",
        approval_id="ap-001",
    )
    assert iv_1.event_id == iv_2.event_id
    assert len(iv_1.event_id) == 32


# ---------------------------------------------------------------------------
# 2. Every RiskManager rejection -> exact DecisionOutcome.RISK_REJECTED + ReasonCode
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("case_name", "expected_code", "config", "account", "kill_switch", "intent", "now_utc", "exposure"),
    [
        (
            "kill_switch",
            ReasonCode.RISK_KILL_SWITCH,
            _base_risk_config(),
            _kr_account(),
            KillSwitchState(active=True, reason="emergency", updated_at_utc=KRX_OPEN_UTC),
            _kr_intent(),
            KRX_OPEN_UTC,
            None,
        ),
        (
            "symbol_blocked",
            ReasonCode.RISK_SYMBOL_BLOCKED,
            _base_risk_config(blocked_symbols=frozenset({"KRX:005930"})),
            _kr_account(),
            KillSwitchState(active=False, updated_at_utc=KRX_OPEN_UTC),
            _kr_intent(),
            KRX_OPEN_UTC,
            None,
        ),
        (
            "symbol_not_whitelisted",
            ReasonCode.RISK_SYMBOL_NOT_WHITELISTED,
            _base_risk_config(allowed_symbols=frozenset({"NASDAQ:AAPL"})),
            _kr_account(),
            KillSwitchState(active=False, updated_at_utc=KRX_OPEN_UTC),
            _kr_intent(),
            KRX_OPEN_UTC,
            None,
        ),
        (
            "market_closed",
            ReasonCode.RISK_MARKET_CLOSED,
            _base_risk_config(enforce_market_hours=True),
            _kr_account(),
            KillSwitchState(active=False, updated_at_utc=KRX_CLOSED_UTC),
            _kr_intent(),
            KRX_CLOSED_UTC,
            None,
        ),
        (
            "order_notional",
            ReasonCode.RISK_ORDER_NOTIONAL,
            _base_risk_config(max_order_notional_krw=Decimal("100000")),
            _kr_account(),
            KillSwitchState(active=False, updated_at_utc=KRX_OPEN_UTC),
            _kr_intent(qty=Decimal("5"), price=Decimal("70000")),
            KRX_OPEN_UTC,
            None,
        ),
        (
            "missing_balance",
            ReasonCode.RISK_MISSING_BALANCE,
            _base_risk_config(),
            AccountSnapshot(balances={}, positions=()),
            KillSwitchState(active=False, updated_at_utc=KRX_OPEN_UTC),
            _kr_intent(),
            KRX_OPEN_UTC,
            None,
        ),
        (
            "daily_loss",
            ReasonCode.RISK_DAILY_LOSS,
            _base_risk_config(max_daily_loss_pct=Decimal("0.05")),
            _kr_account(daily_pnl=Decimal("-300000")),
            KillSwitchState(active=False, updated_at_utc=KRX_OPEN_UTC),
            _kr_intent(),
            KRX_OPEN_UTC,
            None,
        ),
        (
            "max_drawdown",
            ReasonCode.RISK_MAX_DRAWDOWN,
            _base_risk_config(max_drawdown_pct=Decimal("0.10")),
            _kr_account(equity=Decimal("4000000"), peak_equity=Decimal("5000000")),
            KillSwitchState(active=False, updated_at_utc=KRX_OPEN_UTC),
            _kr_intent(),
            KRX_OPEN_UTC,
            None,
        ),
        (
            "insufficient_cash",
            ReasonCode.RISK_INSUFFICIENT_CASH,
            _base_risk_config(),
            _kr_account(cash=Decimal("100000"), equity=Decimal("5000000")),
            KillSwitchState(active=False, updated_at_utc=KRX_OPEN_UTC),
            _kr_intent(qty=Decimal("5"), price=Decimal("70000")),
            KRX_OPEN_UTC,
            None,
        ),
        (
            "open_order_cash_exposure",
            ReasonCode.RISK_OPEN_ORDER_EXPOSURE,
            _base_risk_config(),
            _kr_account(cash=Decimal("500000"), equity=Decimal("5000000")),
            KillSwitchState(active=False, updated_at_utc=KRX_OPEN_UTC),
            _kr_intent(qty=Decimal("5"), price=Decimal("70000")),
            KRX_OPEN_UTC,
            OpenOrderExposure(reserved_buy_notional_by_currency={Currency.KRW: Decimal("300000")}),
        ),
        (
            "non_positive_equity",
            ReasonCode.RISK_NON_POSITIVE_EQUITY,
            _base_risk_config(),
            _kr_account(cash=Decimal("500000"), equity=Decimal("0")),
            KillSwitchState(active=False, updated_at_utc=KRX_OPEN_UTC),
            _kr_intent(qty=Decimal("5"), price=Decimal("70000")),
            KRX_OPEN_UTC,
            None,
        ),
        (
            "symbol_weight",
            ReasonCode.RISK_SYMBOL_WEIGHT,
            _base_risk_config(max_symbol_weight=Decimal("0.05")),
            _kr_account(cash=Decimal("5000000"), equity=Decimal("5000000")),
            KillSwitchState(active=False, updated_at_utc=KRX_OPEN_UTC),
            _kr_intent(qty=Decimal("5"), price=Decimal("70000")),
            KRX_OPEN_UTC,
            None,
        ),
        (
            "insufficient_position",
            ReasonCode.RISK_INSUFFICIENT_POSITION,
            _base_risk_config(),
            _kr_account(positions=()),
            KillSwitchState(active=False, updated_at_utc=KRX_OPEN_UTC),
            _kr_intent(side=OrderSide.SELL, qty=Decimal("5"), price=Decimal("70000")),
            KRX_OPEN_UTC,
            None,
        ),
    ],
)
def test_every_risk_rejection_maps_to_exact_reason_code_and_check(
    case_name: str,
    expected_code: ReasonCode,
    config: RiskConfig,
    account: AccountSnapshot,
    kill_switch: KillSwitchState,
    intent: OrderIntent,
    now_utc: datetime,
    exposure: OpenOrderExposure | None,
) -> None:
    rm = RiskManager(config)
    verdict, checks = rm.evaluate_with_checks(
        intent,
        account,
        kill_switch,
        now_utc=now_utc,
        open_exposure=exposure,
    )
    assert isinstance(verdict, RiskRejected), f"Expected rejection for {case_name}"
    receipt, snapshot = build_order_risk_receipt(
        intent,
        account,
        verdict,
        checks,
        mode=TradingMode.PAPER,
        open_exposure=exposure,
        decided_at_utc=now_utc,
    )
    assert receipt.outcome == DecisionOutcome.RISK_REJECTED
    assert receipt.primary_reason_code == expected_code
    assert any(c.rule_code == expected_code and not c.passed for c in snapshot.risk_checks)
    assert receipt.evidence_hash == snapshot.evidence_hash


# ---------------------------------------------------------------------------
# 3. Workflow receipt extraction (non-trade condition + AI veto)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_workflow_receipt_captures_non_trade_condition_and_ai_veto() -> None:
    sym = Symbol.parse("KRX:005930")
    graph = _buy_above_threshold_graph(sym, threshold="200", fixed_qty="5")
    bars = [
        OHLCVBar(
            symbol=sym,
            timestamp_utc=KRX_OPEN_UTC - timedelta(days=1),
            open=Decimal("100"),
            high=Decimal("100"),
            low=Decimal("100"),
            close=Decimal("100"),
            volume=100,
        ),
        OHLCVBar(
            symbol=sym,
            timestamp_utc=KRX_OPEN_UTC,
            open=Decimal("110"),
            high=Decimal("110"),
            low=Decimal("110"),
            close=Decimal("110"),
            volume=100,
        ),
    ]
    broker = BacktestBroker(
        initial_cash_krw=Decimal("5000000"),
        initial_cash_usd=Decimal("5000"),
        kr_fees=FeeModel.kr_default(),
        us_fees=FeeModel.us_default(),
    )
    wf_result = await WorkflowRunner().run(
        graph,
        run_id="wf-hold-1",
        mode=TradingMode.PAPER,
        as_of_utc=KRX_OPEN_UTC,
        market=HistoricalMarketDataProvider({sym: bars}),
        portfolio=broker,
    )
    account = await broker.get_account_snapshot()
    receipt, snapshot = build_workflow_receipt(
        wf_result,
        schedule_id="sched-1",
        graph=graph,
        account=account,
        execution_policy=ExecutionPolicy.AUTO,
    )
    assert receipt.outcome == DecisionOutcome.HOLD_NO_SIGNAL
    assert receipt.primary_reason_code == ReasonCode.CONDITION_NOT_MET
    assert len(snapshot.indicators) == 1
    assert snapshot.indicators[0].indicator == "sma"
    assert snapshot.indicators[0].value == Decimal("110.00000000")
    assert len(snapshot.conditions) == 1
    assert snapshot.conditions[0].passed is False
    assert snapshot.conditions[0].right_value == Decimal("200")

    # AI veto case (low confidence)
    ai_graph = WorkflowGraph(
        id="wf-ai-veto",
        name="AI Veto Test",
        nodes=(
            *graph.nodes[:3],
            WorkflowNodeSpec(
                id="ai",
                type="ai_signal",
                config={
                    "source_node_id": "cond",
                    "min_confidence": "0.75",
                    "non_inverting": True,
                },
            ),
            WorkflowNodeSpec(
                id="sizer",
                type="position_sizer",
                config={"signal_node_id": "ai", "sizing_mode": "fixed_qty", "fixed_quantity": "5"},
            ),
            WorkflowNodeSpec(id="intent", type="order_intent", config={"source_node_id": "sizer"}),
        ),
        edges=(
            WorkflowEdgeSpec(id="e1", source="data", target="sma"),
            WorkflowEdgeSpec(id="e2", source="sma", target="cond"),
            WorkflowEdgeSpec(id="e3", source="cond", target="ai"),
            WorkflowEdgeSpec(id="e4", source="ai", target="sizer"),
            WorkflowEdgeSpec(id="e5", source="sizer", target="intent"),
        ),
    )
    # Trigger cond (threshold 50 < close 110), then AI returns low confidence 0.40
    ai_graph_trigger = ai_graph.model_copy(
        update={
            "nodes": tuple(
                n.model_copy(update={"config": {**n.config, "threshold": "50"}})
                if n.id == "cond"
                else n
                for n in ai_graph.nodes
            )
        }
    )
    fake_llm = AsyncMock()
    fake_llm.evaluate_signal.return_value = LLMDecision(
        direction=SignalDirection.BULLISH,
        confidence=Decimal("0.40"),
        rationale="Weak volume confirmation",
    )
    ai_res = await WorkflowRunner().run(
        ai_graph_trigger,
        run_id="wf-ai-veto-1",
        mode=TradingMode.PAPER,
        as_of_utc=KRX_OPEN_UTC,
        market=HistoricalMarketDataProvider({sym: bars}),
        portfolio=broker,
        llm=fake_llm,
    )
    ai_receipt, ai_snap = build_workflow_receipt(
        ai_res,
        schedule_id="sched-ai",
        graph=ai_graph_trigger,
        account=account,
    )
    assert ai_receipt.outcome == DecisionOutcome.AI_VETOED
    assert ai_receipt.primary_reason_code == ReasonCode.AI_VETO_LOW_CONFIDENCE
    assert ai_snap.ai_evaluation is not None
    assert ai_snap.ai_evaluation.guard_outcome == "vetoed_low_confidence"
    assert ai_snap.ai_evaluation.confidence == Decimal("0.40")


@pytest.mark.asyncio
async def test_recorded_verdict_llm_client_replays_offline() -> None:
    sym = Symbol.parse("NASDAQ:AAPL")
    verdict = RecordedAIVerdict(
        decided_at_utc=KRX_OPEN_UTC,
        symbol_canonical=sym.canonical,
        evaluation=AIEvaluation(
            node_id="ai",
            model="gpt-4o-mini",
            upstream_direction="bullish",
            raw_direction="bullish",
            effective_direction="bullish",
            confidence=Decimal("0.82"),
            min_confidence=Decimal("0.60"),
            guard_outcome="confirmed",
            rationale="Recorded trend confirmation",
        ),
    )
    client = RecordedVerdictLLMClient((verdict,))
    exact = await client.evaluate_signal(
        symbol=sym,
        prompt="ignored",
        market_summary={"as_of_utc": KRX_OPEN_UTC.isoformat()},
    )
    assert exact.direction == SignalDirection.BULLISH
    assert exact.confidence == Decimal("0.82")
    assert client.hits == 1
    assert client.misses == 0

    missed = await client.evaluate_signal(
        symbol=sym,
        prompt="ignored",
        market_summary={"as_of_utc": (KRX_OPEN_UTC + timedelta(days=5)).isoformat(), "upstream_signal": "bearish"},
    )
    assert missed.direction == SignalDirection.BEARISH
    assert missed.confidence == Decimal("0")
    assert client.misses == 1
    assert await client.list_models() == []
    await client.close()


# ---------------------------------------------------------------------------
# 4. CounterfactualEngine: known-delta math, determinism, zero mutation, insufficient data
# ---------------------------------------------------------------------------


async def _table_counts(store: StateStore) -> dict[str, int]:
    conn = store._require_conn()
    tables = (
        "kill_switch",
        "orders",
        "workflows",
        "workflow_runs",
        "strategy_schedules",
        "market_bars",
        "daily_bar_history",
        "daily_bar_coverage",
        "pending_approvals",
        "evidence_snapshots",
        "decision_receipts",
        "intervention_events",
    )
    counts: dict[str, int] = {}
    for tbl in tables:
        async with conn.execute(f"SELECT COUNT(*) AS c FROM {tbl}") as cur:
            row = await cur.fetchone()
        counts[tbl] = int(row["c"]) if row is not None else 0
    return counts


async def _backdate(store: StateStore, *, table: str, key: str, created_at: datetime) -> None:
    column = {"strategy_schedules": "schedule_id", "workflows": "id"}[table]
    conn = store._require_conn()
    await conn.execute(
        f"UPDATE {table} SET created_at_utc = ? WHERE {column} = ?",
        (created_at.isoformat(), key),
    )
    await conn.commit()


@pytest.mark.asyncio
async def test_counterfactual_known_delta_determinism_and_zero_mutation() -> None:
    store = StateStore(Path(":memory:"))
    await store.open()
    try:
        sym = Symbol.parse("KRX:005930")
        graph = _buy_above_threshold_graph(sym, threshold="95", fixed_qty="10")
        await store.save_workflow(
            workflow_id=graph.id,
            name=graph.name,
            schema_version=1,
            graph_json=graph.model_dump_json(),
        )
        await store.upsert_schedule(
            schedule_id="sched-rising",
            workflow_id=graph.id,
            name="Rising Test Schedule",
            enabled=True,
            interval_seconds=300,
            market_hours_only=True,
            execution_policy=ExecutionPolicy.APPROVAL_REQUIRED.value,
        )

        # 10-bar rising series: 100, 110, 120, ..., 190
        start_utc = datetime(2026, 12, 1, 6, 30, tzinfo=UTC)
        now_utc = start_utc + timedelta(days=9)
        await _backdate(store, table="workflows", key=graph.id, created_at=start_utc)
        await _backdate(store, table="strategy_schedules", key="sched-rising", created_at=start_utc)
        await seed_daily_bars(store, _rising_bars(sym, start_utc=start_utc, count=10))

        # Record a declined BUY approval on bar 0 (price 100, qty 10) + its receipt + intervention
        declined_intent = OrderIntent(
            strategy_id=graph.id,
            run_id="run-bar-0",
            symbol=sym,
            side=OrderSide.BUY,
            quantity=Decimal("10"),
            spec=MarketOrderSpec(),
            reference_price=Decimal("100"),
            rationale="sma > 95",
            created_at_utc=start_utc,
        )
        approval = PendingApproval(
            approval_id="ap-decline-001",
            schedule_id="sched-rising",
            schedule_name="Rising Test Schedule",
            workflow_id=graph.id,
            intent=declined_intent,
            status=ApprovalStatus.REJECTED,
            decision_reason="too nervous",
            created_at_utc=start_utc,
            expires_at_utc=start_utc + timedelta(hours=1),
            decided_at_utc=start_utc + timedelta(minutes=5),
        )
        await store.insert_pending_approval(approval)

        # Build & persist receipt with starting equity = 10,000,000 KRW
        wf_dummy = await WorkflowRunner().run(
            graph,
            run_id="run-bar-0",
            mode=TradingMode.PAPER,
            as_of_utc=start_utc,
            market=HistoricalMarketDataProvider(
                {
                    sym: [
                        OHLCVBar(
                            symbol=sym,
                            timestamp_utc=start_utc,
                            open=Decimal("100"),
                            high=Decimal("100"),
                            low=Decimal("100"),
                            close=Decimal("100"),
                            volume=1000,
                        )
                    ]
                }
            ),
            portfolio=BacktestBroker(
                initial_cash_krw=Decimal("10000000"),
                initial_cash_usd=Decimal("10000"),
                kr_fees=FeeModel.kr_default(),
                us_fees=FeeModel.us_default(),
            ),
        )
        declined_receipt, declined_snap = build_workflow_receipt(
            wf_dummy,
            schedule_id="sched-rising",
            graph=graph,
            account=_kr_account(cash=Decimal("10000000"), equity=Decimal("10000000")),
            approval=approval,
            execution_policy=ExecutionPolicy.APPROVAL_REQUIRED,
        )
        assert declined_receipt.outcome == DecisionOutcome.APPROVAL_DECLINED
        await store.save_receipt_with_coalescing(declined_receipt, evidence=declined_snap)

        intervention = build_intervention_event(
            kind="approval_declined",
            occurred_at_utc=start_utc,
            schedule_id="sched-rising",
            workflow_id=graph.id,
            symbol=sym,
            linked_receipt_id=declined_receipt.receipt_id,
            approval_id=approval.approval_id,
            reason="too nervous",
        )
        await store.record_intervention(intervention)

        counts_before = await _table_counts(store)

        zero_fees = FeeModel(
            commission_rate=Decimal("0"),
            sell_tax_rate=Decimal("0"),
            slippage_rate=Decimal("0"),
        )
        engine = CounterfactualEngine(kr_fees=zero_fees, us_fees=zero_fees)
        risk_cfg = _base_risk_config(
            max_order_notional_krw=Decimal("10000000"),
            max_symbol_weight=Decimal("1.0"),
        )

        report_1 = await engine.compare(
            store,
            risk_cfg,
            "sched-rising",
            window_days=15,
            scenario="pure_strategy",
            now_utc=now_utc,
        )
        report_2 = await engine.compare(
            store,
            risk_cfg,
            "sched-rising",
            window_days=15,
            scenario="pure_strategy",
            now_utc=now_utc,
        )

        # 1. Byte-identical replay determinism
        assert report_1.model_dump_json() == report_2.model_dump_json()

        # 2. Zero StateStore mutation proof
        counts_after = await _table_counts(store)
        assert counts_after == counts_before

        # 3. Exact known-delta math proof:
        # Bought 10 shares at 100 on bar 0, final close 190 -> +900 KRW gain vs 0 KRW actual
        assert report_1.insufficient_data is False
        assert report_1.bar_count == 10
        assert len(report_1.actual_curve) == 10
        assert len(report_1.counterfactual_curve) == 10
        assert report_1.actual_metrics.final_equity == Decimal("10000000.0000")
        assert report_1.counterfactual_metrics.final_equity == Decimal("10000900.0000")
        assert report_1.equity_delta == Decimal("900.0000")
        assert report_1.return_delta_pct == Decimal("0.0090")
        assert report_1.intervention_counts == {"approval_declined": 1}

        # 4. Linked divergence points straight to declined_receipt.receipt_id
        assert len(report_1.divergences) >= 1
        top_div = report_1.divergences[0]
        assert top_div.divergence_kind == "approval_declined"
        assert top_div.linked_receipt_id == declined_receipt.receipt_id
        assert top_div.estimated_pnl_impact == Decimal("900.0000")

        # 5. approve_all_only scenario produces identical +900 delta when only intervention was decline
        approve_all = await engine.compare(
            store,
            risk_cfg,
            "sched-rising",
            window_days=15,
            scenario="approve_all_only",
            now_utc=now_utc,
        )
        assert approve_all.equity_delta == Decimal("900.0000")
        assert approve_all.counterfactual_metrics.total_fills == 1
        assert await _table_counts(store) == counts_before
    finally:
        await store.close()


@pytest.mark.asyncio
async def test_counterfactual_insufficient_bars_returns_honest_flag() -> None:
    store = StateStore(Path(":memory:"))
    await store.open()
    try:
        sym = Symbol.parse("KRX:005930")
        graph = _buy_above_threshold_graph(sym, workflow_id="wf-thin")
        await store.save_workflow(
            workflow_id=graph.id,
            name=graph.name,
            schema_version=1,
            graph_json=graph.model_dump_json(),
        )
        await store.upsert_schedule(
            schedule_id="sched-thin",
            workflow_id=graph.id,
            name="Thin Bars",
            enabled=True,
            interval_seconds=300,
            market_hours_only=True,
            execution_policy=ExecutionPolicy.AUTO.value,
        )
        long_ago = KRX_OPEN_UTC - timedelta(days=60)
        await _backdate(store, table="workflows", key=graph.id, created_at=long_ago)
        await _backdate(store, table="strategy_schedules", key="sched-thin", created_at=long_ago)
        # Insert only 1 bar -> must NOT fabricate prices
        await seed_daily_bars(store, _rising_bars(sym, start_utc=KRX_OPEN_UTC, count=1))

        report = await CounterfactualEngine().compare(
            store,
            _base_risk_config(),
            "sched-thin",
            window_days=30,
            now_utc=KRX_OPEN_UTC,
        )
        assert report.insufficient_data is True
        assert report.bar_count == 1
        assert report.actual_curve == ()
        assert report.counterfactual_curve == ()
        assert report.equity_delta == Decimal("0")
    finally:
        await store.close()


async def _seed_ten_bar_schedule(
    store: StateStore, *, workflow_id: str = "wf-new", schedule_id: str = "sched-new"
) -> tuple[Symbol, datetime, datetime]:
    """Save a strategy that would have bought on the first of 10 rising daily bars."""
    sym = Symbol.parse("KRX:005930")
    graph = _buy_above_threshold_graph(
        sym, workflow_id=workflow_id, threshold="95", fixed_qty="10"
    )
    await store.save_workflow(
        workflow_id=graph.id,
        name=graph.name,
        schema_version=1,
        graph_json=graph.model_dump_json(),
    )
    await _bind_schedule(store, schedule_id=schedule_id, workflow_id=graph.id)
    first_bar = datetime(2026, 12, 1, 6, 30, tzinfo=UTC)
    await seed_daily_bars(store, _rising_bars(sym, start_utc=first_bar, count=10))
    return sym, first_bar, first_bar + timedelta(days=9)


async def _bind_schedule(store: StateStore, *, schedule_id: str, workflow_id: str) -> None:
    await store.upsert_schedule(
        schedule_id=schedule_id,
        workflow_id=workflow_id,
        name="New Schedule",
        enabled=True,
        interval_seconds=300,
        market_hours_only=True,
        execution_policy=ExecutionPolicy.AUTO.value,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("scenario", ["pure_strategy", "approve_all_only"])
async def test_counterfactual_makes_no_claim_for_schedule_created_minutes_ago(
    scenario: Literal["pure_strategy", "approve_all_only"],
) -> None:
    store = StateStore(Path(":memory:"))
    await store.open()
    try:
        _, first_bar, last_bar = await _seed_ten_bar_schedule(store)
        now_utc = last_bar + timedelta(minutes=10)
        created = now_utc - timedelta(minutes=5)
        await _backdate(store, table="workflows", key="wf-new", created_at=first_bar)
        await _backdate(store, table="strategy_schedules", key="sched-new", created_at=created)

        report = await CounterfactualEngine().compare(
            store, _base_risk_config(), "sched-new", scenario=scenario, now_utc=now_utc
        )

        assert report.window_start_utc == created
        assert report.insufficient_data is True
        assert report.bar_count == 0
        assert report.equity_delta == Decimal("0")
        assert report.divergences == ()
    finally:
        await store.close()


@pytest.mark.asyncio
async def test_counterfactual_window_starts_at_schedule_creation() -> None:
    store = StateStore(Path(":memory:"))
    await store.open()
    try:
        _, first_bar, last_bar = await _seed_ten_bar_schedule(store)
        created = first_bar + timedelta(days=6, hours=1)
        await _backdate(store, table="workflows", key="wf-new", created_at=first_bar)
        await _backdate(store, table="strategy_schedules", key="sched-new", created_at=created)
        zero_fees = FeeModel(
            commission_rate=Decimal("0"), sell_tax_rate=Decimal("0"), slippage_rate=Decimal("0")
        )

        report = await CounterfactualEngine(kr_fees=zero_fees, us_fees=zero_fees).compare(
            store,
            _base_risk_config(max_symbol_weight=Decimal("1.0")),
            "sched-new",
            now_utc=last_bar,
        )

        # Bars run 100..190; the first one after creation closes at 170.
        assert report.insufficient_data is False
        assert report.window_start_utc == created
        assert report.bar_count == 3
        assert all(point.timestamp_utc >= created for point in report.counterfactual_curve)
        assert report.equity_delta == Decimal("200.0000")
    finally:
        await store.close()


@pytest.mark.asyncio
async def test_counterfactual_ignores_history_from_before_schedule_was_rebound() -> None:
    """Studio reuses one default schedule_id, so an old row can point at a brand-new strategy."""
    store = StateStore(Path(":memory:"))
    await store.open()
    try:
        _, first_bar, last_bar = await _seed_ten_bar_schedule(store, workflow_id="wf-old")
        await _backdate(store, table="strategy_schedules", key="sched-new", created_at=first_bar)

        # Saving the same binding again keeps the original start.
        await _bind_schedule(store, schedule_id="sched-new", workflow_id="wf-old")
        kept = await store.get_schedule("sched-new")
        assert kept is not None and kept["created_at_utc"] == first_bar.isoformat()

        await _seed_ten_bar_schedule(store, workflow_id="wf-fresh")
        await _backdate(store, table="workflows", key="wf-fresh", created_at=first_bar)
        rebound = await store.get_schedule("sched-new")
        assert rebound is not None
        assert datetime.fromisoformat(str(rebound["created_at_utc"])) > last_bar

        report = await CounterfactualEngine().compare(
            store, _base_risk_config(), "sched-new", now_utc=last_bar
        )
        assert report.insufficient_data is True
    finally:
        await store.close()


@pytest.mark.asyncio
async def test_counterfactual_row_rebound_before_upgrade_starts_at_workflow_creation() -> None:
    store = StateStore(Path(":memory:"))
    await store.open()
    try:
        _, first_bar, last_bar = await _seed_ten_bar_schedule(store)
        workflow_created = last_bar - timedelta(minutes=5)
        await _backdate(store, table="strategy_schedules", key="sched-new", created_at=first_bar)
        await _backdate(store, table="workflows", key="wf-new", created_at=workflow_created)

        report = await CounterfactualEngine().compare(
            store, _base_risk_config(), "sched-new", now_utc=last_bar
        )

        assert report.window_start_utc == workflow_created
        assert report.insufficient_data is True
    finally:
        await store.close()


# ---------------------------------------------------------------------------
# 5. FastAPI standalone receipt router endpoint tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_receipt_router_endpoints_and_404_and_window_clamping() -> None:
    store = StateStore(Path(":memory:"))
    await store.open()
    try:
        sym = Symbol.parse("KRX:005930")
        graph = _buy_above_threshold_graph(sym, workflow_id="wf-api")
        await store.save_workflow(
            workflow_id=graph.id,
            name=graph.name,
            schema_version=1,
            graph_json=graph.model_dump_json(),
        )
        await store.upsert_schedule(
            schedule_id="sched-api",
            workflow_id=graph.id,
            name="API Schedule",
            enabled=True,
            interval_seconds=300,
            market_hours_only=True,
            execution_policy=ExecutionPolicy.AUTO.value,
        )
        now_utc = datetime.now(UTC)
        start_utc = now_utc - timedelta(days=5)
        long_ago = now_utc - timedelta(days=400)
        await _backdate(store, table="workflows", key=graph.id, created_at=long_ago)
        await _backdate(store, table="strategy_schedules", key="sched-api", created_at=long_ago)
        await seed_daily_bars(store, _rising_bars(sym, start_utc=start_utc, count=5))

        # Persist one RISK_REJECTED receipt and one ORDER_FILLED receipt
        rm = RiskManager(_base_risk_config(max_order_notional_krw=Decimal("100000")))
        intent_rej = _kr_intent(qty=Decimal("5"), price=Decimal("70000"), run_id="api-rej")
        verdict_rej, checks_rej = rm.evaluate_with_checks(
            intent_rej,
            _kr_account(),
            KillSwitchState(active=False, updated_at_utc=KRX_OPEN_UTC),
            now_utc=KRX_OPEN_UTC,
        )
        rec_rej, snap_rej = build_order_risk_receipt(
            intent_rej,
            _kr_account(),
            verdict_rej,
            checks_rej,
            mode=TradingMode.PAPER,
            schedule_id="sched-api",
            workflow_id=graph.id,
            decided_at_utc=now_utc - timedelta(hours=2),
        )
        await store.save_receipt_with_coalescing(rec_rej, evidence=snap_rej)

        rm_ok = RiskManager(_base_risk_config(max_order_notional_krw=Decimal("10000000")))
        intent_ok = _kr_intent(qty=Decimal("2"), price=Decimal("70000"), run_id="api-ok")
        verdict_ok, checks_ok = rm_ok.evaluate_with_checks(
            intent_ok,
            _kr_account(),
            KillSwitchState(active=False, updated_at_utc=KRX_OPEN_UTC),
            now_utc=KRX_OPEN_UTC,
        )
        order_filled = OrderRecord(
            idempotency_key="order-key-00000001",
            strategy_id=graph.id,
            run_id="api-ok",
            symbol=sym,
            side=OrderSide.BUY,
            quantity=Decimal("2"),
            order_kind="market",
            reference_price=Decimal("70000"),
            status=OrderStatus.FILLED,
            broker_order_id="BT-1",
            filled_qty=Decimal("2"),
            avg_fill_price=Decimal("70000"),
            rationale="ok",
            created_at_utc=now_utc - timedelta(hours=1),
            updated_at_utc=now_utc - timedelta(hours=1),
        )
        rec_ok, snap_ok = build_order_risk_receipt(
            intent_ok,
            _kr_account(),
            verdict_ok,
            checks_ok,
            mode=TradingMode.PAPER,
            schedule_id="sched-api",
            workflow_id=graph.id,
            order=order_filled,
            decided_at_utc=now_utc - timedelta(hours=1),
        )
        await store.save_receipt_with_coalescing(rec_ok, evidence=snap_ok)

        broker = BacktestBroker(
            initial_cash_krw=Decimal("10000000"),
            initial_cash_usd=Decimal("10000"),
            kr_fees=FeeModel.kr_default(),
            us_fees=FeeModel.us_default(),
        )
        execution = ExecutionEngine(
            broker=broker,
            risk_manager=RiskManager(_base_risk_config(max_order_notional_krw=Decimal("10000000"), max_symbol_weight=Decimal("1.0"))),
            store=store,
        )
        market_data = LiveBrokerMarketDataProvider(broker, store)
        scheduler = StrategyScheduler(
            store=store,
            broker=broker,
            execution=execution,
            notifier=CompositeNotifier(),
            market_data=market_data,
        )
        app = FastAPI()
        app.state.container = AppContainer(
            mode=TradingMode.PAPER,
            store=store,
            broker=broker,
            execution=execution,
            notifier=CompositeNotifier(),
            scheduler=scheduler,
            market_data=market_data,
            history_backfill=HistoryBackfillService(store=store, history=market_data.history),
        )
        app.include_router(receipt_router)

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            # List all receipts for schedule
            resp_all = await client.get("/api/v1/receipts", params={"schedule_id": "sched-api"})
            assert resp_all.status_code == 200
            items = resp_all.json()
            assert len(items) == 2
            assert items[0]["evidence"] is not None

            # Filter outcome_group=non_trade
            resp_non = await client.get(
                "/api/v1/receipts",
                params={"schedule_id": "sched-api", "outcome_group": "non_trade"},
            )
            assert resp_non.status_code == 200
            non_items = resp_non.json()
            assert len(non_items) == 1
            assert non_items[0]["receipt"]["receipt_id"] == rec_rej.receipt_id

            # Filter by order_key
            resp_ord = await client.get(
                "/api/v1/receipts",
                params={"order_key": "order-key-00000001"},
            )
            assert resp_ord.status_code == 200
            assert len(resp_ord.json()) == 1
            assert resp_ord.json()[0]["receipt"]["receipt_id"] == rec_ok.receipt_id

            # Detail 200 and 404
            resp_det = await client.get(f"/api/v1/receipts/{rec_rej.receipt_id}")
            assert resp_det.status_code == 200
            det_json = resp_det.json()
            assert det_json["receipt"]["primary_reason_code"] == "RISK_ORDER_NOTIONAL"
            assert det_json["evidence"]["evidence_hash"] == snap_rej.evidence_hash

            resp_404 = await client.get("/api/v1/receipts/does-not-exist-123456")
            assert resp_404.status_code == 404

            # Counterfactual endpoint + window_days clamping
            resp_cf = await client.get(
                "/api/v1/schedules/sched-api/counterfactual",
                params={"window_days": 9999, "scenario": "pure_strategy"},
            )
            assert resp_cf.status_code == 200
            cf_json = resp_cf.json()
            assert cf_json["schedule_id"] == "sched-api"
            assert cf_json["insufficient_data"] is False
            start_dt = datetime.fromisoformat(cf_json["window_start_utc"])
            end_dt = datetime.fromisoformat(cf_json["window_end_utc"])
            assert (end_dt - start_dt).days == 365

            resp_cf_404 = await client.get("/api/v1/schedules/missing-sched/counterfactual")
            assert resp_cf_404.status_code == 404
    finally:
        await store.close()
