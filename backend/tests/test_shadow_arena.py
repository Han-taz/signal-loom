"""Comprehensive deterministic verification suite for Shadow Arena (B.1, B.2, G.6, G.8)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI

from app.api.shadow_routes import router as shadow_router
from app.db.store import StateStore
from app.domain.errors import KillSwitchActiveError, OutsideTradingUnconfirmedError
from app.domain.models import (
    AccountSnapshot,
    ApprovedOrder,
    Balance,
    BrokerOrderAck,
    Currency,
    Exchange,
    Quote,
    Symbol,
    TradingMode,
)
from app.domain.receipts import ExecutionChannel
from app.notifications.base import AlertEvent
from app.scheduler.market_data import LiveBrokerMarketDataProvider
from app.shadow import (
    BENCHMARK_WORKFLOW_ID,
    CreateShadowArenaRequest,
    GraduationGatePolicy,
    PromoteShadowEntryRequest,
    ShadowArenaService,
    ShadowConflictError,
    ShadowValidationError,
    compute_workflow_version_hash,
    evaluate_graduation_gates,
)
from app.workflow.models import (
    ExecutionPolicy,
    OHLCVBar,
    UIPosition,
    WorkflowEdgeSpec,
    WorkflowGraph,
    WorkflowNodeSpec,
)

SAMSUNG = Symbol(exchange=Exchange.KRX, ticker="005930")


class RecordingNotifier:
    """In-memory notifier capturing every operational AlertEvent for assertions."""

    def __init__(self) -> None:
        self.events: list[AlertEvent] = []

    @property
    def name(self) -> str:
        return "recording"

    async def send(self, event: AlertEvent) -> None:
        self.events.append(event)

    async def close(self) -> None:
        return None


class SpyBroker:
    """Broker stub that serves quotes but FAILS HARD if any order method is ever called."""

    def __init__(self, quote_price: Decimal) -> None:
        self.quote_price = quote_price
        self.quote_calls = 0
        self.submit_calls = 0
        self.cancel_calls = 0

    @property
    def name(self) -> str:
        return "spy_kis"

    @property
    def mode(self) -> TradingMode:
        return TradingMode.PAPER

    async def get_quote(self, symbol: Symbol) -> Quote:
        self.quote_calls += 1
        return Quote(
            symbol=symbol,
            last_price=self.quote_price,
            currency=symbol.exchange.currency,
            volume=100_000,
            as_of_utc=datetime(2026, 12, 18, 2, 0, tzinfo=UTC),
        )

    async def get_account_snapshot(self) -> AccountSnapshot:
        now = datetime(2026, 12, 18, 2, 0, tzinfo=UTC)
        return AccountSnapshot(
            balances={
                Currency.KRW: Balance(
                    currency=Currency.KRW,
                    cash_available=Decimal("10000000"),
                    total_equity=Decimal("10000000"),
                    peak_equity=Decimal("10000000"),
                    as_of_utc=now,
                )
            }
        )

    async def submit_order(self, order: ApprovedOrder) -> BrokerOrderAck:
        self.submit_calls += 1
        raise AssertionError(f"Shadow Arena MUST NEVER submit to real broker! Got {order}")

    async def cancel_order(self, symbol: Symbol, broker_order_id: str) -> BrokerOrderAck:
        self.cancel_calls += 1
        raise AssertionError(
            f"Shadow Arena MUST NEVER cancel on real broker! Got {symbol} {broker_order_id}"
        )

    async def close(self) -> None:
        return None


class CountingMarketData:
    """Deterministic ReadOnlyMarketDataSource tracking per-symbol fetch counts."""

    def __init__(self, bars_by_symbol: dict[Symbol, list[OHLCVBar]]) -> None:
        self._bars = bars_by_symbol
        self.fetch_counts: dict[str, int] = {}

    def set_bars(self, symbol: Symbol, bars: list[OHLCVBar]) -> None:
        self._bars[symbol] = bars

    async def get_bars(
        self,
        symbol: Symbol,
        *,
        as_of_utc: datetime,
        limit: int,
    ) -> tuple[OHLCVBar, ...]:
        self.fetch_counts[symbol.canonical] = self.fetch_counts.get(symbol.canonical, 0) + 1
        cutoff = as_of_utc.astimezone(UTC)
        visible = [b for b in self._bars.get(symbol, []) if b.timestamp_utc <= cutoff]
        return tuple(visible[-limit:])


def _make_bars(
    symbol: Symbol,
    closes: list[Decimal],
    *,
    start_utc: datetime,
    step: timedelta = timedelta(days=1),
) -> list[OHLCVBar]:
    bars: list[OHLCVBar] = []
    for idx, close in enumerate(closes):
        ts = start_utc + step * idx
        bars.append(
            OHLCVBar(
                symbol=symbol,
                timestamp_utc=ts,
                open=close,
                high=close + Decimal("500"),
                low=max(Decimal("1"), close - Decimal("500")),
                close=close,
                volume=10_000,
            )
        )
    return bars


def _make_threshold_workflow(
    workflow_id: str,
    *,
    name: str = "Threshold Strategy",
    threshold: str = "60000",
    operator: str = "gte",
    equity_fraction: str = "0.50",
    symbol: Symbol = SAMSUNG,
    x_offset: int = 0,
    edge_prefix: str = "e",
) -> WorkflowGraph:
    """Simple deterministic strategy: BUY when SMA(2) >= threshold, SELL when below."""
    return WorkflowGraph(
        id=workflow_id,
        name=name,
        description="Deterministic shadow test workflow",
        execution_policy=ExecutionPolicy.APPROVAL_REQUIRED,
        nodes=(
            WorkflowNodeSpec(
                id="data",
                type="ohlcv_data",
                config={"symbol": symbol.model_dump(mode="json"), "lookback": 30},
                ui_position=UIPosition(x=10 + x_offset, y=10),
            ),
            WorkflowNodeSpec(
                id="sma",
                type="indicator",
                config={"source_node_id": "data", "indicator": "sma", "period": 2},
                ui_position=UIPosition(x=200 + x_offset, y=10),
            ),
            WorkflowNodeSpec(
                id="cond",
                type="condition_filter",
                config={
                    "left_node_id": "sma",
                    "operator": operator,
                    "threshold": threshold,
                    "emit_direction": "bullish",
                    "else_direction": "bearish",
                    "rationale": f"SMA(2) {operator} {threshold}",
                },
                ui_position=UIPosition(x=400 + x_offset, y=10),
            ),
            WorkflowNodeSpec(
                id="sizer",
                type="position_sizer",
                config={
                    "signal_node_id": "cond",
                    "sizing_mode": "percent_of_equity",
                    "equity_fraction": equity_fraction,
                    "exit_on_bearish": True,
                },
                ui_position=UIPosition(x=600 + x_offset, y=10),
            ),
            WorkflowNodeSpec(
                id="order",
                type="order_intent",
                config={"source_node_id": "sizer", "order_kind": "market"},
                ui_position=UIPosition(x=800 + x_offset, y=10),
            ),
        ),
        edges=(
            WorkflowEdgeSpec(id=f"{edge_prefix}1", source="data", target="sma"),
            WorkflowEdgeSpec(id=f"{edge_prefix}2", source="sma", target="cond"),
            WorkflowEdgeSpec(id=f"{edge_prefix}3", source="cond", target="sizer"),
            WorkflowEdgeSpec(id=f"{edge_prefix}4", source="sizer", target="order"),
        ),
    )


async def _save_graph(store: StateStore, graph: WorkflowGraph) -> None:
    await store.save_workflow(
        workflow_id=graph.id,
        name=graph.name,
        schema_version=graph.schema_version,
        graph_json=graph.model_dump_json(),
    )


@pytest.mark.asyncio
async def test_structural_isolation_zero_real_broker_calls_and_empty_orders_table() -> None:
    """Shadow Arena must NEVER import KIS or submit/cancel on real broker or touch orders table."""
    shadow_dir = Path(__file__).resolve().parent.parent / "app" / "shadow"
    for py_file in shadow_dir.glob("*.py"):
        src = py_file.read_text(encoding="utf-8")
        assert "app.brokers.kis" not in src
        assert "KISAdapter" not in src

    store = StateStore(Path(":memory:"))
    await store.open()
    try:
        spy_broker = SpyBroker(quote_price=Decimal("70000"))
        # Seed prior bar so SMA(2) is ready on first tick
        t0 = datetime(2026, 12, 17, 2, 0, tzinfo=UTC)
        await store.upsert_market_bar(
            symbol=SAMSUNG,
            timestamp_utc=t0,
            open_price=Decimal("68000"),
            high_price=Decimal("69000"),
            low_price=Decimal("67000"),
            close_price=Decimal("68000"),
            volume=50_000,
        )
        market_data = LiveBrokerMarketDataProvider(spy_broker, store)
        wf = _make_threshold_workflow("wf-isolated", threshold="65000")
        await _save_graph(store, wf)

        service = ShadowArenaService(store=store, market_data=market_data)
        board = await service.create_arena(
            CreateShadowArenaRequest(
                arena_id="arena-iso",
                name="Isolation Proof",
                benchmark_symbol=SAMSUNG,
                workflow_ids=("wf-isolated",),
            ),
            now_utc=datetime(2026, 12, 18, 1, 0, tzinfo=UTC),
        )
        assert board.benchmark is not None
        assert board.benchmark.workflow_id == BENCHMARK_WORKFLOW_ID

        # Tick 1 (BUY): price 70000 -> SMA(2) = 69000 >= 65000 -> BUY filled in virtual ledger
        tick_buy = await service.tick_arena(
            "arena-iso",
            now_utc=datetime(2026, 12, 18, 2, 0, tzinfo=UTC),
            force_market_hours=True,
        )
        assert tick_buy.fills_recorded >= 2  # benchmark + strategy both bought virtually

        # Tick 2 (SELL): price drops to 50000 -> SMA(2) = 60000 < 65000 -> SELL filled in virtual ledger
        spy_broker.quote_price = Decimal("50000")
        tick_sell = await service.tick_arena(
            "arena-iso",
            now_utc=datetime(2026, 12, 18, 2, 10, tzinfo=UTC),
            force_market_hours=True,
        )
        assert tick_sell.fills_recorded >= 1

        # Proof: ZERO real broker order submissions/cancellations & real orders table untouched
        assert spy_broker.submit_calls == 0
        assert spy_broker.cancel_calls == 0
        assert await store.list_orders(limit=100) == []
    finally:
        await store.close()


@pytest.mark.asyncio
async def test_frozen_evidence_fairness_and_tick_idempotency() -> None:
    """1 quote fetch per symbol per tick, identical evidence_hash across 3 strategies, idempotent retry."""
    store = StateStore(Path(":memory:"))
    await store.open()
    try:
        start = datetime(2026, 11, 1, 2, 0, tzinfo=UTC)
        closes = [Decimal("65000") + Decimal(i * 200) for i in range(40)]
        bars = _make_bars(SAMSUNG, closes, start_utc=start)
        market = CountingMarketData({SAMSUNG: bars})

        service = ShadowArenaService(store=store, market_data=market)
        board = await service.create_starter_kr_arena(
            arena_id="arena-fair",
            now_utc=start + timedelta(days=39),
        )
        assert len(board.entries) == 3
        assert board.benchmark is not None

        tick_ts = start + timedelta(days=39, minutes=5)
        res1 = await service.tick_arena("arena-fair", now_utc=tick_ts, force_market_hours=True)
        assert not res1.skipped_idempotent
        assert res1.entries_processed == 4  # benchmark + 3 strategies
        assert res1.evidence_hash is not None
        # Strictly ONE fetch for SAMSUNG across all 4 contestants!
        assert market.fetch_counts[SAMSUNG.canonical] == 1

        # All 3 strategies must share the exact same evidence_hash in DecisionReceipts
        hashes: set[str | None] = set()
        for entry in board.entries:
            receipts = await service.list_entry_receipts(entry.entry_id)
            assert len(receipts) >= 1
            assert receipts[0].channel == ExecutionChannel.SHADOW_ARENA
            hashes.add(receipts[0].evidence_hash)
        assert hashes == {res1.evidence_hash}

        # Duplicate tick inside the same 300s bucket must be an idempotent no-op
        res2 = await service.tick_arena(
            "arena-fair",
            now_utc=tick_ts + timedelta(seconds=120),
            force_market_hours=True,
        )
        assert res2.skipped_idempotent is True
        assert res2.tick_id == res1.tick_id
        assert res2.entries_processed == 0
        assert res2.fills_recorded == 0
        assert market.fetch_counts[SAMSUNG.canonical] == 1
    finally:
        await store.close()


@pytest.mark.asyncio
async def test_version_hash_cosmetic_invariance_tamper_lock_and_fork() -> None:
    """ui_position/name/description/edge-id changes keep hash; logic edit locks promotion until fork."""
    base = _make_threshold_workflow("wf-hash", name="Original", threshold="60000", x_offset=0, edge_prefix="e")
    moved = _make_threshold_workflow("wf-hash", name="Renamed", threshold="60000", x_offset=350, edge_prefix="edge")
    moved = moved.model_copy(update={"description": "Changed cosmetic description"})
    tampered = _make_threshold_workflow("wf-hash", name="Original", threshold="62000")

    assert compute_workflow_version_hash(base) == compute_workflow_version_hash(moved)
    assert compute_workflow_version_hash(base) != compute_workflow_version_hash(tampered)

    store = StateStore(Path(":memory:"))
    await store.open()
    try:
        notifier = RecordingNotifier()
        start = datetime(2026, 10, 1, 2, 0, tzinfo=UTC)
        bars = _make_bars(SAMSUNG, [Decimal("65000"), Decimal("66000"), Decimal("67000")], start_utc=start)
        market = CountingMarketData({SAMSUNG: bars})
        await _save_graph(store, base)

        service = ShadowArenaService(store=store, market_data=market, notifier=notifier)
        board = await service.create_arena(
            CreateShadowArenaRequest(
                arena_id="arena-hash",
                name="Hash Test",
                benchmark_symbol=SAMSUNG,
                policy=GraduationGatePolicy(min_trading_days=1, min_closed_trades=0),
                workflow_ids=("wf-hash",),
            ),
            now_utc=start,
        )
        entry_id = board.entries[0].entry_id

        # Cosmetic studio drag + rename stays valid on tick
        await _save_graph(store, moved)
        t1 = await service.tick_arena(
            "arena-hash",
            now_utc=start + timedelta(days=1),
            force_market_hours=True,
        )
        assert entry_id not in t1.invalidated_entry_ids

        # Tampering logic invalidates entry on next tick & emits 1-time drift alert
        await _save_graph(store, tampered)
        t2 = await service.tick_arena(
            "arena-hash",
            now_utc=start + timedelta(days=2),
            force_market_hours=True,
        )
        assert entry_id in t2.invalidated_entry_ids
        drift_alerts = [e for e in notifier.events if e.kind == "shadow_version_drift"]
        assert len(drift_alerts) == 1

        # Promotion is blocked with ShadowConflictError (HTTP 409)
        with pytest.raises(ShadowConflictError, match="version hash mismatch"):
            await service.promote_entry(entry_id, PromoteShadowEntryRequest(confirm=True))

        # Fork resets graduation clock to day 0 on updated hash
        forked = await service.fork_entry(entry_id, now_utc=start + timedelta(days=3))
        assert forked.entry_id != entry_id
        assert forked.trading_days_observed == 0
        assert forked.version_intact is True
        assert forked.enrolled_graph_hash == compute_workflow_version_hash(tampered)
    finally:
        await store.close()


def test_graduation_gate_individual_rejection_proofs() -> None:
    """Every single one of the 5 required graduation gates must reject independently."""
    policy = GraduationGatePolicy()  # 45 days, <=10% MDD, >=5 closed, >0% return, intact & 0 halts

    # Baseline passing case
    passing = evaluate_graduation_gates(
        policy=policy,
        trading_days_observed=45,
        max_drawdown_pct=Decimal("0.08"),
        closed_trades=5,
        net_return_pct=Decimal("0.05"),
        version_intact=True,
        halt_count=0,
        benchmark_return_pct=Decimal("0.03"),
    )
    assert passing.eligible is True
    assert passing.required_passed_count == 5
    assert passing.required_total_count == 5
    assert passing.benchmark_alpha_pct == Decimal("0.0200")

    # 1. Insufficient trading days (< 45)
    fail_days = evaluate_graduation_gates(
        policy=policy,
        trading_days_observed=44,
        max_drawdown_pct=Decimal("0.08"),
        closed_trades=5,
        net_return_pct=Decimal("0.05"),
        version_intact=True,
        halt_count=0,
    )
    assert not fail_days.eligible
    assert fail_days.blocking_reasons == ("min_trading_days",)

    # 2. MDD exceeds 10% cap
    fail_mdd = evaluate_graduation_gates(
        policy=policy,
        trading_days_observed=45,
        max_drawdown_pct=Decimal("0.1001"),
        closed_trades=5,
        net_return_pct=Decimal("0.05"),
        version_intact=True,
        halt_count=0,
    )
    assert not fail_mdd.eligible
    assert fail_mdd.blocking_reasons == ("max_drawdown",)

    # 3. Fewer than 5 closed trades
    fail_trades = evaluate_graduation_gates(
        policy=policy,
        trading_days_observed=45,
        max_drawdown_pct=Decimal("0.08"),
        closed_trades=4,
        net_return_pct=Decimal("0.05"),
        version_intact=True,
        halt_count=0,
    )
    assert not fail_trades.eligible
    assert fail_trades.blocking_reasons == ("min_closed_trades",)

    # 4. Non-positive net return (0% or negative)
    for bad_ret in (Decimal("0"), Decimal("-0.02")):
        fail_ret = evaluate_graduation_gates(
            policy=policy,
            trading_days_observed=45,
            max_drawdown_pct=Decimal("0.08"),
            closed_trades=5,
            net_return_pct=bad_ret,
            version_intact=True,
            halt_count=0,
        )
        assert not fail_ret.eligible
        assert fail_ret.blocking_reasons == ("positive_net_return",)

    # 5a. Halt count > 0
    fail_halt = evaluate_graduation_gates(
        policy=policy,
        trading_days_observed=45,
        max_drawdown_pct=Decimal("0.08"),
        closed_trades=5,
        net_return_pct=Decimal("0.05"),
        version_intact=True,
        halt_count=1,
    )
    assert not fail_halt.eligible
    assert fail_halt.blocking_reasons == ("version_integrity",)

    # 5b. Version edited (tampered)
    fail_tamper = evaluate_graduation_gates(
        policy=policy,
        trading_days_observed=45,
        max_drawdown_pct=Decimal("0.08"),
        closed_trades=5,
        net_return_pct=Decimal("0.05"),
        version_intact=False,
        halt_count=0,
    )
    assert not fail_tamper.eligible
    assert fail_tamper.blocking_reasons == ("version_integrity",)


@pytest.mark.asyncio
async def test_intraday_100_ticks_same_day_counts_as_one_trading_day() -> None:
    """100 intraday ticks on the same KRX trading date MUST only count as 1 trading day."""
    store = StateStore(Path(":memory:"))
    await store.open()
    try:
        # 2026-12-18 00:05 UTC = 09:05 KST; 100 ticks x 60s = 100 minutes, all same KST date
        base_ts = datetime(2026, 12, 18, 0, 5, tzinfo=UTC)
        bars = _make_bars(
            SAMSUNG,
            [Decimal("70000"), Decimal("71000")],
            start_utc=base_ts - timedelta(days=1),
        )
        market = CountingMarketData({SAMSUNG: bars})
        wf = _make_threshold_workflow("wf-intraday", threshold="60000")
        await _save_graph(store, wf)

        service = ShadowArenaService(store=store, market_data=market)
        board = await service.create_arena(
            CreateShadowArenaRequest(
                arena_id="arena-intraday",
                name="Intraday Clock Proof",
                benchmark_symbol=SAMSUNG,
                tick_interval_seconds=60,
                policy=GraduationGatePolicy(min_trading_days=45, min_closed_trades=0),
                workflow_ids=("wf-intraday",),
            ),
            now_utc=base_ts,
        )
        entry_id = board.entries[0].entry_id

        for idx in range(100):
            await service.tick_arena(
                "arena-intraday",
                now_utc=base_ts + timedelta(seconds=60 * idx),
                force_market_hours=True,
            )

        view = await service.get_entry_view(entry_id)
        assert len(view.equity_curve) == 100
        assert view.trading_days_observed == 1
        assert view.graduation.eligible is False
        assert "min_trading_days" in view.graduation.blocking_reasons
    finally:
        await store.close()


@pytest.mark.asyncio
async def test_graduation_and_promotion_safety_kill_switch_and_paper_mode() -> None:
    """Promotion requires confirm=True, defaults to APPROVAL_REQUIRED, blocks AUTO on Kill Switch, never flips trading_mode."""
    store = StateStore(Path(":memory:"))
    await store.open()
    try:
        notifier = RecordingNotifier()
        # Craft 6-day profitable price sequence with 2 clean round-trip trades
        # Threshold = 65000:
        # Day 0: 60000 (hold)
        # Day 1: 72000 -> SMA(2)=66000 >= 65000 -> BUY @ 72000
        # Day 2: 75000 -> SMA(2)=73500 (hold)
        # Day 3: 76000 -> keep holding
        # Wait: to close a profitable round-trip with SMA(2) threshold, buy low and sell higher!
        # Use operator="lt" threshold="65000" (mean-reversion dip buy, rally sell):
        # Day 0: 60000
        # Day 1: 60000 -> SMA=60000 < 65000 -> BUY @ 60000
        # Day 2: 72000 -> SMA=66000 >= 65000 -> SELL @ 72000 (PROFITABLE closed trade #1!)
        # Day 3: 60000 -> SMA=66000 (hold)
        # Day 4: 60000 -> SMA=60000 < 65000 -> BUY @ 60000
        # Day 5: 74000 -> SMA=67000 >= 65000 -> SELL @ 74000 (PROFITABLE closed trade #2!)
        start = datetime(2026, 11, 2, 2, 0, tzinfo=UTC)
        prices = [
            Decimal("60000"),
            Decimal("60000"),
            Decimal("72000"),
            Decimal("60000"),
            Decimal("60000"),
            Decimal("74000"),
        ]
        all_bars = _make_bars(SAMSUNG, prices, start_utc=start)
        market = CountingMarketData({SAMSUNG: all_bars})

        wf = _make_threshold_workflow(
            "wf-mean-rev",
            name="삼성전자 저점매수 반등",
            threshold="65000",
            operator="lt",
            equity_fraction="0.80",
        )
        await _save_graph(store, wf)

        service = ShadowArenaService(
            store=store,
            market_data=market,
            notifier=notifier,
            trading_mode=TradingMode.PAPER,
        )
        board = await service.create_arena(
            CreateShadowArenaRequest(
                arena_id="arena-grad",
                name="Graduation Test",
                benchmark_symbol=SAMSUNG,
                policy=GraduationGatePolicy(
                    min_trading_days=5,
                    max_drawdown_pct=Decimal("0.10"),
                    min_closed_trades=2,
                    min_net_return_pct=Decimal("0"),
                ),
                workflow_ids=("wf-mean-rev",),
            ),
            now_utc=start,
        )
        entry_id = board.entries[0].entry_id

        # Step through days 1..5
        graduated_hits: list[str] = []
        for day_idx in range(1, 6):
            res = await service.tick_arena(
                "arena-grad",
                now_utc=start + timedelta(days=day_idx),
                force_market_hours=True,
            )
            graduated_hits.extend(res.newly_graduated_entry_ids)

        view = await service.get_entry_view(entry_id)
        assert view.trading_days_observed == 5
        assert view.closed_trades == 2
        assert view.net_return_pct > Decimal("0")
        assert view.max_drawdown_pct <= Decimal("0.10")
        assert view.graduation.eligible is True
        assert view.status == "graduated"
        assert graduated_hits == [entry_id]

        # 1-time graduation alert fired (not duplicated on another tick)
        assert sum(1 for e in notifier.events if e.kind == "shadow_graduation_ready") == 1
        await service.tick_arena(
            "arena-grad",
            now_utc=start + timedelta(days=6),
            force_market_hours=True,
        )
        assert sum(1 for e in notifier.events if e.kind == "shadow_graduation_ready") == 1

        # Promotion requires explicit confirm=True
        with pytest.raises(ShadowValidationError, match="confirm=True"):
            await service.promote_entry(entry_id, PromoteShadowEntryRequest(confirm=False))

        # Kill Switch blocks promotion to AUTO (423)
        await store.set_kill_switch(active=True, reason="risk drill")
        with pytest.raises(KillSwitchActiveError):
            await service.promote_entry(
                entry_id,
                PromoteShadowEntryRequest(confirm=True, target_policy=ExecutionPolicy.AUTO),
            )

        # Default promotion uses APPROVAL_REQUIRED, succeeds even during Kill Switch, never flips trading_mode
        promoted = await service.promote_entry(
            entry_id,
            PromoteShadowEntryRequest(confirm=True),
        )
        assert promoted.schedule.execution_policy == ExecutionPolicy.APPROVAL_REQUIRED
        assert promoted.schedule.workflow_id == "wf-mean-rev"
        assert promoted.trading_mode == TradingMode.PAPER
        assert promoted.entry.status == "promoted"
        assert promoted.entry.promoted_schedule_id == promoted.schedule.schedule_id
        assert any(e.kind == "shadow_promoted" for e in notifier.events)

        # Verify persisted schedule in StateStore
        persisted_sched = await store.get_schedule(promoted.schedule.schedule_id)
        assert persisted_sched is not None
        assert persisted_sched["execution_policy"] == "APPROVAL_REQUIRED"
    finally:
        await store.close()


@pytest.mark.asyncio
async def test_max_five_strategies_limit_and_locked_benchmark() -> None:
    """Enforces max 5 active strategies per arena and protects Buy & Hold benchmark."""
    store = StateStore(Path(":memory:"))
    await store.open()
    try:
        market = CountingMarketData({})
        service = ShadowArenaService(store=store, market_data=market)
        board = await service.create_arena(
            CreateShadowArenaRequest(arena_id="arena-cap", name="Cap Test", benchmark_symbol=SAMSUNG),
        )
        assert board.benchmark is not None

        # Benchmark cannot be withdrawn or promoted
        with pytest.raises(ShadowConflictError):
            await service.withdraw_entry(board.benchmark.entry_id)
        with pytest.raises(ShadowConflictError):
            await service.promote_entry(
                board.benchmark.entry_id, PromoteShadowEntryRequest(confirm=True)
            )

        for idx in range(5):
            wf = _make_threshold_workflow(f"wf-cap-{idx}", name=f"Strat {idx}")
            await _save_graph(store, wf)
            await service.enroll_workflow("arena-cap", wf.id)

        wf6 = _make_threshold_workflow("wf-cap-6", name="Strat 6")
        await _save_graph(store, wf6)
        with pytest.raises(ShadowConflictError, match="already has 5"):
            await service.enroll_workflow("arena-cap", wf6.id)
    finally:
        await store.close()


@pytest.mark.asyncio
async def test_fastapi_shadow_router_contract() -> None:
    """End-to-end HTTP contract verification for all /api/v1/shadow/* endpoints."""
    store = StateStore(Path(":memory:"))
    await store.open()
    try:
        start = datetime(2026, 11, 2, 2, 0, tzinfo=UTC)
        prices = [
            Decimal("60000"),
            Decimal("60000"),
            Decimal("72000"),
            Decimal("60000"),
            Decimal("60000"),
            Decimal("74000"),
        ]
        market = CountingMarketData({SAMSUNG: _make_bars(SAMSUNG, prices, start_utc=start)})
        service = ShadowArenaService(store=store, market_data=market, trading_mode=TradingMode.PAPER)

        app = FastAPI()
        app.state.shadow_service = service
        app.include_router(shadow_router)

        async def confirm_start(workflow_id: str, _policy: ExecutionPolicy, *, confirmed: bool) -> None:
            """The scheduler's question, for a stock that somebody else trades too."""
            assert workflow_id == "wf-http-extra"
            if not confirmed:
                raise OutsideTradingUnconfirmedError("앱 밖에서도 거래됩니다", [])

        app.state.container = SimpleNamespace(scheduler=SimpleNamespace(confirm_start=confirm_start))

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            # 1. Create starter KR arena
            r_create = await client.post(
                "/api/v1/shadow/arenas",
                json={
                    "arena_id": "arena-http",
                    "starter_preset": "kr_samsung_race",
                    "policy": {
                        "min_trading_days": 2,
                        "max_drawdown_pct": "0.10",
                        "min_closed_trades": 0,
                        "min_net_return_pct": "-0.50",
                    },
                },
            )
            assert r_create.status_code == 201
            created = r_create.json()
            assert created["arena"]["arena_id"] == "arena-http"
            assert len(created["entries"]) == 3
            assert created["benchmark"]["is_benchmark"] is True

            # 2. List arenas
            r_list = await client.get("/api/v1/shadow/arenas")
            assert r_list.status_code == 200
            assert len(r_list.json()) == 1

            # 3. Enroll extra custom workflow
            extra_wf = _make_threshold_workflow(
                "wf-http-extra",
                name="HTTP Extra",
                threshold="65000",
                operator="lt",
            )
            await _save_graph(store, extra_wf)
            r_enroll = await client.post(
                "/api/v1/shadow/arenas/arena-http/entries",
                json={"workflow_id": "wf-http-extra"},
            )
            assert r_enroll.status_code == 201
            extra_entry_id = r_enroll.json()["entry_id"]

            # 4. Tick 1 & 2 across distinct dates
            r_t1 = await client.post(
                "/api/v1/shadow/arenas/arena-http/tick",
                json={
                    "force_market_hours": True,
                    "as_of_utc": (start + timedelta(days=1)).isoformat(),
                },
            )
            assert r_t1.status_code == 200
            assert r_t1.json()["entries_processed"] == 5

            # Promote before day 2 -> 409 Conflict (graduation_gates_failed)
            r_early = await client.post(
                f"/api/v1/shadow/entries/{extra_entry_id}/promote",
                json={"confirm": True},
            )
            assert r_early.status_code == 409
            assert r_early.json()["code"] == "graduation_gates_failed"

            # Promote without confirm -> 422
            r_noconfirm = await client.post(
                f"/api/v1/shadow/entries/{extra_entry_id}/promote",
                json={"confirm": False},
            )
            assert r_noconfirm.status_code == 422

            # Tick 2 completes day 2
            r_t2 = await client.post(
                "/api/v1/shadow/arenas/arena-http/tick",
                json={
                    "force_market_hours": True,
                    "as_of_utc": (start + timedelta(days=2)).isoformat(),
                },
            )
            assert r_t2.status_code == 200

            # Receipts endpoint
            r_rcpt = await client.get(f"/api/v1/shadow/entries/{extra_entry_id}/receipts")
            assert r_rcpt.status_code == 200
            assert len(r_rcpt.json()) >= 2

            # Kill Switch active blocks AUTO promotion with 423
            await store.set_kill_switch(active=True, reason="http-drill")
            r_ks = await client.post(
                f"/api/v1/shadow/entries/{extra_entry_id}/promote",
                json={"confirm": True, "confirm_outside_trading": True, "target_policy": "AUTO"},
            )
            assert r_ks.status_code == 423

            # A stock that is traded outside the app needs the same confirmation as any other start.
            with pytest.raises(OutsideTradingUnconfirmedError):
                await client.post(f"/api/v1/shadow/entries/{extra_entry_id}/promote", json={"confirm": True})
            assert await store.list_schedules() == []

            # Default promotion succeeds with APPROVAL_REQUIRED
            r_ok = await client.post(
                f"/api/v1/shadow/entries/{extra_entry_id}/promote",
                json={"confirm": True, "confirm_outside_trading": True},
            )
            assert r_ok.status_code == 200
            body = r_ok.json()
            assert body["schedule"]["execution_policy"] == "APPROVAL_REQUIRED"
            assert body["trading_mode"] == "paper"

            # Fork & withdraw endpoints
            first_starter_id = created["entries"][0]["entry_id"]
            r_fork = await client.post(f"/api/v1/shadow/entries/{first_starter_id}/fork")
            assert r_fork.status_code == 201
            forked_id = r_fork.json()["entry_id"]
            assert r_fork.json()["trading_days_observed"] == 0

            r_del = await client.delete(f"/api/v1/shadow/entries/{forked_id}")
            assert r_del.status_code == 200
            assert r_del.json()["status"] == "withdrawn"

            # GET leaderboard
            r_board = await client.get("/api/v1/shadow/arenas/arena-http")
            assert r_board.status_code == 200
            assert r_board.json()["latest_evidence"] is not None
    finally:
        await store.close()
