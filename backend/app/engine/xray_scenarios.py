"""Deterministic historical & FX stress-test engine for Risk X-Ray (G.6)."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from app.domain.models import AccountSnapshot, Currency
from app.engine.xray_models import PositionStressImpact, StressScenarioResult
from app.market.symbols import ThemeId, lookup_catalog_meta

ZERO = Decimal("0")
ONE = Decimal("1")
NEG_ONE = Decimal("-1")
_KRW_QUANT = Decimal("0.01")
_PCT_QUANT = Decimal("0.0001")


@dataclass(frozen=True)
class StressScenarioSpec:
    """Immutable deterministic shock specification for one market stress scenario."""

    scenario_id: str
    title_ko: str
    title_en: str
    subtitle_ko: str
    subtitle_en: str
    historical_ref: str
    fx_shock_pct: Decimal
    default_kr_shock_pct: Decimal
    default_us_shock_pct: Decimal
    theme_shocks: dict[ThemeId, Decimal]

    def base_equity_shock(self, theme_id: ThemeId, *, is_us_underlying: bool) -> Decimal:
        if theme_id in self.theme_shocks:
            return self.theme_shocks[theme_id]
        return self.default_us_shock_pct if is_us_underlying else self.default_kr_shock_pct


STRESS_SCENARIOS: tuple[StressScenarioSpec, ...] = (
    StressScenarioSpec(
        scenario_id="black_monday_2024_08",
        title_ko="2024년 8월 블랙먼데이",
        title_en="Aug 2024 Black Monday",
        subtitle_ko="엔캐리 청산과 AI 반도체 투매로 코스피 -11%, 반도체·빅테크가 급락한 충격",
        subtitle_en="Yen carry unwind and semiconductor sell-off hitting KOSPI (-11%) and AI chips.",
        historical_ref="2024-08-05",
        fx_shock_pct=Decimal("0.0250"),
        default_kr_shock_pct=Decimal("-0.1100"),
        default_us_shock_pct=Decimal("-0.0800"),
        theme_shocks={
            "semiconductors_ai": Decimal("-0.1800"),
            "big_tech_cloud": Decimal("-0.1200"),
            "ev_battery_auto": Decimal("-0.1300"),
            "bio_healthcare": Decimal("-0.0600"),
            "finance_dividend": Decimal("-0.0700"),
            "defense_shipbuilding": Decimal("-0.0900"),
            "power_nuclear": Decimal("-0.1500"),
            "crypto_high_beta": Decimal("-0.2400"),
            "broad_index_us": Decimal("-0.0800"),
            "broad_index_kr": Decimal("-0.1100"),
            "safe_haven_gold_bond": Decimal("0.0200"),
            "consumer_media": Decimal("-0.0700"),
        },
    ),
    StressScenarioSpec(
        scenario_id="rate_shock_2022",
        title_ko="2022년 금리 급등 충격",
        title_en="2022 Rate Hike Shock",
        subtitle_ko="연준 자이언트스텝으로 기술주 -32% 급락, 반면 달러 강세(+15%)가 환율 쿠션 역할",
        subtitle_en="Aggressive Fed rate hikes (-32% tech drawdown) partly offset by +15% USD/KRW surge.",
        historical_ref="2022-01~2022-10",
        fx_shock_pct=Decimal("0.1500"),
        default_kr_shock_pct=Decimal("-0.2400"),
        default_us_shock_pct=Decimal("-0.2200"),
        theme_shocks={
            "semiconductors_ai": Decimal("-0.3600"),
            "big_tech_cloud": Decimal("-0.3200"),
            "ev_battery_auto": Decimal("-0.3500"),
            "bio_healthcare": Decimal("-0.1400"),
            "finance_dividend": Decimal("-0.0800"),
            "defense_shipbuilding": Decimal("0.0500"),
            "power_nuclear": Decimal("0.0800"),
            "crypto_high_beta": Decimal("-0.5500"),
            "broad_index_us": Decimal("-0.2500"),
            "broad_index_kr": Decimal("-0.2400"),
            "safe_haven_gold_bond": Decimal("-0.1000"),
            "consumer_media": Decimal("-0.2000"),
        },
    ),
    StressScenarioSpec(
        scenario_id="covid_crash_2020_03",
        title_ko="2020년 3월 코로나 패닉",
        title_en="Mar 2020 COVID Crash",
        subtitle_ko="글로벌 유동성 경색으로 한국·미국 주식 동반 -30% 이상 급락, 달러 +8% 급등",
        subtitle_en="Global liquidity panic triggering >30% equity drawdowns with +8% USD/KRW flight to safety.",
        historical_ref="2020-02~2020-03",
        fx_shock_pct=Decimal("0.0800"),
        default_kr_shock_pct=Decimal("-0.3200"),
        default_us_shock_pct=Decimal("-0.3400"),
        theme_shocks={
            "semiconductors_ai": Decimal("-0.3200"),
            "big_tech_cloud": Decimal("-0.2800"),
            "ev_battery_auto": Decimal("-0.3800"),
            "bio_healthcare": Decimal("-0.1600"),
            "finance_dividend": Decimal("-0.3400"),
            "defense_shipbuilding": Decimal("-0.3500"),
            "power_nuclear": Decimal("-0.3000"),
            "crypto_high_beta": Decimal("-0.4800"),
            "broad_index_us": Decimal("-0.3400"),
            "broad_index_kr": Decimal("-0.3300"),
            "safe_haven_gold_bond": Decimal("0.0500"),
            "consumer_media": Decimal("-0.3000"),
        },
    ),
    StressScenarioSpec(
        scenario_id="semi_ai_winter",
        title_ko="AI · 반도체 겨울",
        title_en="AI & Semiconductor Winter",
        subtitle_ko="빅테크 AI 설비투자 둔화로 반도체 -35%, 전력·빅테크 동반 급락 시나리오",
        subtitle_en="Hyperscaler AI capex pullback driving -35% semiconductor and -22% big-tech drawdown.",
        historical_ref="Hypothetical Sector Shock",
        fx_shock_pct=Decimal("0.0200"),
        default_kr_shock_pct=Decimal("-0.1200"),
        default_us_shock_pct=Decimal("-0.1000"),
        theme_shocks={
            "semiconductors_ai": Decimal("-0.3500"),
            "big_tech_cloud": Decimal("-0.2200"),
            "ev_battery_auto": Decimal("-0.1000"),
            "bio_healthcare": Decimal("-0.0400"),
            "finance_dividend": Decimal("-0.0500"),
            "defense_shipbuilding": Decimal("-0.0400"),
            "power_nuclear": Decimal("-0.2000"),
            "crypto_high_beta": Decimal("-0.2500"),
            "broad_index_us": Decimal("-0.1400"),
            "broad_index_kr": Decimal("-0.1800"),
            "safe_haven_gold_bond": Decimal("0.0400"),
            "consumer_media": Decimal("-0.0600"),
        },
    ),
    StressScenarioSpec(
        scenario_id="krw_surge_fx_shock",
        title_ko="원화 급등 · 환율 폭락",
        title_en="KRW Surge FX Shock",
        subtitle_ko="원/달러 환율 -12% 급락 시 미국주식과 환노출 국내상장 미국 ETF의 환차손 테스트",
        subtitle_en="USD/KRW drops -12%, exposing unhedged US stocks and KRX-listed US ETFs to FX losses.",
        historical_ref="USD/KRW -12% Shock",
        fx_shock_pct=Decimal("-0.1200"),
        default_kr_shock_pct=Decimal("-0.0200"),
        default_us_shock_pct=Decimal("0.0000"),
        theme_shocks={
            "semiconductors_ai": Decimal("-0.0300"),
            "big_tech_cloud": Decimal("0.0000"),
            "ev_battery_auto": Decimal("-0.0400"),
            "bio_healthcare": Decimal("0.0000"),
            "finance_dividend": Decimal("0.0100"),
            "defense_shipbuilding": Decimal("-0.0300"),
            "power_nuclear": Decimal("-0.0100"),
            "crypto_high_beta": Decimal("0.0000"),
            "broad_index_us": Decimal("0.0000"),
            "broad_index_kr": Decimal("-0.0100"),
            "safe_haven_gold_bond": Decimal("0.0100"),
            "consumer_media": Decimal("0.0100"),
        },
    ),
)


def _quantize_krw(value: Decimal) -> Decimal:
    return value.quantize(_KRW_QUANT, rounding=ROUND_HALF_UP)


def _quantize_pct(value: Decimal) -> Decimal:
    return value.quantize(_PCT_QUANT, rounding=ROUND_HALF_UP)


def compute_portfolio_krw_totals(
    snapshot: AccountSnapshot,
    fx_rate_usdkrw: Decimal,
) -> tuple[Decimal, Decimal, Decimal]:
    """Return (total_equity_krw, total_cash_krw, usd_cash_krw) in exact Decimal."""
    krw_bal = snapshot.balances.get(Currency.KRW)
    usd_bal = snapshot.balances.get(Currency.USD)

    krw_cash = krw_bal.cash_available if krw_bal is not None else ZERO
    usd_cash_krw = _quantize_krw(usd_bal.cash_available * fx_rate_usdkrw) if usd_bal is not None else ZERO
    total_cash_krw = _quantize_krw(krw_cash + usd_cash_krw)

    if krw_bal is not None or usd_bal is not None:
        krw_eq = krw_bal.total_equity if krw_bal is not None else ZERO
        usd_eq_krw = usd_bal.total_equity * fx_rate_usdkrw if usd_bal is not None else ZERO
        total_equity_krw = _quantize_krw(krw_eq + usd_eq_krw)
    else:
        pos_sum = ZERO
        for pos in snapshot.positions:
            if pos.quantity <= ZERO:
                continue
            mv = pos.market_value
            pos_sum += mv * fx_rate_usdkrw if pos.currency == Currency.USD else mv
        total_equity_krw = _quantize_krw(pos_sum)

    return total_equity_krw, total_cash_krw, usd_cash_krw


def evaluate_stress_scenarios(
    snapshot: AccountSnapshot,
    fx_rate_usdkrw: Decimal,
) -> tuple[StressScenarioResult, ...]:
    """Evaluate all 5 curated stress scenarios with exact KRW + FX decomposition (G.6)."""
    if fx_rate_usdkrw <= ZERO:
        raise ValueError(f"fx_rate_usdkrw must be strictly positive, got {fx_rate_usdkrw}.")

    total_equity_before_krw, total_cash_krw, usd_cash_krw = compute_portfolio_krw_totals(
        snapshot, fx_rate_usdkrw
    )
    cash_buffer_pct = (
        min(ONE, _quantize_pct(total_cash_krw / total_equity_before_krw))
        if total_equity_before_krw > ZERO
        else ZERO
    )

    results: list[StressScenarioResult] = []
    for spec in STRESS_SCENARIOS:
        impacts: list[PositionStressImpact] = []
        for pos in snapshot.positions:
            if pos.quantity <= ZERO:
                continue
            current_value_krw = _quantize_krw(
                pos.market_value * fx_rate_usdkrw
                if pos.currency == Currency.USD
                else pos.market_value
            )
            meta = lookup_catalog_meta(pos.symbol)
            underlying_ccy = meta.underlying_currency or pos.currency
            is_us_underlying = underlying_ccy == Currency.USD

            base_shock = spec.base_equity_shock(
                meta.theme_id,
                is_us_underlying=is_us_underlying,
            )
            # Leverage amplifies equity moves; equity loss is strictly floored at -100% (-1).
            effective_equity_shock = max(NEG_ONE, _quantize_pct(base_shock * meta.leverage_factor))
            effective_fx_shock = spec.fx_shock_pct if is_us_underlying else ZERO

            equity_shock_krw = _quantize_krw(current_value_krw * effective_equity_shock)
            # FX shock applies to post-equity-shock value so a wiped-out (-100%) position has 0 FX PnL
            # and equity_shock_krw + fx_shock_krw == total_pnl_krw holds identically.
            fx_shock_krw = (
                _quantize_krw(current_value_krw * (ONE + effective_equity_shock) * effective_fx_shock)
                if is_us_underlying
                else ZERO
            )
            total_pnl_krw = equity_shock_krw + fx_shock_krw
            total_pnl_pct = (
                _quantize_pct(total_pnl_krw / current_value_krw)
                if current_value_krw > ZERO
                else ZERO
            )

            impacts.append(
                PositionStressImpact(
                    symbol=pos.symbol,
                    name_ko=meta.name_ko,
                    name_en=meta.name_en,
                    theme_id=meta.theme_id,
                    leverage_factor=meta.leverage_factor,
                    underlying_currency=underlying_ccy,
                    current_value_krw=current_value_krw,
                    equity_shock_pct=effective_equity_shock,
                    fx_shock_pct=effective_fx_shock,
                    equity_shock_krw=equity_shock_krw,
                    fx_shock_krw=fx_shock_krw,
                    total_pnl_krw=total_pnl_krw,
                    total_pnl_pct=total_pnl_pct,
                )
            )

        # Unhedged USD cash also responds to USD/KRW FX moves.
        usd_cash_fx_shock_krw = _quantize_krw(usd_cash_krw * spec.fx_shock_pct)
        scenario_equity_shock_krw = sum((item.equity_shock_krw for item in impacts), ZERO)
        scenario_fx_shock_krw = (
            sum((item.fx_shock_krw for item in impacts), ZERO) + usd_cash_fx_shock_krw
        )
        scenario_total_pnl_krw = scenario_equity_shock_krw + scenario_fx_shock_krw
        scenario_total_pnl_pct = (
            _quantize_pct(scenario_total_pnl_krw / total_equity_before_krw)
            if total_equity_before_krw > ZERO
            else ZERO
        )
        total_equity_after_krw = max(ZERO, total_equity_before_krw + scenario_total_pnl_krw)

        sorted_vulnerable = sorted(
            impacts,
            key=lambda item: (item.total_pnl_krw, item.symbol.canonical),
        )

        results.append(
            StressScenarioResult(
                scenario_id=spec.scenario_id,
                title_ko=spec.title_ko,
                title_en=spec.title_en,
                subtitle_ko=spec.subtitle_ko,
                subtitle_en=spec.subtitle_en,
                historical_ref=spec.historical_ref,
                fx_shock_pct=spec.fx_shock_pct,
                total_equity_before_krw=total_equity_before_krw,
                total_equity_after_krw=total_equity_after_krw,
                equity_shock_krw=scenario_equity_shock_krw,
                fx_shock_krw=scenario_fx_shock_krw,
                total_pnl_krw=scenario_total_pnl_krw,
                total_pnl_pct=scenario_total_pnl_pct,
                cash_buffer_krw=total_cash_krw,
                cash_buffer_pct=cash_buffer_pct,
                position_impacts=tuple(impacts),
                top_vulnerable=tuple(sorted_vulnerable[:5]),
            )
        )

    return tuple(results)
