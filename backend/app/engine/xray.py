"""Risk X-Ray diagnostic engine: theme aggregation, exact-Decimal correlation, preview, loss budget (G.6, B.2)."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_FLOOR, ROUND_HALF_UP, Decimal
from itertools import combinations

from app.db.store import StateStore
from app.domain.models import (
    AccountSnapshot,
    Balance,
    Currency,
    KillSwitchState,
    LimitOrderSpec,
    MarketOrderSpec,
    OrderIntent,
    OrderSide,
    OrderSpec,
    Position,
    RiskApproved,
    RiskRejected,
    TradingMode,
)
from app.engine.risk import RiskManager
from app.engine.risk_limits import DEFAULT_USDKRW_RATE, get_cached_usdkrw
from app.engine.risk_state import OpenOrderExposure
from app.engine.xray_models import (
    CorrelatedPair,
    LossBudgetBindingConstraint,
    LossBudgetRecommendation,
    LossBudgetRequest,
    RiskHealthStatus,
    RiskXRayPreviewRequest,
    RiskXRayPreviewResponse,
    RiskXRayReport,
    StressScenarioResult,
    ThemeExposure,
)
from app.engine.xray_scenarios import compute_portfolio_krw_totals, evaluate_stress_scenarios
from app.market.symbols import ThemeId, lookup_catalog_meta

ZERO = Decimal("0")
ONE = Decimal("1")
_KRW_QUANT = Decimal("0.01")
_PCT_QUANT = Decimal("0.0001")
_CORR_QUANT = Decimal("0.0001")
_CORR_WINDOW_DAYS = 60
_CORR_MIN_OVERLAP_DAYS = 20
_CORR_REPORT_THRESHOLD = Decimal("0.50")
_THEME_CONCENTRATION_WARN = Decimal("0.35")
_THEME_CONCENTRATION_DANGER = Decimal("0.60")

THEME_LABELS: dict[ThemeId, tuple[str, str]] = {
    "semiconductors_ai": ("반도체 · AI", "Semiconductors & AI"),
    "big_tech_cloud": ("빅테크 · 클라우드", "Big Tech & Cloud"),
    "ev_battery_auto": ("전기차 · 2차전지 · 자동차", "EV, Battery & Auto"),
    "bio_healthcare": ("바이오 · 헬스케어", "Bio & Healthcare"),
    "finance_dividend": ("금융 · 배당", "Finance & Dividend"),
    "defense_shipbuilding": ("방산 · 조선 · 우주", "Defense & Shipbuilding"),
    "power_nuclear": ("전력 · 원전 · 에너지", "Power & Nuclear"),
    "crypto_high_beta": ("가상자산 · 고변동", "Crypto & High Beta"),
    "broad_index_us": ("미국 대표지수", "US Broad Index"),
    "broad_index_kr": ("국내 대표지수", "KR Broad Index"),
    "safe_haven_gold_bond": ("안전자산 (금 · 채권)", "Safe Haven (Gold & Bond)"),
    "consumer_media": ("소비재 · 미디어 · 엔터", "Consumer & Media"),
    "unclassified": ("기타 개별주", "Other / Unclassified"),
}


def _q_krw(value: Decimal) -> Decimal:
    return value.quantize(_KRW_QUANT, rounding=ROUND_HALF_UP)


def _q_pct(value: Decimal) -> Decimal:
    return value.quantize(_PCT_QUANT, rounding=ROUND_HALF_UP)


def compute_decimal_pearson(xs: Sequence[Decimal], ys: Sequence[Decimal]) -> Decimal | None:
    """Compute exact-Decimal Pearson correlation using Decimal.sqrt() (G.6)."""
    n = len(xs)
    if n < 2 or n != len(ys):
        return None
    n_dec = Decimal(n)
    mean_x = sum(xs, ZERO) / n_dec
    mean_y = sum(ys, ZERO) / n_dec

    cov = ZERO
    var_x = ZERO
    var_y = ZERO
    for x, y in zip(xs, ys, strict=True):
        dx = x - mean_x
        dy = y - mean_y
        cov += dx * dy
        var_x += dx * dx
        var_y += dy * dy

    if var_x <= ZERO or var_y <= ZERO:
        return None
    denom = (var_x * var_y).sqrt()
    if denom <= ZERO:
        return None

    raw = cov / denom
    clamped = max(Decimal("-1"), min(ONE, raw))
    return clamped.quantize(_CORR_QUANT, rounding=ROUND_HALF_UP)


def _bars_to_daily_returns(bars: list[dict[str, str | int]]) -> dict[date, Decimal]:
    """Convert chronologically ordered daily_bars rows into exact-Decimal daily returns."""
    returns: dict[date, Decimal] = {}
    prev_close: Decimal | None = None
    for row in bars:
        close_val = Decimal(str(row["close"]))
        raw_date = str(row["trading_date"])
        try:
            d = date.fromisoformat(raw_date)
        except ValueError:
            continue
        if prev_close is not None and prev_close > ZERO:
            returns[d] = (close_val - prev_close) / prev_close
        prev_close = close_val
    return returns


def _align_return_series(
    ret_a: dict[date, Decimal],
    is_us_a: bool,
    ret_b: dict[date, Decimal],
    is_us_b: bool,
    *,
    window_days: int = _CORR_WINDOW_DAYS,
) -> tuple[list[Decimal], list[Decimal]]:
    """Align two daily return series; uses US(T-1) -> KRX(T) alignment across borders."""
    pairs: list[tuple[date, Decimal, Decimal]] = []
    if is_us_a == is_us_b:
        common_dates = sorted(set(ret_a.keys()) & set(ret_b.keys()))
        for d in common_dates:
            pairs.append((d, ret_a[d], ret_b[d]))
    else:
        us_map = ret_a if is_us_a else ret_b
        kr_map = ret_b if is_us_a else ret_a
        used_us_dates: set[date] = set()
        for kr_date in sorted(kr_map.keys()):
            matched_us: date | None = None
            for lag_days in range(1, 5):
                candidate = kr_date - timedelta(days=lag_days)
                if candidate in us_map and candidate not in used_us_dates:
                    matched_us = candidate
                    break
            if matched_us is None:
                continue
            used_us_dates.add(matched_us)
            if is_us_a:
                pairs.append((kr_date, us_map[matched_us], kr_map[kr_date]))
            else:
                pairs.append((kr_date, kr_map[kr_date], us_map[matched_us]))

    tail = pairs[-window_days:]
    return [p[1] for p in tail], [p[2] for p in tail]


def aggregate_theme_exposures(
    snapshot: AccountSnapshot,
    fx_rate_usdkrw: Decimal,
) -> tuple[tuple[ThemeExposure, ...], Decimal, Decimal, Decimal]:
    """Aggregate KR+US+KRX-US-ETF holdings into cross-border themes & FX/leverage totals."""
    total_equity_krw, _, usd_cash_krw = compute_portfolio_krw_totals(snapshot, fx_rate_usdkrw)
    theme_values: dict[ThemeId, Decimal] = {}
    theme_symbols: dict[ThemeId, list[str]] = {}
    unhedged_usd_krw = usd_cash_krw
    leveraged_krw = ZERO
    positions_total_krw = ZERO

    for pos in snapshot.positions:
        if pos.quantity <= ZERO:
            continue
        mv_krw = _q_krw(
            pos.market_value * fx_rate_usdkrw
            if pos.currency == Currency.USD
            else pos.market_value
        )
        positions_total_krw += mv_krw
        meta = lookup_catalog_meta(pos.symbol)
        underlying_ccy = meta.underlying_currency or pos.currency
        if underlying_ccy == Currency.USD:
            unhedged_usd_krw += mv_krw
        if abs(meta.leverage_factor) > ONE:
            leveraged_krw += mv_krw

        theme_values[meta.theme_id] = theme_values.get(meta.theme_id, ZERO) + mv_krw
        syms = theme_symbols.setdefault(meta.theme_id, [])
        if pos.symbol.canonical not in syms:
            syms.append(pos.symbol.canonical)

    denom_krw = total_equity_krw if total_equity_krw > ZERO else positions_total_krw

    exposures: list[ThemeExposure] = []
    for theme_id, value_krw in theme_values.items():
        label_ko, label_en = THEME_LABELS[theme_id]
        weight_pct = _q_pct(value_krw / denom_krw) if denom_krw > ZERO else ZERO
        exposures.append(
            ThemeExposure(
                theme_id=theme_id,
                label_ko=label_ko,
                label_en=label_en,
                value_krw=_q_krw(value_krw),
                weight_pct=weight_pct,
                symbols=tuple(sorted(theme_symbols[theme_id])),
                is_concentrated=weight_pct >= _THEME_CONCENTRATION_WARN,
            )
        )

    exposures.sort(key=lambda item: (-item.value_krw, item.theme_id))
    return (
        tuple(exposures),
        _q_krw(unhedged_usd_krw),
        _q_krw(leveraged_krw),
        denom_krw,
    )


def without_idle_paper_dollars(
    snapshot: AccountSnapshot, mode: TradingMode
) -> tuple[AccountSnapshot, Decimal | None]:
    """The part of a paper account that is at work.

    Every KIS paper account comes with 100,000 dollars. While no US stock is held they are no
    choice of the owner's, and they hid the real weights and turned most crashes into gains.
    """
    usd = snapshot.balances.get(Currency.USD)
    in_use = any(p.currency == Currency.USD and p.quantity > ZERO for p in snapshot.positions)
    if mode != TradingMode.PAPER or usd is None or usd.total_equity <= ZERO or in_use:
        return snapshot, None
    others = {ccy: bal for ccy, bal in snapshot.balances.items() if ccy != Currency.USD}
    return snapshot.model_copy(update={"balances": others}), usd.total_equity


def _worst_scenario(scenarios: tuple[StressScenarioResult, ...]) -> StressScenarioResult:
    return min(scenarios, key=lambda sc: (sc.total_pnl_krw, sc.scenario_id))


def _project_snapshot_after_order(
    snapshot: AccountSnapshot,
    req: RiskXRayPreviewRequest,
    ts: datetime,
) -> AccountSnapshot:
    """Create a pure in-memory post-order AccountSnapshot for what-if diagnostics."""
    ccy = req.symbol.exchange.currency
    exec_price = (
        req.limit_price
        if (req.order_kind == "limit" and req.limit_price is not None)
        else req.reference_price
    )

    positions_by_sym: dict[str, Position] = {
        pos.symbol.canonical: pos for pos in snapshot.positions if pos.quantity > ZERO
    }
    canonical = req.symbol.canonical
    existing = positions_by_sym.get(canonical)

    balances = dict(snapshot.balances)
    existing_bal = balances.get(ccy)
    cash_before = existing_bal.cash_available if existing_bal is not None else ZERO

    if req.side == OrderSide.BUY:
        order_notional = req.quantity * exec_price
        if existing is None:
            positions_by_sym[canonical] = Position(
                symbol=req.symbol,
                quantity=req.quantity,
                avg_cost=exec_price,
                last_price=exec_price,
                currency=ccy,
            )
        else:
            next_qty = existing.quantity + req.quantity
            next_avg = (
                (existing.quantity * existing.avg_cost + order_notional) / next_qty
            ).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
            positions_by_sym[canonical] = existing.model_copy(
                update={
                    "quantity": next_qty,
                    "avg_cost": next_avg,
                    "last_price": existing.last_price if existing.last_price > ZERO else exec_price,
                }
            )
        cash_after = max(ZERO, cash_before - order_notional)
    else:
        if existing is not None:
            sell_qty = min(existing.quantity, req.quantity)
            next_qty = existing.quantity - sell_qty
            proceeds = sell_qty * exec_price
            if next_qty <= ZERO:
                positions_by_sym.pop(canonical, None)
            else:
                positions_by_sym[canonical] = existing.model_copy(update={"quantity": next_qty})
            cash_after = cash_before + proceeds
        else:
            cash_after = cash_before

    ccy_pos_value = sum(
        (pos.market_value for pos in positions_by_sym.values() if pos.currency == ccy),
        ZERO,
    )
    total_equity_after = cash_after + ccy_pos_value

    if existing_bal is not None:
        balances[ccy] = existing_bal.model_copy(
            update={
                "cash_available": cash_after,
                "total_equity": total_equity_after,
                "peak_equity": max(existing_bal.peak_equity, total_equity_after),
                "as_of_utc": ts,
            }
        )
    else:
        balances[ccy] = Balance(
            currency=ccy,
            cash_available=cash_after,
            total_equity=total_equity_after,
            daily_pnl=ZERO,
            peak_equity=total_equity_after,
            as_of_utc=ts,
        )

    return AccountSnapshot(
        balances=balances,
        positions=tuple(positions_by_sym.values()),
    )


class RiskXRayService:
    """Computes Risk X-Ray reports, stateless pre-order previews, and loss-budget sizing."""

    def __init__(
        self,
        *,
        store: StateStore,
        risk_manager: RiskManager,
        default_usdkrw: Decimal = DEFAULT_USDKRW_RATE,
    ) -> None:
        self._store = store
        self._risk_manager = risk_manager
        self._default_usdkrw = default_usdkrw

    async def build_report(
        self,
        snapshot: AccountSnapshot,
        *,
        mode: TradingMode,
        now_utc: datetime | None = None,
    ) -> RiskXRayReport:
        """Build a full deterministic Risk X-Ray diagnostic report without calling live broker."""
        ts = (now_utc or datetime.now(UTC)).astimezone(UTC)
        snapshot, idle_usd = without_idle_paper_dollars(snapshot, mode)
        fx_rate, fx_source = await get_cached_usdkrw(
            self._store,
            default_rate=self._default_usdkrw,
        )

        total_equity_krw, total_cash_krw, _ = compute_portfolio_krw_totals(snapshot, fx_rate)
        cash_ratio_pct = (
            min(ONE, _q_pct(total_cash_krw / total_equity_krw))
            if total_equity_krw > ZERO
            else ZERO
        )

        scenarios = evaluate_stress_scenarios(snapshot, fx_rate)
        worst = _worst_scenario(scenarios)

        theme_exposures, unhedged_usd_krw, leveraged_krw, denom_krw = aggregate_theme_exposures(
            snapshot, fx_rate
        )
        unhedged_usd_ratio = _q_pct(unhedged_usd_krw / denom_krw) if denom_krw > ZERO else ZERO
        leveraged_ratio = _q_pct(leveraged_krw / denom_krw) if denom_krw > ZERO else ZERO

        correlated_pairs = await self._compute_correlated_pairs(
            snapshot,
            fx_rate=fx_rate,
            denom_krw=denom_krw,
            as_of_utc=ts,
        )

        warnings_ko: list[str] = []
        warnings_en: list[str] = []
        top_theme = theme_exposures[0] if theme_exposures else None

        if top_theme is not None and top_theme.weight_pct >= _THEME_CONCENTRATION_WARN:
            pct_str = f"{(top_theme.weight_pct * Decimal('100')).quantize(Decimal('0.1'))}%"
            warnings_ko.append(
                f"'{top_theme.label_ko}' 분야가 자산의 {pct_str}입니다. 이 분야가 내리면 계좌가 함께 내립니다."
            )
            warnings_en.append(
                f"High concentration ({pct_str}) in '{top_theme.label_en}'."
            )

        if leveraged_ratio > ZERO:
            lev_str = f"{(leveraged_ratio * Decimal('100')).quantize(Decimal('0.1'))}%"
            warnings_ko.append(
                f"레버리지·인버스 상품이 자산의 {lev_str}입니다. 폭락 때 손실이 배수로 커집니다."
            )
            warnings_en.append(
                f"Leveraged/inverse ETF exposure is {lev_str}; drawdowns are amplified."
            )

        if unhedged_usd_ratio >= Decimal("0.50"):
            fx_str = f"{(unhedged_usd_ratio * Decimal('100')).quantize(Decimal('0.1'))}%"
            warnings_ko.append(
                f"달러로 된 자산이 {fx_str}입니다. 원/달러 환율이 내리면 원화로 본 자산이 줄어듭니다."
            )
            warnings_en.append(
                f"Unhedged USD exposure is {fx_str}; sensitive to USD/KRW drops."
            )

        high_corr = [p for p in correlated_pairs if p.correlation >= Decimal("0.75")]
        if high_corr:
            lead = high_corr[0]
            corr_pct = f"{(lead.correlation * Decimal('100')).quantize(Decimal('0.1'))}%"
            warnings_ko.append(
                f"{lead.name_a_ko}와(과) {lead.name_b_ko}이(가) {corr_pct} 같이 움직였습니다. 나눠 담은 효과가 작습니다."
            )
            warnings_en.append(
                f"{lead.symbol_a} and {lead.symbol_b} show {corr_pct} co-movement."
            )

        health_status: RiskHealthStatus = "safe"
        if (
            worst.total_pnl_pct <= Decimal("-0.25")
            or (top_theme is not None and top_theme.weight_pct >= _THEME_CONCENTRATION_DANGER)
            or leveraged_ratio >= Decimal("0.30")
        ):
            health_status = "danger"
        elif (
            worst.total_pnl_pct <= Decimal("-0.15")
            or (top_theme is not None and top_theme.weight_pct >= _THEME_CONCENTRATION_WARN)
            or leveraged_ratio > ZERO
            or unhedged_usd_ratio >= Decimal("0.50")
            or bool(high_corr)
        ):
            health_status = "caution"

        if total_equity_krw <= ZERO or not any(p.quantity > ZERO for p in snapshot.positions):
            health_status = "safe"
            health_summary_ko = "보유한 종목이 없어 시장이 내려도 잃지 않습니다."
            health_summary_en = "No open equity positions; portfolio exposure is minimal."
        elif health_status == "danger":
            health_summary_ko = (
                f"'{worst.title_ko}'이(가) 다시 오면 자산이 "
                f"{(-worst.total_pnl_pct * Decimal('100')).quantize(Decimal('0.1'))}% 줄어듭니다."
            )
            health_summary_en = (
                f"High risk: up to {(worst.total_pnl_pct * Decimal('100')).quantize(Decimal('0.1'))}% "
                f"projected loss under {worst.title_en}."
            )
        elif health_status == "caution":
            # The first warning is the reason. Without one the crash scenarios are.
            loss = (-worst.total_pnl_pct * Decimal("100")).quantize(Decimal("0.1"))
            health_summary_ko = (
                warnings_ko[0]
                if warnings_ko
                else f"'{worst.title_ko}'이(가) 다시 오면 자산이 {loss}% 줄어듭니다."
            )
            health_summary_en = (
                warnings_en[0] if warnings_en else f"{worst.title_en} would take {loss}% of equity."
            )
        else:
            health_summary_ko = "한 분야나 환율에 크게 쏠려 있지 않습니다."
            health_summary_en = "Portfolio diversification and cash cushion look healthy."

        return RiskXRayReport(
            as_of_utc=ts,
            mode=mode,
            health_status=health_status,
            health_summary_ko=health_summary_ko,
            health_summary_en=health_summary_en,
            fx_rate_usdkrw=fx_rate,
            fx_rate_source=fx_source,
            total_equity_krw=total_equity_krw,
            total_cash_krw=total_cash_krw,
            cash_ratio_pct=cash_ratio_pct,
            unhedged_usd_exposure_krw=unhedged_usd_krw,
            unhedged_usd_ratio_pct=unhedged_usd_ratio,
            leveraged_exposure_krw=leveraged_krw,
            leveraged_ratio_pct=leveraged_ratio,
            worst_scenario_id=worst.scenario_id,
            worst_scenario_pnl_krw=worst.total_pnl_krw,
            worst_scenario_pnl_pct=worst.total_pnl_pct,
            scenarios=scenarios,
            theme_exposures=theme_exposures,
            correlated_pairs=correlated_pairs,
            correlation_window_days=_CORR_WINDOW_DAYS,
            correlation_min_overlap_days=_CORR_MIN_OVERLAP_DAYS,
            warnings_ko=tuple(warnings_ko),
            warnings_en=tuple(warnings_en),
            idle_paper_usd=idle_usd,
        )

    async def preview_order(
        self,
        snapshot: AccountSnapshot,
        req: RiskXRayPreviewRequest,
        *,
        kill_switch: KillSwitchState,
        mode: TradingMode = TradingMode.LIVE,
        open_exposure: OpenOrderExposure | None = None,
        now_utc: datetime | None = None,
    ) -> RiskXRayPreviewResponse:
        """Run stateless RiskManager.evaluate_with_checks + before/after theme & stress delta."""
        ts = (now_utc or datetime.now(UTC)).astimezone(UTC)
        fx_rate, _ = await get_cached_usdkrw(
            self._store,
            default_rate=self._default_usdkrw,
        )

        spec: OrderSpec = (
            LimitOrderSpec(limit_price=req.limit_price)
            if (req.order_kind == "limit" and req.limit_price is not None)
            else MarketOrderSpec()
        )
        intent = OrderIntent(
            strategy_id="risk-xray-preview",
            run_id="preview",
            symbol=req.symbol,
            side=req.side,
            quantity=req.quantity,
            spec=spec,
            reference_price=req.reference_price,
            rationale="pre-order risk preview",
            created_at_utc=ts,
        )

        verdict, checks = self._risk_manager.evaluate_with_checks(
            intent,
            snapshot,
            kill_switch,
            now_utc=ts,
            open_exposure=open_exposure,
        )
        approved = isinstance(verdict, RiskApproved)
        rejection_reasons = verdict.reasons if isinstance(verdict, RiskRejected) else ()

        meta = lookup_catalog_meta(req.symbol)
        theme_label_ko, theme_label_en = THEME_LABELS[meta.theme_id]
        # The limits above saw the whole account. The weights below leave idle paper dollars out,
        # as the risk check does, unless this order would use them.
        if req.symbol.exchange.currency != Currency.USD:
            snapshot, _ = without_idle_paper_dollars(snapshot, mode)

        before_themes, before_usd_krw, _, before_denom = aggregate_theme_exposures(
            snapshot, fx_rate
        )
        after_snapshot = _project_snapshot_after_order(snapshot, req, ts)
        after_themes, after_usd_krw, _, after_denom = aggregate_theme_exposures(
            after_snapshot, fx_rate
        )

        before_map = {t.theme_id: t.weight_pct for t in before_themes}
        after_map = {t.theme_id: t.weight_pct for t in after_themes}
        theme_weight_before = before_map.get(meta.theme_id, ZERO)
        theme_weight_after = after_map.get(meta.theme_id, ZERO)

        unhedged_before = _q_pct(before_usd_krw / before_denom) if before_denom > ZERO else ZERO
        unhedged_after = _q_pct(after_usd_krw / after_denom) if after_denom > ZERO else ZERO

        before_scenarios = {
            sc.scenario_id: sc for sc in evaluate_stress_scenarios(snapshot, fx_rate)
        }
        after_scenarios_tuple = evaluate_stress_scenarios(after_snapshot, fx_rate)
        worst_after = _worst_scenario(after_scenarios_tuple)
        worst_before = before_scenarios[worst_after.scenario_id]
        worst_delta = worst_after.total_pnl_krw - worst_before.total_pnl_krw

        warnings_ko: list[str] = []
        warnings_en: list[str] = []
        if theme_weight_after >= _THEME_CONCENTRATION_WARN and theme_weight_after > theme_weight_before:
            pct_str = f"{(theme_weight_after * Decimal('100')).quantize(Decimal('0.1'))}%"
            warnings_ko.append(
                f"이 주문 뒤에는 '{theme_label_ko}' 분야가 자산의 {pct_str}가 됩니다."
            )
            warnings_en.append(
                f"After this order, '{theme_label_en}' reaches {pct_str}."
            )
        if abs(meta.leverage_factor) > ONE and req.side == OrderSide.BUY:
            warnings_ko.append(
                f"{meta.name_ko}는 {meta.leverage_factor}배 레버리지 상품입니다."
            )
            warnings_en.append(
                f"{meta.name_en} carries {meta.leverage_factor}x leverage."
            )

        severity: RiskHealthStatus = "safe"
        if not approved or theme_weight_after >= _THEME_CONCENTRATION_DANGER:
            severity = "danger"
        elif (
            theme_weight_after >= _THEME_CONCENTRATION_WARN
            or abs(meta.leverage_factor) > ONE
            or (worst_delta < ZERO and worst_after.total_pnl_pct <= Decimal("-0.20"))
        ):
            severity = "caution"

        return RiskXRayPreviewResponse(
            approved=approved,
            rejection_reasons=rejection_reasons,
            risk_checks=checks,
            severity=severity,
            theme_id=meta.theme_id,
            theme_label_ko=theme_label_ko,
            theme_label_en=theme_label_en,
            theme_weight_before=theme_weight_before,
            theme_weight_after=theme_weight_after,
            worst_scenario_id=worst_after.scenario_id,
            worst_stress_pnl_before_krw=worst_before.total_pnl_krw,
            worst_stress_pnl_after_krw=worst_after.total_pnl_krw,
            worst_stress_delta_krw=worst_delta,
            unhedged_usd_ratio_before=unhedged_before,
            unhedged_usd_ratio_after=unhedged_after,
            warnings_ko=tuple(warnings_ko),
            warnings_en=tuple(warnings_en),
        )

    def calculate_loss_budget(
        self,
        snapshot: AccountSnapshot,
        req: LossBudgetRequest,
        *,
        open_exposure: OpenOrderExposure | None = None,
    ) -> LossBudgetRecommendation:
        """Compute exact safe share count = min(budget, notional cap, weight cap, cash)."""
        ccy = req.symbol.exchange.currency
        per_share_risk = (req.entry_price * req.stop_loss_pct).quantize(
            Decimal("0.0001"), rounding=ROUND_HALF_UP
        )
        stop_loss_price = (req.entry_price * (ONE - req.stop_loss_pct)).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
        budget_qty = (req.max_loss_amount / per_share_risk).to_integral_value(
            rounding=ROUND_FLOOR
        )

        cfg = self._risk_manager.config
        max_notional = cfg.max_notional_for(ccy)
        notional_cap_qty = (max_notional / req.entry_price).to_integral_value(
            rounding=ROUND_FLOOR
        )

        exposure = open_exposure or OpenOrderExposure()
        bal = snapshot.balances.get(ccy)

        if bal is None or bal.total_equity <= ZERO:
            cash_cap_qty = ZERO
            weight_cap_qty = ZERO
            recommended_qty = ZERO
            binding: LossBudgetBindingConstraint = "insufficient_equity"
            explanation_ko = f"{'원화' if ccy == Currency.KRW else '달러'} 계좌 자산 정보가 없거나 0 이하여서 매수 가능 수량이 0주입니다."
            explanation_en = f"No positive {ccy.value} account equity available; safe quantity is 0."
        else:
            effective_cash = max(ZERO, bal.cash_available - exposure.reserved_buy_cash(ccy))
            cash_cap_qty = (effective_cash / req.entry_price).to_integral_value(
                rounding=ROUND_FLOOR
            )

            existing_pos = snapshot.position_for(req.symbol)
            existing_val = existing_pos.market_value if existing_pos is not None else ZERO
            reserved_sym = exposure.reserved_buy_symbol(req.symbol.canonical)
            max_sym_val = bal.total_equity * cfg.max_symbol_weight
            remaining_weight_val = max(ZERO, max_sym_val - existing_val - reserved_sym)
            weight_cap_qty = (remaining_weight_val / req.entry_price).to_integral_value(
                rounding=ROUND_FLOOR
            )

            recommended_qty = min(budget_qty, notional_cap_qty, weight_cap_qty, cash_cap_qty)

            if cash_cap_qty == recommended_qty and cash_cap_qty < budget_qty:
                binding = "available_cash"
                explanation_ko = f"주문 가능 현금으로는 {cash_cap_qty}주까지 살 수 있습니다."
                explanation_en = f"Bound by available cash ({cash_cap_qty} shares)."
            elif weight_cap_qty == recommended_qty and weight_cap_qty < budget_qty:
                binding = "symbol_weight_cap"
                explanation_ko = (
                    f"한 종목 비중 한도({(cfg.max_symbol_weight * Decimal('100')).quantize(Decimal('0.1'))}%)으로 "
                    f"{weight_cap_qty}주까지 살 수 있습니다."
                )
                explanation_en = (
                    f"Bound by single-symbol weight limit ({weight_cap_qty} shares)."
                )
            elif notional_cap_qty == recommended_qty and notional_cap_qty < budget_qty:
                binding = "order_notional_cap"
                explanation_ko = f"한 번에 사는 금액 한도로는 {notional_cap_qty}주까지 살 수 있습니다."
                explanation_en = f"Bound by per-order notional cap ({notional_cap_qty} shares)."
            else:
                binding = "loss_budget"
                explanation_ko = (
                    "손절가에 팔리면 적은 금액보다 많이 잃지 않는 수량입니다."
                )
                explanation_en = (
                    f"Bound by your loss budget and stop-loss distance ({recommended_qty} shares)."
                )

        estimated_notional = (recommended_qty * req.entry_price).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
        estimated_max_loss = (recommended_qty * per_share_risk).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )

        return LossBudgetRecommendation(
            symbol=req.symbol,
            currency=ccy,
            entry_price=req.entry_price,
            stop_loss_price=stop_loss_price,
            stop_loss_pct=req.stop_loss_pct,
            max_loss_amount=req.max_loss_amount,
            per_share_risk=per_share_risk,
            recommended_qty=recommended_qty,
            estimated_notional=estimated_notional,
            estimated_max_loss=estimated_max_loss,
            budget_qty=budget_qty,
            notional_cap_qty=notional_cap_qty,
            weight_cap_qty=weight_cap_qty,
            cash_cap_qty=cash_cap_qty,
            binding_constraint=binding,
            explanation_ko=explanation_ko,
            explanation_en=explanation_en,
        )

    async def _compute_correlated_pairs(
        self,
        snapshot: AccountSnapshot,
        *,
        fx_rate: Decimal,
        denom_krw: Decimal,
        as_of_utc: datetime,
    ) -> tuple[CorrelatedPair, ...]:
        active_positions = [p for p in snapshot.positions if p.quantity > ZERO]
        if len(active_positions) < 2:
            return ()

        # Read ONLY cached daily_bars; never call live broker.
        returns_by_sym: dict[str, dict[date, Decimal]] = {}
        value_by_sym: dict[str, Decimal] = {}
        name_ko_by_sym: dict[str, str] = {}
        is_us_by_sym: dict[str, bool] = {}

        for pos in active_positions:
            canonical = pos.symbol.canonical
            if canonical in returns_by_sym:
                continue
            bars = await self._store.list_daily_bars(
                pos.symbol,
                as_of_utc=as_of_utc,
                limit=90,
            )
            returns_by_sym[canonical] = _bars_to_daily_returns(bars)
            value_by_sym[canonical] = _q_krw(
                pos.market_value * fx_rate if pos.currency == Currency.USD else pos.market_value
            )
            meta = lookup_catalog_meta(pos.symbol)
            name_ko_by_sym[canonical] = meta.name_ko
            is_us_by_sym[canonical] = pos.symbol.exchange.is_us

        pairs: list[CorrelatedPair] = []
        unique_syms = sorted(returns_by_sym.keys())
        for sym_a, sym_b in combinations(unique_syms, 2):
            xs, ys = _align_return_series(
                returns_by_sym[sym_a],
                is_us_by_sym[sym_a],
                returns_by_sym[sym_b],
                is_us_by_sym[sym_b],
                window_days=_CORR_WINDOW_DAYS,
            )
            if len(xs) < _CORR_MIN_OVERLAP_DAYS:
                continue
            corr = compute_decimal_pearson(xs, ys)
            if corr is None or abs(corr) < _CORR_REPORT_THRESHOLD:
                continue

            cross_border = is_us_by_sym[sym_a] != is_us_by_sym[sym_b]
            combined_weight = (
                _q_pct((value_by_sym[sym_a] + value_by_sym[sym_b]) / denom_krw)
                if denom_krw > ZERO
                else ZERO
            )
            corr_pct = f"{(abs(corr) * Decimal('100')).quantize(Decimal('0.1'))}%"
            if corr >= ZERO:
                warn_ko = (
                    f"{corr_pct} 같은 방향으로 움직여 나눠 담은 효과가 작습니다."
                    if not cross_border
                    else f"미국 종목이 움직인 다음 날 국내 종목도 {corr_pct} 같은 방향으로 움직였습니다."
                )
                warn_en = (
                    f"{corr_pct} co-movement reduces diversification."
                    if not cross_border
                    else f"{corr_pct} cross-border co-movement (US T-1 -> KR T)."
                )
            else:
                warn_ko = f"{corr_pct} 반대로 움직여 한쪽 손실을 다른 쪽이 덜어 줍니다."
                warn_en = f"{corr_pct} inverse correlation provides diversification cushion."

            pairs.append(
                CorrelatedPair(
                    symbol_a=sym_a,
                    name_a_ko=name_ko_by_sym[sym_a],
                    symbol_b=sym_b,
                    name_b_ko=name_ko_by_sym[sym_b],
                    correlation=corr,
                    overlap_days=len(xs),
                    cross_border=cross_border,
                    combined_weight_pct=combined_weight,
                    warning_ko=warn_ko,
                    warning_en=warn_en,
                )
            )

        pairs.sort(key=lambda item: (-abs(item.correlation), item.symbol_a, item.symbol_b))
        return tuple(pairs[:10])
