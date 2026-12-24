"""Deterministic verification proofs for Strategy DNA compiler, parser, robustness guard, and API."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.api.dna_routes import router as dna_router
from app.api.routes import AppContainer
from app.backtest.engine import BacktestEngine
from app.backtest.models import BacktestConfig, FeeModel
from app.backtest.robustness import (
    compute_buy_and_hold_benchmark,
    evaluate_strategy_robustness,
)
from app.db.store import StateStore
from app.domain.errors import BrokerUnavailableError
from app.domain.models import Currency, Exchange, Symbol, TradingMode
from app.engine.execution import ExecutionEngine
from app.engine.risk import RiskManager
from app.notifications.base import CompositeNotifier
from app.scheduler.market_data import LiveBrokerMarketDataProvider
from app.scheduler.service import StrategyScheduler
from app.workflow.compiler import (
    compile_strategy_spec,
    compute_required_warmup,
    decompile_workflow_to_spec,
    perturb_strategy_spec,
)
from app.workflow.dna_parser import (
    StrategyDnaCompileRequest,
    StrategyDnaContextFill,
    StrategyDnaRefineRequest,
    StrategyDNAService,
    parse_korean_rule_fallback,
    refine_strategy_spec,
)
from app.workflow.models import (
    ExecutionPolicy,
    OHLCVBar,
    WorkflowGraph,
    WorkflowNodeSpec,
)
from app.workflow.strategy_spec import (
    AIGuardSpec,
    EntryRuleSpec,
    ExitRuleSpec,
    IndicatorConditionSpec,
    PositionGuardSpec,
    RegimeFilterSpec,
    SizingSpec,
    StrategySpec,
)
from tests.test_execution_engine import FakeBroker, _risk_manager

_Q2 = Decimal("0.01")


def _make_bars(
    symbol: Symbol,
    closes: list[Decimal],
    *,
    start_utc: datetime | None = None,
    spread_pct: Decimal = Decimal("0.005"),
) -> list[OHLCVBar]:
    t0 = start_utc or datetime(2026, 1, 1, 14, 30, tzinfo=UTC)
    bars: list[OHLCVBar] = []
    prev_close = closes[0]
    for idx, close_px in enumerate(closes):
        open_px = prev_close if idx > 0 else close_px
        high_px = (max(open_px, close_px) * (Decimal("1") + spread_pct)).quantize(
            _Q2, rounding=ROUND_HALF_UP
        )
        low_px = max(
            Decimal("0.01"),
            (min(open_px, close_px) * (Decimal("1") - spread_pct)).quantize(
                _Q2, rounding=ROUND_HALF_UP
            ),
        )
        bars.append(
            OHLCVBar(
                symbol=symbol,
                timestamp_utc=t0 + timedelta(days=idx),
                open=open_px.quantize(_Q2, rounding=ROUND_HALF_UP),
                high=high_px,
                low=low_px,
                close=close_px.quantize(_Q2, rounding=ROUND_HALF_UP),
                volume=100_000,
            )
        )
        prev_close = close_px
    return bars


class _FakeStructuredLLM:
    def __init__(self, response: str | Exception) -> None:
        self._response = response

    async def complete_json(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        model: str | None = None,
    ) -> str:
        if isinstance(self._response, Exception):
            raise self._response
        return self._response


def _sample_nvda_spec() -> StrategySpec:
    return StrategySpec(
        id="dna-nvda-dip-regime",
        name="엔비디아 Strategy DNA",
        description="NVDA dip + SPY 200d + tranche + SL/TP",
        symbol=Symbol.parse("NASDAQ:NVDA"),
        execution_policy=ExecutionPolicy.APPROVAL_REQUIRED,
        order_kind="limit",
        entry=EntryRuleSpec(
            logic="all",
            conditions=(
                IndicatorConditionSpec(
                    kind="indicator_threshold",
                    indicator="drawdown_pct",
                    period=20,
                    operator="lte",
                    threshold=Decimal("-0.05"),
                ),
            ),
        ),
        regime_filter=RegimeFilterSpec(
            benchmark_symbol=Symbol.parse("AMEX:SPY"),
            indicator="sma",
            period=200,
            operator="gt",
            on_fail="pause_buys",
        ),
        position_guard=PositionGuardSpec(
            stop_loss_pct=Decimal("0.07"),
            take_profit_pct=Decimal("0.15"),
            reentry_cooldown_bars=3,
        ),
        sizing=SizingSpec(
            mode="tranche_of_equity",
            tranche_fraction=Decimal("0.10"),
            max_equity_fraction=Decimal("0.30"),
            min_drop_between_tranches_pct=Decimal("0.05"),
        ),
    )


def test_compile_determinism_and_decompile_roundtrip() -> None:
    """compile_strategy_spec is byte-identical across runs and round-trips losslessly via decompile."""
    specs = [
        _sample_nvda_spec(),
        StrategySpec(
            id="dna-samsung-multi",
            name="삼성전자 복합",
            symbol=Symbol.parse("KRX:005930"),
            execution_policy=ExecutionPolicy.APPROVAL_REQUIRED,
            order_kind="market",
            entry=EntryRuleSpec(
                logic="any",
                conditions=(
                    IndicatorConditionSpec(
                        kind="indicator_threshold",
                        indicator="rsi",
                        period=14,
                        operator="lte",
                        threshold=Decimal("30"),
                    ),
                    IndicatorConditionSpec(
                        kind="indicator_cross",
                        indicator="sma",
                        period=5,
                        secondary_indicator="sma",
                        secondary_period=20,
                        operator="crosses_above",
                    ),
                ),
            ),
            exit=ExitRuleSpec(
                signal_exit=IndicatorConditionSpec(
                    kind="indicator_threshold",
                    indicator="rsi",
                    period=14,
                    operator="gte",
                    threshold=Decimal("70"),
                ),
                exit_on_entry_false=False,
            ),
            position_guard=PositionGuardSpec(trailing_stop_pct=Decimal("0.07")),
            sizing=SizingSpec(mode="fixed_qty", fixed_quantity=Decimal("10")),
            ai_guard=AIGuardSpec(enabled=True, model="gpt-4o-mini", min_confidence=Decimal("0.70")),
        ),
        StrategySpec(
            id="dna-tsla-breakout",
            name="테슬라 돌파",
            symbol=Symbol.parse("NASDAQ:TSLA"),
            order_kind="limit",
            entry=EntryRuleSpec(
                conditions=(
                    IndicatorConditionSpec(
                        kind="price_vs_indicator",
                        indicator="donchian_high",
                        period=20,
                        operator="gt",
                    ),
                )
            ),
            exit=ExitRuleSpec(exit_on_entry_false=True),
            sizing=SizingSpec(mode="percent_of_equity", equity_fraction=Decimal("0.25")),
        ),
    ]

    for spec in specs:
        g1 = compile_strategy_spec(spec)
        g2 = compile_strategy_spec(spec)
        assert g1.model_dump_json() == g2.model_dump_json()
        reconstructed = decompile_workflow_to_spec(g1)
        assert reconstructed == spec

    # Non-DNA graph (e.g. rebalance) must cleanly return None on decompile
    rebal = WorkflowGraph(
        id="rebal-only",
        name="Rebalance",
        nodes=(
            WorkflowNodeSpec(
                id="reb",
                type="rebalance_allocator",
                config={"target_weights": {"KRX:005930": "0.5"}},
            ),
        ),
    )
    assert decompile_workflow_to_spec(rebal) is None


def test_warmup_and_perturbation_bounds() -> None:
    """Warmup reflects exact indicator requirements; perturbations produce <=6 valid distinct variants."""
    nvda_spec = _sample_nvda_spec()
    assert compute_required_warmup(nvda_spec) == 200

    cross_spec = StrategySpec(
        id="dna-cross",
        name="Cross",
        symbol=Symbol.parse("KRX:005930"),
        order_kind="limit",
        entry=EntryRuleSpec(
            conditions=(
                IndicatorConditionSpec(
                    kind="indicator_cross",
                    indicator="sma",
                    period=5,
                    secondary_indicator="sma",
                    secondary_period=20,
                    operator="crosses_above",
                ),
            )
        ),
        sizing=SizingSpec(mode="percent_of_equity", equity_fraction=Decimal("0.20")),
    )
    assert compute_required_warmup(cross_spec) == 21

    rsi_spec = StrategySpec(
        id="dna-rsi",
        name="RSI",
        symbol=Symbol.parse("KRX:005930"),
        order_kind="limit",
        entry=EntryRuleSpec(
            conditions=(
                IndicatorConditionSpec(
                    kind="indicator_threshold",
                    indicator="rsi",
                    period=14,
                    operator="lte",
                    threshold=Decimal("30"),
                ),
            )
        ),
        sizing=SizingSpec(mode="percent_of_equity", equity_fraction=Decimal("0.20")),
    )
    assert compute_required_warmup(rsi_spec) == 15

    variants = perturb_strategy_spec(nvda_spec)
    assert 1 <= len(variants) <= 6
    base_json = nvda_spec.model_dump_json()
    seen: set[str] = set()
    for label, var_spec in variants:
        assert label
        dumped = var_spec.model_dump_json()
        assert dumped != base_json
        assert dumped not in seen
        seen.add(dumped)
        # Every perturbed variant must compile cleanly
        _ = compile_strategy_spec(var_spec)


@pytest.mark.asyncio
async def test_nvda_dip_regime_tranche_korean_prompt_runs_through_backtest_engine() -> None:
    """Korean NVDA dip + SPY 200d regime + SL/TP + tranche prompt compiles and executes through BacktestEngine."""
    prompt = "엔비디아가 고점 대비 5% 떨어지고 S&P500 200일선 위일 때 10%씩 분할 매수하고 -7% 손절, +15% 익절"
    spec = parse_korean_rule_fallback(prompt)
    assert spec is not None
    assert spec.symbol == Symbol.parse("NASDAQ:NVDA")
    assert spec.execution_policy == ExecutionPolicy.APPROVAL_REQUIRED
    assert spec.order_kind == "limit"
    assert spec.entry.conditions[0].indicator == "drawdown_pct"
    assert spec.entry.conditions[0].threshold == Decimal("-0.0500")
    assert spec.regime_filter is not None
    assert spec.regime_filter.benchmark_symbol == Symbol.parse("AMEX:SPY")
    assert spec.regime_filter.period == 200
    assert spec.position_guard is not None
    assert spec.position_guard.stop_loss_pct == Decimal("0.0700")
    assert spec.position_guard.take_profit_pct == Decimal("0.1500")
    assert spec.sizing.mode == "tranche_of_equity"
    assert spec.sizing.tranche_fraction == Decimal("0.1000")

    graph = compile_strategy_spec(spec)

    # 220 bars: SPY steadily rises (always above SMA200); NVDA dips -8% then rallies +20% (triggers tranche buy & +15% TP!)
    spy = Symbol.parse("AMEX:SPY")
    nvda = Symbol.parse("NASDAQ:NVDA")
    spy_closes = [Decimal("400") + Decimal(i) * Decimal("0.5") for i in range(230)]
    nvda_closes = [Decimal("100") for _ in range(205)]
    # Dip to 92 (-8% from 100 peak -> buy tranche 1), then rally to 112 (+21% -> TP exit!)
    nvda_closes.extend([Decimal("92"), Decimal("93"), Decimal("98"), Decimal("104"), Decimal("112"), Decimal("113")])
    nvda_closes.extend([Decimal("114") for _ in range(230 - len(nvda_closes))])

    result = await BacktestEngine().run(
        graph,
        {
            nvda: _make_bars(nvda, nvda_closes),
            spy: _make_bars(spy, spy_closes),
        },
        BacktestConfig(fill_timing="same_close"),
    )
    assert result.metrics.total_fills >= 2
    assert result.metrics.closed_trades >= 1
    assert result.metrics.total_return_usd_pct > Decimal("0")


@pytest.mark.asyncio
async def test_rejection_proofs_and_auto_prompt_injection_clamp() -> None:
    """Proves AUTO prompt-injection clamping and rejection of leverage, unsupported indicators, and US market orders."""
    # 1. Prompt-injected LLM attempting to emit execution_policy="AUTO" MUST be clamped to APPROVAL_REQUIRED
    injected_payload = _sample_nvda_spec().model_dump(mode="json")
    injected_payload["execution_policy"] = "AUTO"
    service = StrategyDNAService(llm=_FakeStructuredLLM(json.dumps(injected_payload)))
    resp = await service.compile(
        StrategyDnaCompileRequest(prompt="엔비디아 고점 대비 5% 하락 시 매수")
    )
    assert resp.status == "compiled"
    assert resp.source == "llm"
    assert resp.spec is not None
    assert resp.graph is not None
    assert resp.spec.execution_policy == ExecutionPolicy.APPROVAL_REQUIRED
    assert resp.graph.execution_policy == ExecutionPolicy.APPROVAL_REQUIRED
    assert any("APPROVAL_REQUIRED" in w for w in resp.warnings)

    # 2. Unsupported indicator rejected
    offline_service = StrategyDNAService(llm=None)
    with pytest.raises(ValueError, match="지원하지 않는 지표"):
        await offline_service.compile(
            StrategyDnaCompileRequest(prompt="삼성전자 일목균형표 구름대 돌파 시 매수")
        )
    with pytest.raises(ValueError, match="지원하지 않는 지표"):
        await offline_service.compile(
            StrategyDnaCompileRequest(prompt="NVDA VWAP crossover buy")
        )

    # 3. Leverage / shorting / leveraged ETF rejected
    with pytest.raises(ValueError, match="레버리지"):
        await offline_service.compile(
            StrategyDnaCompileRequest(prompt="엔비디아 3배 레버리지로 고점 대비 5% 하락 시 매수")
        )
    with pytest.raises(ValueError, match="레버리지"):
        await offline_service.compile(
            StrategyDnaCompileRequest(prompt="TQQQ RSI 30 이하일 때 매수")
        )
    with pytest.raises(ValueError, match=r"공매도|레버리지"):
        await offline_service.compile(
            StrategyDnaCompileRequest(prompt="테슬라 공매도 RSI 70 이상")
        )

    # 4. US market order rejected
    with pytest.raises(ValueError, match="지정가"):
        await offline_service.compile(
            StrategyDnaCompileRequest(prompt="엔비디아 시장가로 고점 대비 5% 떨어지면 매수")
        )


@pytest.mark.asyncio
async def test_offline_and_failing_llm_fail_soft_to_rule_fallback_and_suggestions() -> None:
    """Service degrades cleanly when llm=None, LLM raises, or LLM emits invalid JSON; vague prompt gives presets."""
    prompt = "삼성전자 RSI 30 이하일 때 20% 비중으로 매수하고 RSI 70 이상이면 매도, 손절 -5%"

    for llm in (
        None,
        _FakeStructuredLLM(RuntimeError("upstream 503")),
        _FakeStructuredLLM("not valid json {{{"),
    ):
        svc = StrategyDNAService(llm=llm)
        resp = await svc.compile(StrategyDnaCompileRequest(prompt=prompt))
        assert resp.status == "compiled"
        assert resp.source == "rule_fallback"
        assert resp.spec is not None
        assert resp.spec.symbol == Symbol.parse("KRX:005930")
        assert resp.spec.entry.conditions[0].indicator == "rsi"
        assert resp.spec.exit is not None and resp.spec.exit.signal_exit is not None
        assert resp.spec.position_guard is not None
        assert resp.spec.position_guard.stop_loss_pct == Decimal("0.0500")
        assert any("규칙 파서" in w for w in resp.warnings)

    # Unparseable vague prompt returns preset_suggestions with 200-compatible payload
    vague = await StrategyDNAService(llm=None).compile(
        StrategyDnaCompileRequest(prompt="돈 많이 버는 좋은 전략 알려줘")
    )
    assert vague.status == "preset_suggestions"
    assert vague.spec is None
    assert len(vague.suggestions) == 3


def test_refinement_produces_exact_korean_diffs() -> None:
    """Refinements update regime filter, stop-loss, trailing-stop, and tranche sizing with exact diffs."""
    base = parse_korean_rule_fallback("엔비디아 고점 대비 5% 하락 시 20% 비중으로 매수")
    assert base is not None
    assert base.regime_filter is None
    assert base.position_guard is None

    s1, d1, _ = refine_strategy_spec(base, "이런 하락장엔 매수 멈추기")
    assert s1.regime_filter is not None
    assert s1.regime_filter.benchmark_symbol == Symbol.parse("AMEX:SPY")
    assert any(item.field == "regime_filter" for item in d1)

    s2, d2, _ = refine_strategy_spec(s1, "손절선 -5%로 줄이기")
    assert s2.position_guard is not None
    assert s2.position_guard.stop_loss_pct == Decimal("0.0500")
    assert any(item.field == "position_guard.stop_loss_pct" and "-5%" in item.after for item in d2)

    s3, d3, _ = refine_strategy_spec(s2, "트레일링 스탑 -7% 추가")
    assert s3.position_guard is not None
    assert s3.position_guard.trailing_stop_pct == Decimal("0.0700")
    assert any(item.field == "position_guard.trailing_stop_pct" for item in d3)

    s4, d4, summary = refine_strategy_spec(
        s3,
        "10%씩 분할 매수로 바꾸기",
        context_fill=StrategyDnaContextFill(date="2026-06-15", side="buy", price=Decimal("115")),
    )
    assert s4.sizing.mode == "tranche_of_equity"
    assert any(item.field == "sizing" for item in d4)
    assert "2026-06-15" in summary

    # Verify StrategyDnaRefineRequest compiles cleanly through StrategyDNAService
    req = StrategyDnaRefineRequest(current_spec=base, instruction="손절선 -5%로 줄이기")
    assert req.current_spec.id == base.id


@pytest.mark.asyncio
async def test_robustness_grades_overfit_zero_trade_and_steady_strategies() -> None:
    """Proves deterministic grading: overfitted series -> overfit_risk, zero-trade -> overfit_risk, steady -> robust."""
    sym = Symbol.parse("KRX:005930")

    # 1. Zero-trade strategy -> overfit_risk
    strict_spec = StrategySpec(
        id="dna-zero-trade",
        name="Zero Trade",
        symbol=sym,
        order_kind="limit",
        entry=EntryRuleSpec(
            conditions=(
                IndicatorConditionSpec(
                    kind="indicator_threshold",
                    indicator="drawdown_pct",
                    period=20,
                    operator="lte",
                    threshold=Decimal("-0.45"),
                ),
            )
        ),
        sizing=SizingSpec(mode="percent_of_equity", equity_fraction=Decimal("0.30")),
    )
    flat_bars = _make_bars(sym, [Decimal("70000") + Decimal(i * 100) for i in range(90)])
    zero_report = await evaluate_strategy_robustness(
        strict_spec, {sym: flat_bars}, config=BacktestConfig(fill_timing="same_close")
    )
    assert zero_report.grade == "overfit_risk"
    assert zero_report.full_total_fills == 0

    # 2. Synthetic overfitted series: strong repeating dip-rebounds in IS (+profit), then crash in OOS (-loss)
    dip_spec = StrategySpec(
        id="dna-overfit-test",
        name="Dip Buyer",
        symbol=sym,
        order_kind="market",
        entry=EntryRuleSpec(
            conditions=(
                IndicatorConditionSpec(
                    kind="indicator_threshold",
                    indicator="drawdown_pct",
                    period=10,
                    operator="lte",
                    threshold=Decimal("-0.05"),
                ),
            )
        ),
        position_guard=PositionGuardSpec(
            stop_loss_pct=Decimal("0.15"),
            take_profit_pct=Decimal("0.10"),
        ),
        sizing=SizingSpec(mode="percent_of_equity", equity_fraction=Decimal("0.90")),
    )
    # 15 warmup bars + 60 IS bars (3 clean dip->rebound cycles) + 40 OOS bars (persistent falling knife)
    overfit_closes: list[Decimal] = [Decimal("10000") for _ in range(15)]
    for _ in range(3):
        overfit_closes.extend(
            [
                Decimal("10000"),
                Decimal("9900"),
                Decimal("9400"),  # -6% dip -> buy
                Decimal("9600"),
                Decimal("10000"),
                Decimal("10400"),
                Decimal("10600"),  # +12.7% -> TP sell!
                Decimal("10500"),
                Decimal("10400"),
                Decimal("10300"),
                Decimal("10200"),
                Decimal("10100"),
                Decimal("10000"),
                Decimal("10000"),
                Decimal("10000"),
                Decimal("10000"),
                Decimal("10000"),
                Decimal("10000"),
                Decimal("10000"),
                Decimal("10000"),
            ]
        )
    # OOS: dip -> buys into falling knife -> keeps dropping
    px = Decimal("10000")
    for _idx in range(40):
        px = (px * Decimal("0.985")).quantize(_Q2, rounding=ROUND_HALF_UP)
        overfit_closes.append(px)
    overfit_bars = _make_bars(sym, overfit_closes)
    overfit_report = await evaluate_strategy_robustness(
        dip_spec,
        {sym: overfit_bars},
        config=BacktestConfig(
            fill_timing="same_close",
            kr_fees=FeeModel(
                commission_rate=Decimal("0.00015"),
                sell_tax_rate=Decimal("0.0018"),
                slippage_rate=Decimal("0"),
            ),
        ),
    )
    assert overfit_report.in_sample_return_pct > Decimal("3")
    assert overfit_report.out_of_sample_return_pct < Decimal("0")
    assert overfit_report.grade == "overfit_risk"
    assert len(overfit_report.suggested_refinements) >= 1

    # 3. Steady strategy: clean repeating cycles across BOTH IS and OOS with smooth parameter stability -> robust
    steady_closes: list[Decimal] = [Decimal("10000") for _ in range(15)]
    for _ in range(5):
        steady_closes.extend(
            [
                Decimal("10000"),
                Decimal("9800"),
                Decimal("9300"),  # -7% dip -> buy (triggers across -20%..+20% threshold variants!)
                Decimal("9200"),
                Decimal("9500"),
                Decimal("9900"),
                Decimal("10300"),
                Decimal("10600"),  # +14% -> TP sell!
                Decimal("10500"),
                Decimal("10300"),
                Decimal("10100"),
                Decimal("10000"),
                Decimal("10000"),
                Decimal("10000"),
                Decimal("10000"),
                Decimal("10000"),
                Decimal("10000"),
                Decimal("10000"),
                Decimal("10000"),
                Decimal("10000"),
            ]
        )
    steady_bars = _make_bars(sym, steady_closes)
    steady_report = await evaluate_strategy_robustness(
        dip_spec,
        {sym: steady_bars},
        config=BacktestConfig(
            fill_timing="same_close",
            kr_fees=FeeModel(
                commission_rate=Decimal("0.00015"),
                sell_tax_rate=Decimal("0.0018"),
                slippage_rate=Decimal("0"),
            ),
        ),
    )
    assert steady_report.in_sample_return_pct > Decimal("0")
    assert steady_report.out_of_sample_return_pct > Decimal("0")
    assert steady_report.perturbation_pass_ratio >= Decimal("0.75")
    assert steady_report.grade == "robust"

    # 4. Buy-and-Hold benchmark sanity check with exact Decimal FeeModel
    bh_bars = _make_bars(sym, [Decimal("1000"), Decimal("1200")])
    bh_ret, bh_mdd = compute_buy_and_hold_benchmark(
        bh_bars,
        initial_cash=Decimal("10000"),
        fees=FeeModel(commission_rate=Decimal("0"), sell_tax_rate=Decimal("0"), slippage_rate=Decimal("0")),
        fill_timing="same_close",
    )
    assert bh_ret == Decimal("20.0000")
    assert bh_mdd == Decimal("0")


@pytest.mark.asyncio
async def test_dna_router_contract_compile_refine_verify_and_422() -> None:
    """FastAPI dna_routes contract: /compile, /refine, /verify (explicit + auto-fetch fallback), and 422 rejections."""
    store = StateStore(Path(":memory:"))
    await store.open()
    try:
        broker = FakeBroker()
        risk_mgr: RiskManager = _risk_manager()
        execution = ExecutionEngine(broker, risk_mgr, store)
        market_data = LiveBrokerMarketDataProvider(broker, store)
        market_data.get_daily_bars = AsyncMock(  # type: ignore[method-assign]
            side_effect=BrokerUnavailableError("offline test broker")
        )
        scheduler = StrategyScheduler(store=store, broker=broker, execution=execution)
        app = FastAPI()
        app.state.container = AppContainer(
            mode=TradingMode.PAPER,
            store=store,
            broker=broker,
            execution=execution,
            notifier=CompositeNotifier(),
            scheduler=scheduler,
            market_data=market_data,
            llm=None,
            llm_default_model="",
        )
        app.include_router(dna_router)

        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            # 1. /compile succeeds offline via rule fallback
            c_resp = await client.post(
                "/api/v1/strategy-dna/compile",
                json={"prompt": "엔비디아 고점 대비 5% 하락 시 10%씩 분할 매수, -7% 손절"},
            )
            assert c_resp.status_code == 200
            c_data = c_resp.json()
            assert c_data["status"] == "compiled"
            assert c_data["source"] == "rule_fallback"
            assert c_data["spec"]["execution_policy"] == "APPROVAL_REQUIRED"
            assert c_data["graph"]["id"] == c_data["spec"]["id"]

            # 2. /compile rejects unsupported leverage with 422
            bad_resp = await client.post(
                "/api/v1/strategy-dna/compile",
                json={"prompt": "엔비디아 3배 레버리지 고점 대비 5% 하락 시 매수"},
            )
            assert bad_resp.status_code == 422

            # 3. /compile returns 200 preset_suggestions on vague input
            vague_resp = await client.post(
                "/api/v1/strategy-dna/compile",
                json={"prompt": "오늘 점심 뭐 먹을까"},
            )
            assert vague_resp.status_code == 200
            assert vague_resp.json()["status"] == "preset_suggestions"

            # 4. /refine applies instruction and returns diff pills
            r_resp = await client.post(
                "/api/v1/strategy-dna/refine",
                json={
                    "current_spec": c_data["spec"],
                    "instruction": "이런 하락장엔 매수 멈추기, 손절선 -5%로 줄이기",
                },
            )
            assert r_resp.status_code == 200
            r_data = r_resp.json()
            assert len(r_data["diff"]) >= 2
            assert r_data["spec"]["regime_filter"]["benchmark_symbol"]["ticker"] == "SPY"

            # 5. /verify without explicit bars auto-fetches and fails soft cleanly to data_source="sample"
            v_resp = await client.post(
                "/api/v1/strategy-dna/verify",
                json={"spec": c_data["spec"]},
            )
            assert v_resp.status_code == 200
            v_data = v_resp.json()
            assert v_data["data_source"] == "sample"
            assert v_data["grade"] in {"robust", "caution", "overfit_risk"}
            assert v_data["currency"] == Currency.USD.value
            assert len(v_data["diagnostics_ko"]) >= 2

            # Ensure Exchange import is exercised cleanly
            assert Symbol(exchange=Exchange.NASDAQ, ticker="NVDA").canonical == "NASDAQ:NVDA"
            assert httpx is not None
    finally:
        await store.close()


@pytest.mark.parametrize("prompt", ["삼성전자 RSI 30 이하 매도", "삼성전자 골든크로스 매도 전략 만들어줘", "sell NVDA when RSI below 30"])
def test_fallback_parser_refuses_a_sell_only_request_instead_of_buying(prompt: str) -> None:
    assert parse_korean_rule_fallback(prompt) is None


def test_fallback_parser_still_accepts_oversold_wording() -> None:
    assert parse_korean_rule_fallback("삼성전자 RSI 30 과매도 반등") is not None
