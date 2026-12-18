"""Deterministic proofs for Wave 0 P0 safety fixes and shared Moonshot foundations."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError

from app.backtest import BacktestConfig, BacktestEngine, FeeModel
from app.backtest.broker import BacktestBroker
from app.brokers.kis.adapter import KISAdapter, KISCredentials
from app.db.store import StateStore
from app.domain.errors import RiskRejectedError
from app.domain.models import (
    ApprovalStatus,
    Currency,
    Exchange,
    MarketOrderSpec,
    OrderIntent,
    OrderSide,
    OrderStatus,
    PendingApproval,
    Position,
    Symbol,
    TradingMode,
)
from app.domain.receipts import (
    DecisionOutcome,
    DecisionReceipt,
    EvidenceSnapshot,
    ExecutionChannel,
    ReasonCode,
)
from app.engine.execution import ExecutionEngine
from app.market.symbols import lookup_catalog_meta
from app.scheduler import StrategyScheduler
from app.workflow import (
    ExecutionPolicy,
    PositionGuardSpec,
    SignalDirection,
    SizingSpec,
    StrategySpec,
    WorkflowEdgeSpec,
    WorkflowGraph,
    WorkflowNodeSpec,
    WorkflowRunner,
)
from app.workflow.llm import LLMDecision
from app.workflow.strategy_spec import (
    EntryRuleSpec,
    IndicatorConditionSpec,
)
from tests.test_backtester import _ohlcv_series, _threshold_buy_sell_workflow
from tests.test_execution_engine import (
    KRX_OPEN_UTC,
    FakeBroker,
    _intent,
    _ReconcilingBroker,
    _risk_manager,
)
from tests.test_scheduler import _buy_workflow, _FakePaperBroker


@pytest.mark.asyncio
async def test_p0_persisted_hwm_and_daily_loss_circuit_breakers_reject_after_drop() -> None:
    """Equity drop from 10M -> 8M (-20%) MUST trigger RiskRejectedError via persisted HWM."""
    store = StateStore(Path(":memory:"))
    await store.open()
    try:
        def _kr_bal(val: str) -> dict[str, object]:
            return {
                "rt_cd": "0",
                "msg_cd": "0",
                "msg1": "ok",
                "output1": [],
                "output2": [{"dnca_tot_amt": val, "tot_evlu_amt": val}],
            }

        def _us_bal(val: str) -> dict[str, object]:
            return {
                "rt_cd": "0",
                "msg_cd": "0",
                "msg1": "ok",
                "output1": [],
                "output2": {"frcr_dncl_amt_2": val},
            }

        adapter = KISAdapter(
            mode=TradingMode.PAPER,
            credentials=KISCredentials("k", "s", "12345678"),
            store=store,
            http_client=AsyncMock(),
            account_cache_ttl_seconds=0,
        )
        adapter._request = AsyncMock(  # type: ignore[method-assign]
            side_effect=[
                _kr_bal("10000000"),
                _us_bal("10000"),
                {"rt_cd": "0", "msg_cd": "0", "msg1": "OK", "output": {"ODNO": "10"}},
                _kr_bal("8000000"),
                _us_bal("8000"),
            ]
        )
        engine = ExecutionEngine(adapter, _risk_manager(), store)

        # First order seeds HWM=10M and opening=10M -> succeeds
        first = await engine.process_intent(_intent("seed-hwm"), now_utc=KRX_OPEN_UTC)
        assert first.status == OrderStatus.SUBMITTED

        # Second order sees equity dropped to 8M (-20% daily & MDD) -> MUST reject
        with pytest.raises(RiskRejectedError) as exc_info:
            await engine.process_intent(
                _intent("after-drop"), now_utc=KRX_OPEN_UTC + timedelta(minutes=5)
            )
        joined = ";".join(exc_info.value.reasons)
        assert "daily_loss_limit_reached" in joined
        assert "max_drawdown_reached" in joined
    finally:
        await store.close()


@pytest.mark.asyncio
async def test_p0_open_order_exposure_blocks_cumulative_weight_bypass() -> None:
    """Repeated open BUY orders before fill MUST reserve notional and reject 3rd breach."""
    store = StateStore(Path(":memory:"))
    await store.open()
    try:
        broker = FakeBroker()
        engine = ExecutionEngine(broker, _risk_manager(), store)
        # 10M equity, 20% cap = 2M. Each 14-share order @ 70k = 980k.
        # 1st (980k) + 2nd (1.96M) pass; 3rd (2.94M > 2.0M) MUST be rejected!
        await engine.process_intent(
            _intent("t1").model_copy(update={"quantity": Decimal("14")}),
            now_utc=KRX_OPEN_UTC,
        )
        await engine.process_intent(
            _intent("t2").model_copy(update={"quantity": Decimal("14")}),
            now_utc=KRX_OPEN_UTC + timedelta(minutes=1),
        )
        with pytest.raises(RiskRejectedError) as exc_info:
            await engine.process_intent(
                _intent("t3").model_copy(update={"quantity": Decimal("14")}),
                now_utc=KRX_OPEN_UTC + timedelta(minutes=2),
            )
        assert any("symbol_weight_exceeds_limit" in r for r in exc_info.value.reasons)
        assert len(broker.submitted) == 2
    finally:
        await store.close()


@pytest.mark.asyncio
async def test_p0_market_order_lowball_reference_price_rejected_via_live_quote() -> None:
    """Market BUY with reference_price=1 on a 70,000 stock MUST be priced at 70,000 and rejected."""
    store = StateStore(Path(":memory:"))
    await store.open()
    try:
        broker = FakeBroker()
        engine = ExecutionEngine(broker, _risk_manager(), store)
        lowball = _intent("lowball").model_copy(
            update={
                "spec": MarketOrderSpec(),
                "reference_price": Decimal("1"),
                "quantity": Decimal("100"),
            }
        )
        with pytest.raises(RiskRejectedError) as exc_info:
            await engine.process_intent(lowball, now_utc=KRX_OPEN_UTC)
        assert any("order_notional_exceeds_limit" in r for r in exc_info.value.reasons)
        assert len(broker.submitted) == 0
    finally:
        await store.close()


def test_p0_fractional_order_quantity_rejected() -> None:
    """Fractional quantities like 1.9 MUST be rejected so audit qty and KIS wire ORD_QTY never diverge."""
    with pytest.raises(ValidationError):
        OrderIntent(
            strategy_id="s1",
            run_id="r1",
            symbol=Symbol(exchange=Exchange.KRX, ticker="005930"),
            side=OrderSide.BUY,
            quantity=Decimal("1.9"),
            spec=MarketOrderSpec(),
            reference_price=Decimal("70000"),
        )


@pytest.mark.asyncio
async def test_p0_kis_partial_fill_plus_cancel_classified_as_cancelled() -> None:
    """10 ordered, 3 filled, 7 cancelled MUST map to OrderStatus.CANCELLED (not FILLED)."""
    store = StateStore(Path(":memory:"))
    await store.open()
    try:
        adapter = KISAdapter(
            mode=TradingMode.PAPER,
            credentials=KISCredentials("k", "s", "12345678"),
            store=store,
            http_client=AsyncMock(),
        )
        adapter._request = AsyncMock(  # type: ignore[method-assign]
            return_value={
                "rt_cd": "0",
                "msg_cd": "0",
                "msg1": "OK",
                "output1": [
                    {
                        "odno": "1",
                        "pdno": "005930",
                        "ord_qty": "10",
                        "tot_ccld_qty": "3",
                        "rmn_qty": "0",
                        "cncl_yn": "Y",
                        "cncl_cfrm_qty": "7",
                        "avg_prvs": "70000",
                    }
                ],
            }
        )
        fills = await adapter.list_order_fills(
            start_date_utc=KRX_OPEN_UTC, end_date_utc=KRX_OPEN_UTC
        )
        assert len(fills) == 1
        assert fills[0].status == OrderStatus.CANCELLED
        assert fills[0].filled_qty == Decimal("3")
    finally:
        await store.close()


@pytest.mark.asyncio
async def test_p0_approval_retry_and_reconcile_overfill_guard() -> None:
    """Retrying a risk-rejected approval MUST stay rejected; over-fill reconciliation flags mismatch."""
    store = StateStore(Path(":memory:"))
    await store.open()
    try:
        broker = FakeBroker()
        engine = ExecutionEngine(broker, _risk_manager(), store)
        oversized = _intent("oversized").model_copy(update={"quantity": Decimal("50")})
        proposal = PendingApproval(
            approval_id="review-001",
            schedule_id="s1",
            schedule_name="audit",
            workflow_id="wf1",
            intent=oversized,
            status=ApprovalStatus.PENDING,
            created_at_utc=KRX_OPEN_UTC,
            expires_at_utc=KRX_OPEN_UTC + timedelta(minutes=30),
        )
        await store.insert_pending_approval(proposal)
        with pytest.raises(RiskRejectedError):
            await engine.approve_pending_order("review-001", now_utc=KRX_OPEN_UTC)
        # Second retry must STILL reject and never mark approval APPROVED
        with pytest.raises(RiskRejectedError):
            await engine.approve_pending_order("review-001", now_utc=KRX_OPEN_UTC)
        latest = await store.get_pending_approval("review-001")
        assert latest is not None and latest.status == ApprovalStatus.PENDING

        # Reconcile over-fill mismatch guard
        recon = _ReconcilingBroker()
        eng2 = ExecutionEngine(recon, _risk_manager(), store)
        ord_rec = await eng2.process_intent(_intent("qty-check"), now_utc=KRX_OPEN_UTC)
        recon.next_fills = [("13718", OrderStatus.FILLED, Decimal("10"), Decimal("0"), Decimal("70000"))]
        await eng2.reconcile_open_orders(now_utc=KRX_OPEN_UTC)
        updated = await store.get_order(ord_rec.idempotency_key)
        assert updated is not None
        assert updated.status == OrderStatus.UNKNOWN_SUBMIT
        assert updated.rejection_reason is not None and "reconcile_qty_mismatch" in updated.rejection_reason
    finally:
        await store.close()


@pytest.mark.asyncio
async def test_p0_schedule_cannot_bypass_graph_approval_required_policy() -> None:
    """An AUTO schedule MUST NOT bypass a WorkflowGraph marked APPROVAL_REQUIRED."""
    store = StateStore(Path(":memory:"))
    await store.open()
    try:
        sym = Symbol.parse("KRX:005930")
        graph = _buy_workflow(sym).model_copy(
            update={"execution_policy": ExecutionPolicy.APPROVAL_REQUIRED}
        )
        await store.save_workflow(
            workflow_id=graph.id,
            name=graph.name,
            schema_version=1,
            graph_json=graph.model_dump_json(),
        )
        await store.upsert_schedule(
            schedule_id="s-policy",
            workflow_id=graph.id,
            name="strict-policy-check",
            enabled=True,
            interval_seconds=300,
            market_hours_only=True,
            execution_policy="AUTO",
        )
        broker = _FakePaperBroker()
        engine = ExecutionEngine(broker, _risk_manager(), store)
        scheduler = StrategyScheduler(store=store, broker=broker, execution=engine)
        summaries = await scheduler.tick_due_schedules(now_utc=KRX_OPEN_UTC)
        assert len(summaries) == 1
        assert summaries[0].execution_policy == ExecutionPolicy.APPROVAL_REQUIRED
        assert summaries[0].orders_submitted == 0
        assert len(broker.submitted_orders) == 0
    finally:
        await store.close()


@pytest.mark.asyncio
async def test_p0_backtest_fixes_limit_cap_fee_loss_multisymbol_and_64char_run_id() -> None:
    """Proves all 4 backtest accuracy fixes: limit price cap, net-loss win count, multi-symbol dedup, 64-char run_id."""
    start = datetime(2026, 12, 14, 6, 30, tzinfo=UTC)
    sym = Symbol.parse("KRX:005930")
    bars = _ohlcv_series(
        sym,
        [
            ("110", "110", "110", "110"),
            ("110", "110", "90", "90"),
            ("110.15", "110.15", "110.15", "110.15"),
        ],
        start,
    )

    # 1. Limit BUY at 110 must never fill above 110 despite positive slippage
    lim_graph = _threshold_buy_sell_workflow(sym)
    lim_graph.nodes[-1].config["order_kind"] = "limit"
    lim_res = await BacktestEngine().run(lim_graph, {sym: bars})
    assert lim_res.fills[0].fill_price <= Decimal("110")

    # 2. Net-losing round-trip after buy+sell commission MUST count as losing trade, not win
    mkt_graph = _threshold_buy_sell_workflow(sym)
    fees = FeeModel(commission_rate=Decimal("0.001"), sell_tax_rate=Decimal("0"), slippage_rate=Decimal("0"))
    loss_res = await BacktestEngine().run(mkt_graph, {sym: bars}, BacktestConfig(kr_fees=fees))
    assert loss_res.metrics.final_equity_krw < loss_res.config.initial_cash_krw
    assert loss_res.fills[-1].realized_pnl is not None and loss_res.fills[-1].realized_pnl < Decimal("0")
    assert loss_res.metrics.winning_trades == 0
    assert loss_res.metrics.losing_trades == 1

    # 3. Extra unrelated US timestamp must NOT double-trigger KR workflow
    other = Symbol.parse("NASDAQ:AAPL")
    other_bars = _ohlcv_series(other, [("110", "110", "110", "110")], start + timedelta(hours=14))
    multi_res = await BacktestEngine().run(mkt_graph, {sym: bars[:2], other: other_bars})
    assert sum((f.quantity for f in multi_res.fills), Decimal("0")) == Decimal("10")

    # 4. 64-char run_id must still emit fills cleanly
    long_res = await BacktestEngine().run(mkt_graph, {sym: bars}, run_id="x" * 64)
    assert len(long_res.fills) == 2


@pytest.mark.asyncio
async def test_p0_ai_signal_non_inverting_and_position_guard_and_logic_gate() -> None:
    """Proves AI guard vetoes without liquidating, PositionGuard triggers SL/trailing/TP, LogicGate enforces AND/OR."""
    sym = Symbol.parse("KRX:005930")
    now = KRX_OPEN_UTC

    # 1. AI non-inverting guard: upstream BULLISH + AI BEARISH -> NEUTRAL (0 sells!)
    graph = _threshold_buy_sell_workflow(sym)
    graph.nodes[3].config["signal_node_id"] = "ai_guard"
    ai_node = WorkflowNodeSpec(
        id="ai_guard",
        type="ai_signal",
        config={
            "source_node_id": "cond",
            "require_upstream_bullish": True,
            "non_inverting": True,
            "min_confidence": "0.65",
        },
    )
    graph = WorkflowGraph(
        id=graph.id,
        name=graph.name,
        nodes=(*graph.nodes, ai_node),
        edges=(
            *[e for e in graph.edges if e.id != "e3"],
            WorkflowEdgeSpec(id="in", source="cond", target="ai_guard"),
            WorkflowEdgeSpec(id="out", source="ai_guard", target="sizer"),
        ),
    )
    bars = _ohlcv_series(sym, [("110", "110", "110", "110"), ("110", "110", "110", "110")], now)
    broker = FakeBroker()
    snap = await broker.get_account_snapshot()
    pos = Position(
        symbol=sym,
        quantity=Decimal("7"),
        avg_cost=Decimal("109"),
        last_price=Decimal("110"),
        currency=Currency.KRW,
        high_watermark=Decimal("130"),
    )
    broker.get_account_snapshot = AsyncMock(  # type: ignore[method-assign]
        return_value=snap.model_copy(update={"positions": (pos,)})
    )
    client = AsyncMock()
    client.evaluate_signal.return_value = LLMDecision(
        direction=SignalDirection.BEARISH, confidence=Decimal("0.9")
    )
    from app.backtest.engine import HistoricalMarketDataProvider

    res = await WorkflowRunner().run(
        graph,
        run_id="ai-guard-test",
        mode=TradingMode.PAPER,
        as_of_utc=now,
        market=HistoricalMarketDataProvider({sym: bars}),
        portfolio=broker,
        llm=client,
    )
    assert res.intents == ()

    # 2. PositionGuard trailing stop: high_watermark=130, latest_close=110 (-15.38% <= -10%) -> SELL 7
    pg_graph = WorkflowGraph(
        id="wf-pg",
        name="Position Guard Test",
        nodes=(
            WorkflowNodeSpec(id="data", type="ohlcv_data", config={"symbol": sym.model_dump(), "lookback": 2}),
            WorkflowNodeSpec(
                id="cond",
                type="condition_filter",
                config={
                    "left_node_id": "data",
                    "left_field": "latest_close",
                    "operator": "gt",
                    "threshold": "50",
                    "emit_direction": "bullish",
                    "else_direction": "neutral",
                },
            ),
            WorkflowNodeSpec(
                id="pg",
                type="position_guard",
                config={"source_node_id": "cond", "trailing_stop_pct": "0.10"},
            ),
            WorkflowNodeSpec(
                id="sizer",
                type="position_sizer",
                config={"signal_node_id": "pg", "sizing_mode": "fixed_qty", "fixed_quantity": "5"},
            ),
            WorkflowNodeSpec(id="intent", type="order_intent", config={"source_node_id": "sizer"}),
        ),
        edges=(
            WorkflowEdgeSpec(id="e1", source="data", target="cond"),
            WorkflowEdgeSpec(id="e2", source="cond", target="pg"),
            WorkflowEdgeSpec(id="e3", source="pg", target="sizer"),
            WorkflowEdgeSpec(id="e4", source="sizer", target="intent"),
        ),
    )
    pg_res = await WorkflowRunner().run(
        pg_graph,
        run_id="pg-test",
        mode=TradingMode.PAPER,
        as_of_utc=now,
        market=HistoricalMarketDataProvider({sym: bars}),
        portfolio=broker,
    )
    assert len(pg_res.intents) == 1
    assert pg_res.intents[0].side == OrderSide.SELL
    assert pg_res.intents[0].quantity == Decimal("7")

    # 3. LogicGate AND preserves primary symbol and blocks when regime is neutral
    spy = Symbol.parse("AMEX:SPY")
    spy_bars = _ohlcv_series(spy, [("400", "400", "400", "400"), ("400", "400", "400", "400")], now)
    lg_graph = WorkflowGraph(
        id="wf-lg",
        name="Logic Gate Test",
        nodes=(
            WorkflowNodeSpec(id="d1", type="ohlcv_data", config={"symbol": sym.model_dump(), "lookback": 2}),
            WorkflowNodeSpec(id="d2", type="ohlcv_data", config={"symbol": spy.model_dump(), "lookback": 2}),
            WorkflowNodeSpec(
                id="c1",
                type="condition_filter",
                config={"left_node_id": "d1", "left_field": "latest_close", "operator": "gt", "threshold": "100"},
            ),
            WorkflowNodeSpec(
                id="c2",
                type="condition_filter",
                config={
                    "left_node_id": "d2",
                    "left_field": "latest_close",
                    "operator": "gt",
                    "threshold": "500",
                    "else_direction": "neutral",
                },
            ),
            WorkflowNodeSpec(
                id="gate",
                type="logic_gate",
                config={"source_node_ids": ["c1", "c2"], "primary_node_id": "c1", "operator": "and"},
            ),
        ),
        edges=(
            WorkflowEdgeSpec(id="e1", source="d1", target="c1"),
            WorkflowEdgeSpec(id="e2", source="d2", target="c2"),
            WorkflowEdgeSpec(id="e3", source="c1", target="gate"),
            WorkflowEdgeSpec(id="e4", source="c2", target="gate"),
        ),
    )
    lg_res = await WorkflowRunner().run(
        lg_graph,
        run_id="lg-test",
        mode=TradingMode.BACKTEST,
        as_of_utc=now,
        market=HistoricalMarketDataProvider({sym: bars, spy: spy_bars}),
        portfolio=broker,
    )
    gate_rec = next(r for r in lg_res.node_records if r.node_id == "gate")
    assert gate_rec.signals[0].symbol == sym
    assert gate_rec.signals[0].direction == SignalDirection.NEUTRAL


def test_strategy_spec_and_catalog_meta_and_broker_hydration() -> None:
    """Validates StrategySpec bounds/rejections, cross-border theme metadata, and BacktestBroker hydration."""
    spec = StrategySpec(
        id="nvda-dip",
        name="NVDA Dip Buyer",
        symbol=Symbol.parse("NASDAQ:NVDA"),
        order_kind="limit",
        entry=EntryRuleSpec(
            conditions=(
                IndicatorConditionSpec(
                    kind="indicator_threshold",
                    indicator="drawdown_pct",
                    period=20,
                    operator="lte",
                    threshold=Decimal("-0.05"),
                ),
            )
        ),
        position_guard=PositionGuardSpec(
            stop_loss_pct=Decimal("0.07"), take_profit_pct=Decimal("0.15")
        ),
        sizing=SizingSpec(
            mode="tranche_of_equity",
            tranche_fraction=Decimal("0.10"),
            max_equity_fraction=Decimal("0.30"),
        ),
    )
    assert spec.symbol.canonical == "NASDAQ:NVDA"

    # Rejection: US market order forbidden
    with pytest.raises(ValidationError):
        StrategySpec(
            id="bad-us",
            name="Bad US Market",
            symbol=Symbol.parse("NASDAQ:NVDA"),
            order_kind="market",
            entry=spec.entry,
            sizing=spec.sizing,
        )

    # Rejection: RSI threshold out of bounds
    with pytest.raises(ValidationError):
        IndicatorConditionSpec(
            kind="indicator_threshold",
            indicator="rsi",
            period=14,
            operator="lte",
            threshold=Decimal("120"),
        )

    # Cross-border catalog risk metadata
    nvda_meta = lookup_catalog_meta(Symbol.parse("NASDAQ:NVDA"))
    sam_meta = lookup_catalog_meta(Symbol.parse("KRX:005930"))
    sp500_kr_meta = lookup_catalog_meta(Symbol.parse("KRX:360750"))
    assert nvda_meta.theme_id == "semiconductors_ai"
    assert sam_meta.theme_id == "semiconductors_ai"
    assert sp500_kr_meta.underlying_currency == Currency.USD

    # BacktestBroker hydration
    hydrated = BacktestBroker.from_persisted_state(
        cash_krw=Decimal("5000000"),
        cash_usd=Decimal("5000"),
        peak_equity_krw=Decimal("10000000"),
        peak_equity_usd=Decimal("10000"),
        daily_pnl_krw=Decimal("0"),
        daily_pnl_usd=Decimal("0"),
        positions=(
            Position(
                symbol=Symbol.parse("KRX:005930"),
                quantity=Decimal("10"),
                avg_cost=Decimal("70000"),
                last_price=Decimal("75000"),
                currency=Currency.KRW,
                high_watermark=Decimal("80000"),
            ),
        ),
        kr_fees=FeeModel.kr_default(),
        us_fees=FeeModel.us_default(),
        order_seq=4,
    )
    assert hydrated.order_seq == 4


@pytest.mark.asyncio
async def test_receipt_coalescing_and_pruning() -> None:
    """Identical consecutive HOLD ticks coalesce into repeat_count=2; RISK_REJECTED never coalesces."""
    store = StateStore(Path(":memory:"))
    await store.open()
    try:
        ev = EvidenceSnapshot(evidence_hash="a" * 64, symbol=Symbol.parse("KRX:005930"))
        r1 = DecisionReceipt(
            receipt_id="rec-0000000000000001",
            schedule_id="sched-1",
            workflow_id="wf-1",
            mode=TradingMode.PAPER,
            channel=ExecutionChannel.SCHEDULER,
            symbol=Symbol.parse("KRX:005930"),
            outcome=DecisionOutcome.HOLD_NO_SIGNAL,
            primary_reason_code=ReasonCode.CONDITION_NOT_MET,
            evidence_hash=ev.evidence_hash,
            decided_at_utc=KRX_OPEN_UTC,
            last_observed_at_utc=KRX_OPEN_UTC,
        )
        r2 = r1.model_copy(
            update={
                "receipt_id": "rec-0000000000000002",
                "decided_at_utc": KRX_OPEN_UTC + timedelta(minutes=5),
                "last_observed_at_utc": KRX_OPEN_UTC + timedelta(minutes=5),
            }
        )
        await store.save_receipt_with_coalescing(r1, evidence=ev)
        merged = await store.save_receipt_with_coalescing(r2, evidence=ev)
        assert merged.repeat_count == 2
        all_rows = await store.list_receipts(schedule_id="sched-1")
        assert len(all_rows) == 1

        # RISK_REJECTED must never coalesce
        rej1 = r1.model_copy(
            update={
                "receipt_id": "rec-0000000000000003",
                "outcome": DecisionOutcome.RISK_REJECTED,
                "primary_reason_code": ReasonCode.RISK_SYMBOL_WEIGHT,
            }
        )
        rej2 = rej1.model_copy(update={"receipt_id": "rec-0000000000000004"})
        await store.save_receipt_with_coalescing(rej1)
        await store.save_receipt_with_coalescing(rej2)
        assert len(await store.list_receipts(schedule_id="sched-1")) == 3

        # Prune older than 90 days
        deleted = await store.prune_receipts(
            now_utc=KRX_OPEN_UTC + timedelta(days=100), retention_days=90
        )
        assert deleted == 3
    finally:
        await store.close()
