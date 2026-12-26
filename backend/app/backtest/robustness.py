"""Deterministic 120-day strategy verification and overfitting detector (G.6, G.8, B.2)."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.backtest.engine import BacktestEngine
from app.backtest.models import BacktestConfig, BacktestResult, FeeModel
from app.domain.models import Currency, Symbol
from app.workflow.compiler import (
    compile_strategy_spec,
    compute_required_warmup,
    perturb_strategy_spec,
)
from app.workflow.models import OHLCVBar
from app.workflow.requirements import history_bars
from app.workflow.strategy_spec import StrategySpec

RobustnessGrade = Literal["robust", "caution", "overfit_risk"]

EVALUATED_BARS = 120

_ZERO = Decimal("0")
_ONE = Decimal("1")
_HUNDRED = Decimal("100")
_QUANT_4 = Decimal("0.0001")
_QUANT_2 = Decimal("0.01")


def _q4(value: Decimal) -> Decimal:
    return value.quantize(_QUANT_4, rounding=ROUND_HALF_UP)


def _q2(value: Decimal) -> Decimal:
    return value.quantize(_QUANT_2, rounding=ROUND_HALF_UP)


def _require_utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Timestamp must be timezone-aware (UTC recommended).")
    return value.astimezone(UTC)


def _fmt_pct(value: Decimal) -> str:
    q = _q2(value)
    sign = "+" if q > _ZERO else ""
    return f"{sign}{q}%"


class PerturbationOutcome(BaseModel):
    """Single +-20% parameter neighbor backtest outcome."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    label: str
    total_return_pct: Decimal
    max_drawdown_pct: Decimal
    total_fills: int = Field(ge=0)
    passed: bool


class SuggestedRefinement(BaseModel):
    """Deterministic 1-click refinement chip derived from robustness diagnostics."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    label_ko: str
    instruction: str
    reason_ko: str


class RobustnessReport(BaseModel):
    """Complete deterministic verification and overfitting diagnostic report (100% Decimal)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    spec_id: str
    symbol: Symbol
    currency: Currency
    data_source: Literal["broker", "cache", "sample"]
    evaluated_bars: int = Field(ge=0)
    warmup_bars: int = Field(ge=0)
    grade: RobustnessGrade
    full_return_pct: Decimal
    full_max_drawdown_pct: Decimal
    full_total_fills: int = Field(ge=0)
    full_closed_trades: int = Field(ge=0)
    full_win_rate_pct: Decimal
    in_sample_return_pct: Decimal
    in_sample_max_drawdown_pct: Decimal
    in_sample_fills: int = Field(ge=0)
    out_of_sample_return_pct: Decimal
    out_of_sample_max_drawdown_pct: Decimal
    out_of_sample_fills: int = Field(ge=0)
    benchmark_return_pct: Decimal
    benchmark_max_drawdown_pct: Decimal
    excess_return_vs_benchmark_pct: Decimal
    perturbation_outcomes: tuple[PerturbationOutcome, ...]
    perturbation_pass_ratio: Decimal = Field(ge=_ZERO, le=_ONE)
    diagnostics_ko: tuple[str, ...]
    suggested_refinements: tuple[SuggestedRefinement, ...]
    evaluated_at_utc: datetime

    @field_validator("evaluated_at_utc")
    @classmethod
    def _check_tz(cls, v: datetime) -> datetime:
        return _require_utc(v)


def _extract_currency_metrics(
    result: BacktestResult, currency: Currency
) -> tuple[Decimal, Decimal]:
    if currency == Currency.KRW:
        return (result.metrics.total_return_krw_pct, result.metrics.max_drawdown_krw_pct)
    return (result.metrics.total_return_usd_pct, result.metrics.max_drawdown_usd_pct)


def compute_buy_and_hold_benchmark(
    bars: list[OHLCVBar],
    *,
    initial_cash: Decimal,
    fees: FeeModel,
    fill_timing: Literal["next_open", "same_close"] = "next_open",
) -> tuple[Decimal, Decimal]:
    """Compute exact Decimal Buy-and-Hold total return (%) and max drawdown (%) under identical FeeModel."""
    if not bars or initial_cash <= _ZERO:
        return (_ZERO, _ZERO)

    entry_bar = bars[1] if (fill_timing == "next_open" and len(bars) >= 2) else bars[0]
    raw_entry_price = entry_bar.open if fill_timing == "next_open" else entry_bar.close
    if raw_entry_price <= _ZERO:
        return (_ZERO, _ZERO)

    buy_fill_price = _q4(raw_entry_price * (_ONE + fees.slippage_rate))
    unit_total_cost = buy_fill_price * (_ONE + fees.commission_rate)
    if unit_total_cost <= _ZERO:
        return (_ZERO, _ZERO)

    qty = (initial_cash / unit_total_cost).to_integral_value(rounding=ROUND_DOWN)
    if qty <= _ZERO:
        return (_ZERO, _ZERO)

    notional = buy_fill_price * qty
    commission = _q4(notional * fees.commission_rate)
    remaining_cash = initial_cash - notional - commission
    if remaining_cash < _ZERO:
        qty -= _ONE
        if qty <= _ZERO:
            return (_ZERO, _ZERO)
        notional = buy_fill_price * qty
        commission = _q4(notional * fees.commission_rate)
        remaining_cash = initial_cash - notional - commission

    peak_equity = initial_cash
    max_dd_pct = _ZERO
    start_idx = 1 if (fill_timing == "next_open" and len(bars) >= 2) else 0
    for bar in bars[start_idx:]:
        equity = remaining_cash + qty * bar.close
        if equity > peak_equity:
            peak_equity = equity
        if peak_equity > _ZERO:
            dd_pct = _q4(((peak_equity - equity) / peak_equity) * _HUNDRED)
            if dd_pct > max_dd_pct:
                max_dd_pct = dd_pct

    final_equity = remaining_cash + qty * bars[-1].close
    total_return_pct = _q4(((final_equity - initial_cash) / initial_cash) * _HUNDRED)
    return (total_return_pct, max_dd_pct)


def _perturbation_passed(
    *,
    base_return: Decimal,
    base_mdd: Decimal,
    base_fills: int,
    variant_return: Decimal,
    variant_mdd: Decimal,
    variant_fills: int,
) -> bool:
    if base_fills > 0 and variant_fills == 0:
        return False
    if base_return > _ZERO:
        return (
            variant_return >= Decimal("-2")
            and variant_return >= (base_return - Decimal("15"))
            and variant_mdd <= (base_mdd + Decimal("12"))
        )
    return (
        variant_return >= (base_return - Decimal("5"))
        and variant_mdd <= (base_mdd + Decimal("8"))
    )


def _build_suggested_refinements(
    spec: StrategySpec,
    *,
    full_mdd: Decimal,
    oos_return: Decimal,
    full_fills: int,
) -> tuple[SuggestedRefinement, ...]:
    suggestions: list[SuggestedRefinement] = []

    if spec.regime_filter is None:
        bench_label = "S&P500(SPY)" if spec.symbol.exchange.is_us else "코스피200(069500)"
        suggestions.append(
            SuggestedRefinement(
                label_ko="이런 하락장엔 매수 멈추기",
                instruction="이런 하락장엔 매수 멈추기",
                reason_ko=f"{bench_label} 200일선 아래에서 신규 매수를 중단해 하락장 손실을 줄입니다.",
            )
        )

    if (
        spec.position_guard is None
        or spec.position_guard.stop_loss_pct is None
        or spec.position_guard.stop_loss_pct > Decimal("0.05")
    ):
        suggestions.append(
            SuggestedRefinement(
                label_ko="손절선 -5%로 줄이기",
                instruction="손절선 -5%로 줄이기",
                reason_ko=(
                    f"현재 최대 낙폭({_q2(full_mdd)}%)을 방어하기 위해 -5% 고정 손절을 적용합니다."
                    if full_mdd > Decimal("8")
                    else "예상치 못한 급락에서 손실 폭을 -5%로 제한합니다."
                ),
            )
        )

    if spec.position_guard is None or spec.position_guard.trailing_stop_pct is None:
        suggestions.append(
            SuggestedRefinement(
                label_ko="트레일링 스탑 -7% 추가",
                instruction="트레일링 스탑 -7% 추가",
                reason_ko=(
                    f"후반기 수익({_fmt_pct(oos_return)}) 방어를 위해 고점 대비 -7% 하락 시 이익을 지킵니다."
                    if oos_return < _ZERO
                    else "상승 추세의 수익을 확보하면서 고점 대비 -7% 반락 시 자동 청산합니다."
                ),
            )
        )

    if spec.sizing.mode != "tranche_of_equity":
        suggestions.append(
            SuggestedRefinement(
                label_ko="10%씩 분할 매수로 바꾸기",
                instruction="10%씩 분할 매수로 바꾸기",
                reason_ko="진입 시점 리스크를 분산하기 위해 10%씩 최대 30%까지 분할 매수합니다.",
            )
        )

    if full_fills == 0 and spec.entry.conditions[0].indicator == "drawdown_pct":
        suggestions.insert(
            0,
            SuggestedRefinement(
                label_ko="진입 조건 -3%로 완화하기",
                instruction="고점 대비 -3% 하락으로 변경",
                reason_ko="검증 기간 체결이 0건이라 진입 기준을 완화해 신호 빈도를 확보합니다.",
            ),
        )

    return tuple(suggestions[:4])


def settled_warmup(spec: StrategySpec) -> int:
    """Bars before the evaluation, so that its indicators equal those of a live run."""
    graph = compile_strategy_spec(spec)
    return max(compute_required_warmup(spec), *history_bars(graph).values(), 0)


async def evaluate_strategy_robustness(
    spec: StrategySpec,
    bars_by_symbol: dict[Symbol, list[OHLCVBar]],
    *,
    config: BacktestConfig | None = None,
    data_source: Literal["broker", "cache", "sample"] = "broker",
) -> RobustnessReport:
    """Run full-window, 60/40 IS-OOS split, +-20% perturbations, and Buy-and-Hold comparison."""
    base_cfg = config or BacktestConfig()
    currency = spec.symbol.exchange.currency
    warmup = compute_required_warmup(spec)
    now_utc = datetime.now(UTC)

    primary_bars = sorted(bars_by_symbol.get(spec.symbol, []), key=lambda b: b.timestamp_utc)
    if len(primary_bars) < 4:
        return RobustnessReport(
            spec_id=spec.id,
            symbol=spec.symbol,
            currency=currency,
            data_source=data_source,
            evaluated_bars=len(primary_bars),
            warmup_bars=warmup,
            grade="overfit_risk",
            full_return_pct=_ZERO,
            full_max_drawdown_pct=_ZERO,
            full_total_fills=0,
            full_closed_trades=0,
            full_win_rate_pct=_ZERO,
            in_sample_return_pct=_ZERO,
            in_sample_max_drawdown_pct=_ZERO,
            in_sample_fills=0,
            out_of_sample_return_pct=_ZERO,
            out_of_sample_max_drawdown_pct=_ZERO,
            out_of_sample_fills=0,
            benchmark_return_pct=_ZERO,
            benchmark_max_drawdown_pct=_ZERO,
            excess_return_vs_benchmark_pct=_ZERO,
            perturbation_outcomes=(),
            perturbation_pass_ratio=_ZERO,
            diagnostics_ko=("과거 일봉 데이터가 부족해 120일 자동 검증을 완료할 수 없어요.",),
            suggested_refinements=_build_suggested_refinements(
                spec, full_mdd=_ZERO, oos_return=_ZERO, full_fills=0
            ),
            evaluated_at_utc=now_utc,
        )

    engine = BacktestEngine()
    base_graph = compile_strategy_spec(spec)

    # Trade only on settled indicators, as a live run does. With less history start after the
    # minimum warmup, and with hardly any at bar 0.
    settled = settled_warmup(spec)
    if len(primary_bars) >= settled + EVALUATED_BARS:
        eval_start_idx = settled
    else:
        eval_start_idx = warmup if len(primary_bars) > warmup + 10 else 0

    eval_slice = primary_bars[eval_start_idx:]
    eval_start_utc = eval_slice[0].timestamp_utc
    split_idx = max(1, min(len(eval_slice) - 1, (len(eval_slice) * 60) // 100))
    is_cutoff_utc = eval_slice[split_idx - 1].timestamp_utc
    oos_start_utc = eval_slice[split_idx].timestamp_utc

    full_cfg = base_cfg.model_copy(update={"evaluation_start_utc": eval_start_utc})

    # 1. Full evaluation window
    full_res = await engine.run(
        base_graph,
        bars_by_symbol,
        full_cfg,
        run_id=f"dna-full-{spec.id[:30]}",
    )
    full_ret, full_mdd = _extract_currency_metrics(full_res, currency)

    # 2. In-Sample (first 60% of evaluation window)
    is_bars = {
        sym: [bar for bar in bars if bar.timestamp_utc <= is_cutoff_utc]
        for sym, bars in bars_by_symbol.items()
    }
    is_res = await engine.run(
        base_graph,
        is_bars,
        full_cfg,
        run_id=f"dna-is-{spec.id[:30]}",
    )
    is_ret, is_mdd = _extract_currency_metrics(is_res, currency)

    # 3. Out-of-Sample (last 40% of evaluation window, preserving full warmup via evaluation_start_utc)
    oos_cfg = base_cfg.model_copy(update={"evaluation_start_utc": oos_start_utc})
    oos_res = await engine.run(
        base_graph,
        bars_by_symbol,
        oos_cfg,
        run_id=f"dna-oos-{spec.id[:30]}",
    )
    oos_ret, oos_mdd = _extract_currency_metrics(oos_res, currency)

    # 4. Exact Decimal Buy-and-Hold benchmark over identical evaluation slice & FeeModel
    initial_cash = (
        base_cfg.initial_cash_krw if currency == Currency.KRW else base_cfg.initial_cash_usd
    )
    bench_ret, bench_mdd = compute_buy_and_hold_benchmark(
        eval_slice,
        initial_cash=initial_cash,
        fees=base_cfg.fee_model_for(currency),
        fill_timing=base_cfg.fill_timing,
    )
    excess_ret = _q4(full_ret - bench_ret)

    # 5. Bounded +-20% parameter perturbation stability test
    neighbors = perturb_strategy_spec(spec)
    outcomes: list[PerturbationOutcome] = []
    passed_count = 0
    for idx, (label, neighbor_spec) in enumerate(neighbors):
        neighbor_graph = compile_strategy_spec(neighbor_spec)
        n_res = await engine.run(
            neighbor_graph,
            bars_by_symbol,
            full_cfg,
            run_id=f"dna-p{idx}-{spec.id[:26]}",
        )
        n_ret, n_mdd = _extract_currency_metrics(n_res, currency)
        passed = _perturbation_passed(
            base_return=full_ret,
            base_mdd=full_mdd,
            base_fills=full_res.metrics.total_fills,
            variant_return=n_ret,
            variant_mdd=n_mdd,
            variant_fills=n_res.metrics.total_fills,
        )
        if passed:
            passed_count += 1
        outcomes.append(
            PerturbationOutcome(
                label=label,
                total_return_pct=n_ret,
                max_drawdown_pct=n_mdd,
                total_fills=n_res.metrics.total_fills,
                passed=passed,
            )
        )

    pass_ratio = (
        _q4(Decimal(passed_count) / Decimal(len(outcomes))) if outcomes else _ZERO
    )

    # 6. Transparent deterministic RobustnessGrade classification (zero LLM-as-judge)
    is_oos_drop = is_ret - oos_ret
    overfit_reasons: list[str] = []
    caution_reasons: list[str] = []

    if full_res.metrics.total_fills == 0:
        overfit_reasons.append("검증 기간 동안 단 1건도 체결되지 않았어요 (조건이 너무 엄격합니다).")
    if is_ret > Decimal("3") and oos_ret < _ZERO and is_oos_drop >= Decimal("8"):
        overfit_reasons.append(
            f"전반기({_fmt_pct(is_ret)}) 대비 후반기({_fmt_pct(oos_ret)}) 성과가 급격히 무너져 과최적화 위험이 높아요."
        )
    if outcomes and pass_ratio < Decimal("0.50"):
        overfit_reasons.append(
            f"±20% 파라미터 변형 {len(outcomes)}건 중 {passed_count}건만 통과해 설정값 민감도가 과도해요."
        )
    if full_mdd >= Decimal("25"):
        overfit_reasons.append(
            f"최대 낙폭(MDD)이 -{_q2(full_mdd)}%로 방어선(25%)을 초과했어요."
        )

    if not overfit_reasons:
        if full_res.metrics.total_fills < 2:
            caution_reasons.append(
                f"체결 표본이 {full_res.metrics.total_fills}건으로 적어 통계적 신뢰도가 낮아요."
            )
        if oos_ret < _ZERO or is_oos_drop >= Decimal("10"):
            caution_reasons.append(
                f"후반기(OOS) 수익률이 {_fmt_pct(oos_ret)}로 전반기({_fmt_pct(is_ret)})보다 약해졌어요."
            )
        if outcomes and pass_ratio < Decimal("0.75"):
            caution_reasons.append(
                f"±20% 민감도 테스트에서 {passed_count}/{len(outcomes)}건만 안정권을 유지했어요."
            )
        if full_mdd >= Decimal("15"):
            caution_reasons.append(f"최대 낙폭(MDD)이 -{_q2(full_mdd)}%로 다소 커요.")
        if full_ret < _ZERO:
            caution_reasons.append(f"전체 검증 기간 수익률이 {_fmt_pct(full_ret)}로 손실 구간이에요.")
        elif excess_ret < Decimal("-10"):
            caution_reasons.append(
                f"단순 보유({_fmt_pct(bench_ret)}) 대비 {_fmt_pct(excess_ret)} 뒤처졌어요."
            )

    grade: RobustnessGrade
    if overfit_reasons:
        grade = "overfit_risk"
    elif caution_reasons:
        grade = "caution"
    else:
        grade = "robust"

    # 7. Deterministic Korean diagnostic summary lines
    diagnostics: list[str] = []
    if data_source == "sample":
        diagnostics.append(
            "실시간 브로커 일봉을 불러올 수 없어 결정론적 샘플 일봉으로 모의 검증했어요."
        )
    diagnostics.extend(overfit_reasons)
    diagnostics.extend(caution_reasons)
    diagnostics.append(
        f"전반기(60%) {_fmt_pct(is_ret)} vs 후반기(40%) {_fmt_pct(oos_ret)} · 총 체결 {full_res.metrics.total_fills}건"
    )
    diagnostics.append(
        f"±20% 파라미터 민감도: {passed_count}/{len(outcomes)} 통과 ({_q2(pass_ratio * _HUNDRED)}%)"
    )
    diagnostics.append(
        f"단순 보유({_fmt_pct(bench_ret)}, MDD -{_q2(bench_mdd)}%) 대비 초과 수익 {_fmt_pct(excess_ret)}"
    )

    return RobustnessReport(
        spec_id=spec.id,
        symbol=spec.symbol,
        currency=currency,
        data_source=data_source,
        evaluated_bars=len(eval_slice),
        warmup_bars=warmup,
        grade=grade,
        full_return_pct=full_ret,
        full_max_drawdown_pct=full_mdd,
        full_total_fills=full_res.metrics.total_fills,
        full_closed_trades=full_res.metrics.closed_trades,
        full_win_rate_pct=full_res.metrics.win_rate_pct,
        in_sample_return_pct=is_ret,
        in_sample_max_drawdown_pct=is_mdd,
        in_sample_fills=is_res.metrics.total_fills,
        out_of_sample_return_pct=oos_ret,
        out_of_sample_max_drawdown_pct=oos_mdd,
        out_of_sample_fills=oos_res.metrics.total_fills,
        benchmark_return_pct=bench_ret,
        benchmark_max_drawdown_pct=bench_mdd,
        excess_return_vs_benchmark_pct=excess_ret,
        perturbation_outcomes=tuple(outcomes),
        perturbation_pass_ratio=pass_ratio,
        diagnostics_ko=tuple(diagnostics),
        suggested_refinements=_build_suggested_refinements(
            spec,
            full_mdd=full_mdd,
            oos_return=oos_ret,
            full_fills=full_res.metrics.total_fills,
        ),
        evaluated_at_utc=now_utc,
    )
