"""Pure deterministic graduation gate evaluation for Shadow Arena (G.6, G.8)."""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

from app.shadow.models import GateCheckResult, GraduationEvaluation, GraduationGatePolicy

ZERO = Decimal("0")
HUNDRED = Decimal("100")
QUANT_4 = Decimal("0.0001")


def _q4(value: Decimal) -> Decimal:
    return value.quantize(QUANT_4, rounding=ROUND_HALF_UP)


def _fmt_pct(ratio: Decimal) -> str:
    pct = _q4(ratio * HUNDRED)
    return f"{pct:+.2f}%" if pct != ZERO else "0.00%"


def evaluate_graduation_gates(
    *,
    policy: GraduationGatePolicy,
    trading_days_observed: int,
    max_drawdown_pct: Decimal,
    closed_trades: int,
    net_return_pct: Decimal,
    version_intact: bool,
    halt_count: int,
    benchmark_return_pct: Decimal | None = None,
) -> GraduationEvaluation:
    """Evaluate all 5 required graduation gates plus advisory benchmark alpha.

    All percentage inputs (`max_drawdown_pct`, `net_return_pct`, `benchmark_return_pct`)
    are exact Decimal ratios (e.g. Decimal("0.10") represents 10%).
    """
    days_passed = trading_days_observed >= policy.min_trading_days
    mdd_passed = max_drawdown_pct <= policy.max_drawdown_pct
    trades_passed = closed_trades >= policy.min_closed_trades
    return_passed = net_return_pct > policy.min_net_return_pct
    integrity_passed = version_intact and halt_count == 0

    benchmark_alpha: Decimal | None = None
    if benchmark_return_pct is not None:
        benchmark_alpha = _q4(net_return_pct - benchmark_return_pct)
    alpha_passed = benchmark_alpha is not None and benchmark_alpha > ZERO

    integrity_detail = (
        "전략 규칙 유지 및 무오류 가동"
        if integrity_passed
        else (
            "등록 이후 전략 규칙이 수정되어 승격이 잠겼습니다"
            if not version_intact
            else f"실행 오류(halt) {halt_count}회 발생"
        )
    )

    checks = (
        GateCheckResult(
            gate_id="min_trading_days",
            label_ko="최소 실전 관측 거래일",
            required=True,
            passed=days_passed,
            observed=Decimal(trading_days_observed),
            threshold=Decimal(policy.min_trading_days),
            detail=f"{trading_days_observed} / {policy.min_trading_days} 거래일",
        ),
        GateCheckResult(
            gate_id="max_drawdown",
            label_ko="최대 낙폭 (MDD) 한도",
            required=True,
            passed=mdd_passed,
            observed=_q4(max_drawdown_pct),
            threshold=_q4(policy.max_drawdown_pct),
            detail=f"최대 낙폭 {_q4(max_drawdown_pct * HUNDRED):.2f}% (한도 {_q4(policy.max_drawdown_pct * HUNDRED):.2f}% 이하)",
        ),
        GateCheckResult(
            gate_id="min_closed_trades",
            label_ko="최소 완결 거래 수",
            required=True,
            passed=trades_passed,
            observed=Decimal(closed_trades),
            threshold=Decimal(policy.min_closed_trades),
            detail=f"{closed_trades} / {policy.min_closed_trades}회 완결",
        ),
        GateCheckResult(
            gate_id="positive_net_return",
            label_ko="수수료·세금 반영 순수익률",
            required=True,
            passed=return_passed,
            observed=_q4(net_return_pct),
            threshold=_q4(policy.min_net_return_pct),
            detail=f"순수익률 {_fmt_pct(net_return_pct)} (기준 {_fmt_pct(policy.min_net_return_pct)} 초과)",
        ),
        GateCheckResult(
            gate_id="version_integrity",
            label_ko="전략 무결성 및 무오류 가동",
            required=True,
            passed=integrity_passed,
            observed=Decimal(halt_count),
            threshold=ZERO,
            detail=integrity_detail,
        ),
        GateCheckResult(
            gate_id="beat_benchmark",
            label_ko="단순보유 대비 초과수익 (알파)",
            required=policy.require_beat_benchmark,
            passed=alpha_passed,
            observed=benchmark_alpha,
            threshold=ZERO,
            detail=(
                f"알파 {_fmt_pct(benchmark_alpha)}"
                if benchmark_alpha is not None
                else "벤치마크 기준선 계산 대기 중"
            ),
        ),
    )

    required_checks = [check for check in checks if check.required]
    required_passed = sum(1 for check in required_checks if check.passed)
    blocking = tuple(check.gate_id for check in required_checks if not check.passed)

    return GraduationEvaluation(
        eligible=len(blocking) == 0,
        required_passed_count=required_passed,
        required_total_count=len(required_checks),
        trading_days_observed=trading_days_observed,
        min_trading_days=policy.min_trading_days,
        checks=checks,
        blocking_reasons=blocking,
        benchmark_alpha_pct=benchmark_alpha,
    )
