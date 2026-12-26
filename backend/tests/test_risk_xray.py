"""Deterministic tests for Risk X-Ray, Stress Engine, Correlation, Loss Budget & Dynamic Limits."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import httpx
import pytest
from pydantic import ValidationError

from app.api.risk_routes import router as risk_router
from app.config import Settings
from app.db.store import StateStore
from app.domain.models import (
    AccountSnapshot,
    ApprovedOrder,
    Balance,
    BrokerOrderAck,
    Currency,
    Exchange,
    OrderStatus,
    Position,
    Quote,
    RiskConfig,
    Symbol,
    TradingMode,
)
from app.engine.risk import RiskManager
from app.engine.risk_limits import (
    RiskLimitsService,
    RiskLimitValidationError,
    ensure_risk_limits_schema,
    upsert_fx_rate,
)
from app.engine.risk_state import OpenOrderExposure
from app.engine.xray import RiskXRayService, compute_decimal_pearson
from app.engine.xray_models import (
    LossBudgetRequest,
    RiskLimitResetRequest,
    RiskLimitsUpdateRequest,
)
from app.engine.xray_scenarios import STRESS_SCENARIOS, evaluate_stress_scenarios
from app.main import create_app
from app.notifications.base import AlertEvent, AlertSeverity
from tests.bar_seed import seed_daily_bars

NOW = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)


class SpyNotifier:
    name = "spy"

    def __init__(self) -> None:
        self.events: list[AlertEvent] = []

    async def send(self, event: AlertEvent) -> None:
        self.events.append(event)

    async def close(self) -> None:
        return None


class StubBroker:
    name = "kis"
    mode = TradingMode.PAPER

    def __init__(self, snapshot: AccountSnapshot) -> None:
        self._snapshot = snapshot
        self.submit_calls = 0

    async def get_quote(self, symbol: Symbol) -> Quote:
        return Quote(
            symbol=symbol,
            last_price=Decimal("70000") if symbol.exchange.is_domestic_kr else Decimal("120.00"),
            currency=symbol.exchange.currency,
            volume=1000,
            as_of_utc=NOW,
        )

    async def get_account_snapshot(self) -> AccountSnapshot:
        return self._snapshot

    async def submit_order(self, order: ApprovedOrder) -> BrokerOrderAck:
        self.submit_calls += 1
        return BrokerOrderAck(
            broker_order_id="SHOULD-NEVER-SUBMIT",
            status=OrderStatus.SUBMITTED,
            submitted_at_utc=NOW,
        )

    async def cancel_order(self, symbol: Symbol, broker_order_id: str) -> BrokerOrderAck:
        return BrokerOrderAck(
            broker_order_id=broker_order_id,
            status=OrderStatus.CANCELLED,
            submitted_at_utc=NOW,
        )

    async def close(self) -> None:
        return None


def _default_risk_config() -> RiskConfig:
    return RiskConfig(
        max_order_notional_krw=Decimal("1000000"),
        max_order_notional_usd=Decimal("1000"),
        max_symbol_weight=Decimal("0.20"),
        max_daily_loss_pct=Decimal("0.03"),
        max_drawdown_pct=Decimal("0.10"),
        enforce_market_hours=True,
    )


def _sample_cross_border_snapshot() -> AccountSnapshot:
    return AccountSnapshot(
        balances={
            Currency.KRW: Balance(
                currency=Currency.KRW,
                cash_available=Decimal("2000000"),
                total_equity=Decimal("12000000"),
                daily_pnl=Decimal("-100000"),
                peak_equity=Decimal("12500000"),
                as_of_utc=NOW,
            ),
            Currency.USD: Balance(
                currency=Currency.USD,
                cash_available=Decimal("1000.00"),
                total_equity=Decimal("6000.00"),
                daily_pnl=Decimal("0"),
                peak_equity=Decimal("6000.00"),
                as_of_utc=NOW,
            ),
        },
        positions=(
            Position(
                symbol=Symbol(exchange=Exchange.KRX, ticker="005930"),  # 삼성전자 (4M KRW)
                quantity=Decimal("50"),
                avg_cost=Decimal("75000"),
                last_price=Decimal("80000"),
                currency=Currency.KRW,
            ),
            Position(
                symbol=Symbol(exchange=Exchange.KRX, ticker="000660"),  # SK하이닉스 (3M KRW)
                quantity=Decimal("15"),
                avg_cost=Decimal("190000"),
                last_price=Decimal("200000"),
                currency=Currency.KRW,
            ),
            Position(
                symbol=Symbol(exchange=Exchange.KRX, ticker="360750"),  # TIGER 미국S&P500 (3M KRW, unhedged USD)
                quantity=Decimal("150"),
                avg_cost=Decimal("19000"),
                last_price=Decimal("20000"),
                currency=Currency.KRW,
            ),
            Position(
                symbol=Symbol(exchange=Exchange.NASDAQ, ticker="NVDA"),  # $5,000 USD
                quantity=Decimal("50"),
                avg_cost=Decimal("90.00"),
                last_price=Decimal("100.00"),
                currency=Currency.USD,
            ),
        ),
    )


def test_stress_scenarios_exact_decomposition_unhedged_etf_and_3x_leverage_floor() -> None:
    fx = Decimal("1400")
    snapshot = AccountSnapshot(
        balances={
            Currency.KRW: Balance(
                currency=Currency.KRW,
                cash_available=Decimal("1000000"),
                total_equity=Decimal("4000000"),
                peak_equity=Decimal("4000000"),
                as_of_utc=NOW,
            ),
            Currency.USD: Balance(
                currency=Currency.USD,
                cash_available=Decimal("0"),
                total_equity=Decimal("4000"),
                peak_equity=Decimal("4000"),
                as_of_utc=NOW,
            ),
        },
        positions=(
            Position(
                symbol=Symbol(exchange=Exchange.KRX, ticker="360750"),  # TIGER 미국S&P500 (3,000,000 KRW)
                quantity=Decimal("150"),
                avg_cost=Decimal("20000"),
                last_price=Decimal("20000"),
                currency=Currency.KRW,
            ),
            Position(
                symbol=Symbol(exchange=Exchange.AMEX, ticker="SOXL"),  # 3x Semi ($2,000 = 2,800,000 KRW)
                quantity=Decimal("100"),
                avg_cost=Decimal("20"),
                last_price=Decimal("20"),
                currency=Currency.USD,
            ),
            Position(
                symbol=Symbol(exchange=Exchange.NASDAQ, ticker="TQQQ"),  # 3x Nasdaq ($2,000 = 2,800,000 KRW)
                quantity=Decimal("40"),
                avg_cost=Decimal("50"),
                last_price=Decimal("50"),
                currency=Currency.USD,
            ),
        ),
    )

    results = evaluate_stress_scenarios(snapshot, fx)
    assert len(results) == 5
    by_id = {r.scenario_id: r for r in results}
    assert set(by_id.keys()) == {s.scenario_id for s in STRESS_SCENARIOS}

    # Exact decomposition invariant holds for EVERY position and EVERY scenario total
    for scenario in results:
        assert scenario.equity_shock_krw + scenario.fx_shock_krw == scenario.total_pnl_krw
        for pos_impact in scenario.position_impacts:
            assert pos_impact.equity_shock_krw + pos_impact.fx_shock_krw == pos_impact.total_pnl_krw
            assert pos_impact.equity_shock_pct >= Decimal("-1")

    # Unhedged KRX-listed US ETF (360750) suffers -12% FX shock in krw_surge_fx_shock
    fx_shock = by_id["krw_surge_fx_shock"]
    tiger_impact = next(p for p in fx_shock.position_impacts if p.symbol.canonical == "KRX:360750")
    assert tiger_impact.underlying_currency == Currency.USD
    assert tiger_impact.equity_shock_krw == Decimal("0.00")
    assert tiger_impact.fx_shock_krw == Decimal("-360000.00")
    assert tiger_impact.total_pnl_krw == Decimal("-360000.00")

    # 3x SOXL under semi_ai_winter (-35% * 3 = -105%) is strictly floored at -100% with 0 residual FX PnL
    ai_winter = by_id["semi_ai_winter"]
    soxl_impact = next(p for p in ai_winter.position_impacts if p.symbol.canonical == "AMEX:SOXL")
    assert soxl_impact.leverage_factor == Decimal("3")
    assert soxl_impact.equity_shock_pct == Decimal("-1")
    assert soxl_impact.equity_shock_krw == Decimal("-2800000.00")
    assert soxl_impact.fx_shock_krw == Decimal("0.00")
    assert soxl_impact.total_pnl_krw == Decimal("-2800000.00")

    # 3x TQQQ under covid_crash_2020_03 (-34% * 3 = -102%) is strictly floored at -100%
    covid = by_id["covid_crash_2020_03"]
    tqqq_impact = next(p for p in covid.position_impacts if p.symbol.canonical == "NASDAQ:TQQQ")
    assert tqqq_impact.leverage_factor == Decimal("3")
    assert tqqq_impact.equity_shock_pct == Decimal("-1")
    assert tqqq_impact.total_pnl_krw == Decimal("-2800000.00")


async def test_empty_portfolio_zero_division_safety(tmp_path: Path) -> None:
    store = StateStore(tmp_path / "empty.db")
    await store.open()
    try:
        rm = RiskManager(_default_risk_config())
        xray = RiskXRayService(store=store, risk_manager=rm)
        empty = AccountSnapshot(balances={}, positions=())
        report = await xray.build_report(empty, mode=TradingMode.PAPER, now_utc=NOW)
        assert report.health_status == "safe"
        assert report.total_equity_krw == Decimal("0.00")
        assert report.cash_ratio_pct == Decimal("0")
        assert report.unhedged_usd_ratio_pct == Decimal("0")
        assert report.worst_scenario_pnl_krw == Decimal("0")
        assert report.theme_exposures == ()
        assert report.correlated_pairs == ()
        assert len(report.scenarios) == 5
    finally:
        await store.close()


async def test_cross_border_theme_aggregation_and_decimal_pearson_alignment(tmp_path: Path) -> None:
    store = StateStore(tmp_path / "corr.db")
    await store.open()
    try:
        await upsert_fx_rate(store, pair="USD/KRW", rate=Decimal("1400"), source="test", now_utc=NOW)

        nvda = Symbol(exchange=Exchange.NASDAQ, ticker="NVDA")
        samsung = Symbol(exchange=Exchange.KRX, ticker="005930")
        hynix = Symbol(exchange=Exchange.KRX, ticker="000660")
        tiger = Symbol(exchange=Exchange.KRX, ticker="360750")

        # Seed 30 daily bars: US(T-1) drives KRX(T)
        # Samsung moves identically (+1.0000) to NVDA(T-1); Hynix moves exactly opposite (-1.0000) to NVDA(T-1)
        # Tiger has only 10 bars (< 20 overlap -> fail-soft omitted from correlated_pairs)
        returns_pattern = [
            Decimal("0.02"), Decimal("-0.015"), Decimal("0.03"), Decimal("-0.025"),
            Decimal("0.01"), Decimal("0.025"), Decimal("-0.02"), Decimal("0.015"),
            Decimal("-0.03"), Decimal("0.02"), Decimal("0.018"), Decimal("-0.012"),
            Decimal("0.022"), Decimal("-0.018"), Decimal("0.014"), Decimal("-0.016"),
            Decimal("0.028"), Decimal("-0.021"), Decimal("0.019"), Decimal("-0.011"),
            Decimal("0.024"), Decimal("-0.019"), Decimal("0.017"), Decimal("-0.013"),
            Decimal("0.021"), Decimal("-0.014"),
        ]
        # Construct weekday dates so US(T-1) maps cleanly to KR(T)
        start_us = date(2026, 10, 1)
        us_price = Decimal("100")
        sam_price = Decimal("70000")
        hyn_price = Decimal("200000")
        tig_price = Decimal("20000")

        bars: list[tuple[Symbol, str, datetime, Decimal, Decimal, Decimal, Decimal, int]] = []
        us_d = start_us
        kr_d = start_us + timedelta(days=1)

        # Day 0 seed bar
        bars.append((nvda, us_d.isoformat(), datetime(us_d.year, us_d.month, us_d.day, 20, 0, tzinfo=UTC), us_price, us_price, us_price, us_price, 1000))
        bars.append((samsung, kr_d.isoformat(), datetime(kr_d.year, kr_d.month, kr_d.day, 6, 30, tzinfo=UTC), sam_price, sam_price, sam_price, sam_price, 1000))
        bars.append((hynix, kr_d.isoformat(), datetime(kr_d.year, kr_d.month, kr_d.day, 6, 30, tzinfo=UTC), hyn_price, hyn_price, hyn_price, hyn_price, 1000))
        bars.append((tiger, kr_d.isoformat(), datetime(kr_d.year, kr_d.month, kr_d.day, 6, 30, tzinfo=UTC), tig_price, tig_price, tig_price, tig_price, 1000))

        for idx, r in enumerate(returns_pattern, start=1):
            us_d = start_us + timedelta(days=idx)
            kr_d = us_d + timedelta(days=1)
            us_price = (us_price * (Decimal("1") + r)).quantize(Decimal("0.0001"))
            sam_price = (sam_price * (Decimal("1") + r)).quantize(Decimal("0.0001"))
            hyn_price = (hyn_price * (Decimal("1") - r)).quantize(Decimal("0.0001"))
            bars.append((nvda, us_d.isoformat(), datetime(us_d.year, us_d.month, us_d.day, 20, 0, tzinfo=UTC), us_price, us_price, us_price, us_price, 1000))
            bars.append((samsung, kr_d.isoformat(), datetime(kr_d.year, kr_d.month, kr_d.day, 6, 30, tzinfo=UTC), sam_price, sam_price, sam_price, sam_price, 1000))
            bars.append((hynix, kr_d.isoformat(), datetime(kr_d.year, kr_d.month, kr_d.day, 6, 30, tzinfo=UTC), hyn_price, hyn_price, hyn_price, hyn_price, 1000))
            if idx <= 10:
                tig_price = (tig_price * (Decimal("1") + r)).quantize(Decimal("0.0001"))
                bars.append((tiger, kr_d.isoformat(), datetime(kr_d.year, kr_d.month, kr_d.day, 6, 30, tzinfo=UTC), tig_price, tig_price, tig_price, tig_price, 1000))

        await seed_daily_bars(store, bars, fetched_at_utc=NOW)

        rm = RiskManager(_default_risk_config())
        xray = RiskXRayService(store=store, risk_manager=rm)
        report = await xray.build_report(
            _sample_cross_border_snapshot(),
            mode=TradingMode.PAPER,
            now_utc=NOW,
        )

        assert report.fx_rate_usdkrw == Decimal("1400")
        assert report.fx_rate_source == "cached"

        # Cross-border theme aggregation: 005930 (4M) + 000660 (3M) + NVDA ($5000 * 1400 = 7M) = 14M KRW
        # Total equity = 12M KRW + $6000 * 1400 (8.4M) = 20.4M KRW
        semi = next(t for t in report.theme_exposures if t.theme_id == "semiconductors_ai")
        assert semi.value_krw == Decimal("14000000.00")
        assert set(semi.symbols) == {"KRX:005930", "KRX:000660", "NASDAQ:NVDA"}
        assert semi.is_concentrated is True
        assert semi.weight_pct == Decimal("0.6863")

        # Exact Decimal Pearson correlations with US(T-1) -> KR(T) alignment
        pair_map = {(p.symbol_a, p.symbol_b): p for p in report.correlated_pairs}
        sam_nvda = pair_map[("KRX:005930", "NASDAQ:NVDA")]
        assert sam_nvda.cross_border is True
        assert sam_nvda.overlap_days == 26
        assert sam_nvda.correlation == Decimal("1.0000")

        hyn_nvda = pair_map[("KRX:000660", "NASDAQ:NVDA")]
        assert hyn_nvda.cross_border is True
        assert hyn_nvda.correlation == Decimal("-1.0000")

        # Tiger (< 20 overlapping days) must fail-soft and be omitted from correlated_pairs
        assert not any("360750" in (p.symbol_a, p.symbol_b) for p in report.correlated_pairs)

        # Direct unit check of compute_decimal_pearson edge cases
        assert compute_decimal_pearson([Decimal("1"), Decimal("1")], [Decimal("2"), Decimal("3")]) is None
    finally:
        await store.close()


async def test_loss_budget_binding_constraints(tmp_path: Path) -> None:
    store = StateStore(tmp_path / "budget.db")
    await store.open()
    try:
        cfg = RiskConfig(
            max_order_notional_krw=Decimal("1000000"),
            max_order_notional_usd=Decimal("1000"),
            max_symbol_weight=Decimal("0.20"),
            max_daily_loss_pct=Decimal("0.03"),
            max_drawdown_pct=Decimal("0.10"),
            enforce_market_hours=False,
        )
        xray = RiskXRayService(store=store, risk_manager=RiskManager(cfg))
        sym = Symbol(exchange=Exchange.KRX, ticker="005930")

        # 1. Bound by loss_budget: max_loss=20,000 / (100,000 * 0.10 = 10,000) -> 2 shares
        rich_snapshot = AccountSnapshot(
            balances={
                Currency.KRW: Balance(
                    currency=Currency.KRW,
                    cash_available=Decimal("5000000"),
                    total_equity=Decimal("10000000"),
                    peak_equity=Decimal("10000000"),
                    as_of_utc=NOW,
                )
            }
        )
        r_budget = xray.calculate_loss_budget(
            rich_snapshot,
            LossBudgetRequest(
                symbol=sym,
                entry_price=Decimal("100000"),
                max_loss_amount=Decimal("20000"),
                stop_loss_pct=Decimal("0.10"),
            ),
        )
        assert r_budget.recommended_qty == Decimal("2")
        assert r_budget.binding_constraint == "loss_budget"

        # 2. Bound by order_notional_cap: max_notional=1,000,000 -> 10 shares (< budget 50 shares)
        r_notional = xray.calculate_loss_budget(
            rich_snapshot,
            LossBudgetRequest(
                symbol=sym,
                entry_price=Decimal("100000"),
                max_loss_amount=Decimal("500000"),
                stop_loss_pct=Decimal("0.10"),
            ),
        )
        assert r_notional.budget_qty == Decimal("50")
        assert r_notional.notional_cap_qty == Decimal("10")
        assert r_notional.recommended_qty == Decimal("10")
        assert r_notional.binding_constraint == "order_notional_cap"

        # 3. Bound by symbol_weight_cap (including open order reservation):
        # 20% of 10M = 2M; open order reserved 1.7M -> remaining 300k -> 3 shares
        r_weight = xray.calculate_loss_budget(
            rich_snapshot,
            LossBudgetRequest(
                symbol=sym,
                entry_price=Decimal("100000"),
                max_loss_amount=Decimal("500000"),
                stop_loss_pct=Decimal("0.10"),
            ),
            open_exposure=OpenOrderExposure(
                reserved_buy_notional_by_symbol={"KRX:005930": Decimal("1700000")}
            ),
        )
        assert r_weight.weight_cap_qty == Decimal("3")
        assert r_weight.recommended_qty == Decimal("3")
        assert r_weight.binding_constraint == "symbol_weight_cap"

        # 4. Bound by available_cash: only 400k cash -> 4 shares
        low_cash = AccountSnapshot(
            balances={
                Currency.KRW: Balance(
                    currency=Currency.KRW,
                    cash_available=Decimal("400000"),
                    total_equity=Decimal("10000000"),
                    peak_equity=Decimal("10000000"),
                    as_of_utc=NOW,
                )
            }
        )
        r_cash = xray.calculate_loss_budget(
            low_cash,
            LossBudgetRequest(
                symbol=sym,
                entry_price=Decimal("100000"),
                max_loss_amount=Decimal("500000"),
                stop_loss_pct=Decimal("0.10"),
            ),
        )
        assert r_cash.cash_cap_qty == Decimal("4")
        assert r_cash.recommended_qty == Decimal("4")
        assert r_cash.binding_constraint == "available_cash"

        # 5. Missing balance -> insufficient_equity
        r_empty = xray.calculate_loss_budget(
            AccountSnapshot(balances={}),
            LossBudgetRequest(
                symbol=sym,
                entry_price=Decimal("100000"),
                max_loss_amount=Decimal("50000"),
                stop_loss_pct=Decimal("0.10"),
            ),
        )
        assert r_empty.recommended_qty == Decimal("0")
        assert r_empty.binding_constraint == "insufficient_equity"
    finally:
        await store.close()


async def test_risk_limits_hard_ceilings_mode_isolation_audit_and_restart(tmp_path: Path) -> None:
    db_path = tmp_path / "limits.db"
    store = StateStore(db_path)
    await store.open()
    try:
        await ensure_risk_limits_schema(store)
        spy = SpyNotifier()
        paper_rm = RiskManager(_default_risk_config())
        paper_svc = RiskLimitsService(
            store=store,
            risk_manager=paper_rm,
            mode=TradingMode.PAPER,
            defaults=_default_risk_config(),
            notifier=spy,
        )

        # Rejection proof 1: Pydantic extra="forbid" blocks unknown fields like kill_switch_active
        with pytest.raises(ValidationError):
            RiskLimitsUpdateRequest.model_validate({"kill_switch_active": False})

        # Rejection proof 2: weight > 1.0 rejected at schema boundary
        with pytest.raises(ValidationError):
            RiskLimitsUpdateRequest(max_symbol_weight=Decimal("1.05"), reason="too high")

        # Rejection proof 3: daily_loss > Paper ceiling (0.20) rejected
        with pytest.raises(RiskLimitValidationError, match="max_daily_loss_pct_exceeds_ceiling"):
            await paper_svc.update_limits(
                RiskLimitsUpdateRequest(max_daily_loss_pct=Decimal("0.25"), reason="testing ceiling")
            )

        # Rejection proof 4: Loosening without reason (>= 4 chars) rejected
        with pytest.raises(RiskLimitValidationError, match="loosening_requires_reason"):
            await paper_svc.update_limits(
                RiskLimitsUpdateRequest(max_order_notional_krw=Decimal("2000000"), reason="ok")
            )

        # Tightening does NOT require a long reason and does NOT emit WARNING alert
        tightened = await paper_svc.update_limits(
            RiskLimitsUpdateRequest(max_order_notional_krw=Decimal("500000"), reason=""),
            now_utc=NOW,
        )
        assert tightened.active.max_order_notional_krw == Decimal("500000")
        assert paper_rm.config.max_order_notional_krw == Decimal("500000")
        assert tightened.has_override is True
        assert len(tightened.audit_history) == 1
        assert tightened.audit_history[0].loosened is False
        assert spy.events == []

        # Loosening WITH >= 4 char reason succeeds, appends audit, and sends WARNING alert
        loosened = await paper_svc.update_limits(
            RiskLimitsUpdateRequest(
                max_order_notional_krw=Decimal("3000000"),
                max_symbol_weight=Decimal("0.35"),
                reason="모의투자 포트폴리오 리밸런싱 테스트",
            ),
            now_utc=NOW + timedelta(minutes=1),
        )
        assert loosened.active.max_order_notional_krw == Decimal("3000000")
        assert loosened.active.max_symbol_weight == Decimal("0.35")
        assert len(loosened.audit_history) == 2
        assert loosened.audit_history[0].loosened is True
        assert len(spy.events) == 1
        assert spy.events[0].severity == AlertSeverity.WARNING
        assert spy.events[0].kind == "risk_limits_loosened"

        # Mode isolation: LIVE mode service does NOT see PAPER override & enforces stricter ceilings
        live_rm = RiskManager(_default_risk_config())
        live_svc = RiskLimitsService(
            store=store,
            risk_manager=live_rm,
            mode=TradingMode.LIVE,
            defaults=_default_risk_config(),
            notifier=spy,
        )
        await live_svc.load_and_apply()
        assert live_rm.config.max_order_notional_krw == Decimal("1000000")

        # Rejection proof 5: LIVE mode locks enforce_market_hours=True
        with pytest.raises(RiskLimitValidationError, match="enforce_market_hours_locked_true_in_live_mode"):
            await live_svc.update_limits(
                RiskLimitsUpdateRequest(enforce_market_hours=False, reason="after hours attempt")
            )

        # Rejection proof 6: LIVE mode rejects weight > 0.50 and order > 10M KRW
        with pytest.raises(RiskLimitValidationError, match="max_symbol_weight_exceeds_ceiling"):
            await live_svc.update_limits(
                RiskLimitsUpdateRequest(max_symbol_weight=Decimal("0.60"), reason="live high weight")
            )
    finally:
        await store.close()

    # Restart persistence proof: fresh store + fresh RiskManager restores PAPER override
    store2 = StateStore(db_path)
    await store2.open()
    try:
        restarted_rm = RiskManager(_default_risk_config())
        restarted_svc = RiskLimitsService(
            store=store2,
            risk_manager=restarted_rm,
            mode=TradingMode.PAPER,
            defaults=_default_risk_config(),
        )
        applied = await restarted_svc.load_and_apply()
        assert applied.max_order_notional_krw == Decimal("3000000")
        assert applied.max_symbol_weight == Decimal("0.35")
        assert restarted_rm.config.max_order_notional_krw == Decimal("3000000")

        # Reset restores defaults while preserving append-only audit trail
        reset_resp = await restarted_svc.reset_defaults(
            RiskLimitResetRequest(reason="restore defaults"),
            now_utc=NOW + timedelta(minutes=2),
        )
        assert reset_resp.has_override is False
        assert reset_resp.active.max_order_notional_krw == Decimal("1000000")
        assert len(reset_resp.audit_history) == 3
        assert reset_resp.audit_history[0].action == "reset"
    finally:
        await store2.close()


async def test_risk_router_contract_all_seven_endpoints(tmp_path: Path) -> None:
    store = StateStore(tmp_path / "router.db")
    await store.open()
    broker = StubBroker(_sample_cross_border_snapshot())
    notifier = SpyNotifier()
    settings = Settings(
        trading_mode=TradingMode.PAPER,
        risk_enforce_market_hours=False,
    )
    app = create_app(
        settings=settings,
        store=store,
        broker=broker,
        notifier=notifier,
        start_scheduler=False,
    )
    app.include_router(risk_router)

    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                # 1. GET /api/v1/risk/xray
                xray_resp = await client.get("/api/v1/risk/xray")
                assert xray_resp.status_code == 200
                xray_data = xray_resp.json()
                assert len(xray_data["scenarios"]) == 5
                assert xray_data["health_status"] in {"safe", "caution", "danger"}
                assert isinstance(xray_data["total_equity_krw"], str)

                # 2. POST /api/v1/risk/xray/preview (stateless — zero broker submit calls)
                preview_resp = await client.post(
                    "/api/v1/risk/xray/preview",
                    json={
                        "symbol": {"exchange": "KRX", "ticker": "005930"},
                        "side": "buy",
                        "quantity": "10",
                        "reference_price": "80000",
                        "order_kind": "market",
                    },
                )
                assert preview_resp.status_code == 200
                preview_data = preview_resp.json()
                assert preview_data["theme_id"] == "semiconductors_ai"
                assert len(preview_data["risk_checks"]) >= 1
                assert broker.submit_calls == 0

                # 3. POST /api/v1/risk/xray/budget
                budget_resp = await client.post(
                    "/api/v1/risk/xray/budget",
                    json={
                        "symbol": {"exchange": "KRX", "ticker": "005930"},
                        "entry_price": "80000",
                        "max_loss_amount": "80000",
                        "stop_loss_pct": "0.10",
                    },
                )
                assert budget_resp.status_code == 200
                budget_data = budget_resp.json()
                assert budget_data["currency"] == "KRW"
                assert budget_data["binding_constraint"] in {
                    "loss_budget",
                    "order_notional_cap",
                    "symbol_weight_cap",
                    "available_cash",
                    "insufficient_equity",
                }

                # 4. GET /api/v1/risk/limits
                limits_resp = await client.get("/api/v1/risk/limits")
                assert limits_resp.status_code == 200
                assert limits_resp.json()["mode"] == "paper"
                assert limits_resp.json()["has_override"] is False

                # 5. POST /api/v1/risk/limits — reject unknown key (kill_switch_active) with 422
                bad_extra = await client.post(
                    "/api/v1/risk/limits",
                    json={"kill_switch_active": False, "reason": "bypass attempt"},
                )
                assert bad_extra.status_code == 422

                # 5b. POST /api/v1/risk/limits — reject ceiling violation with 422
                bad_ceiling = await client.post(
                    "/api/v1/risk/limits",
                    json={"max_daily_loss_pct": "0.50", "reason": "above ceiling"},
                )
                assert bad_ceiling.status_code == 422
                assert bad_ceiling.json()["code"] == "risk_limit_validation_error"

                # 5c. POST /api/v1/risk/limits — valid loosening succeeds
                ok_update = await client.post(
                    "/api/v1/risk/limits",
                    json={
                        "max_order_notional_krw": "2000000",
                        "reason": "paper strategy validation",
                    },
                )
                assert ok_update.status_code == 200
                assert ok_update.json()["active"]["max_order_notional_krw"] == "2000000"
                assert ok_update.json()["has_override"] is True

                # 6. POST /api/v1/risk/limits/reset
                reset_resp = await client.post(
                    "/api/v1/risk/limits/reset",
                    json={"reason": "back to defaults"},
                )
                assert reset_resp.status_code == 200
                assert reset_resp.json()["has_override"] is False
                assert reset_resp.json()["active"]["max_order_notional_krw"] == "1000000"

                # 7. POST /api/v1/risk/hwm/reset
                hwm_resp = await client.post(
                    "/api/v1/risk/hwm/reset",
                    json={"currency": "KRW", "reason": "fresh deposit baseline"},
                )
                assert hwm_resp.status_code == 200
                assert hwm_resp.json()["balances"]["KRW"]["peak_equity"] == "12000000"
                assert any(e.kind == "hwm_reset" for e in notifier.events)

                # Verify KillSwitch preview blocks when kill switch active
                await store.set_kill_switch(active=True, reason="maintenance")
                ks_preview = await client.post(
                    "/api/v1/risk/xray/preview",
                    json={
                        "symbol": {"exchange": "KRX", "ticker": "005930"},
                        "side": "buy",
                        "quantity": "1",
                        "reference_price": "80000",
                        "order_kind": "market",
                    },
                )
                assert ks_preview.status_code == 200
                assert ks_preview.json()["approved"] is False
                assert ks_preview.json()["severity"] == "danger"
                assert any("kill_switch_active" in r for r in ks_preview.json()["rejection_reasons"])
    finally:
        await store.close()
