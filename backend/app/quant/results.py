"""What the quant API returns, and the verdict rules that read it (cut-offs: cutoffs.py)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import Field

from app.db.bar_history import PriceBasis
from app.domain.models import Currency, OrderSide, Symbol
from app.quant.cutoffs import (
    MAX_WEAK_CHECKS,
    SAFER_DRAWDOWN_SHARE,
    SAFER_SHARPE_MULTIPLE,
    UNSEEN_SHARPE_SHARE,
)
from app.quant.models import (
    BootstrapResult,
    ConcentrationResult,
    CostStressResult,
    DeflatedSharpeResult,
    Exact,
    MonthlyReturn,
    ParameterPlaneResult,
    PerformanceStats,
    QuantModel,
    RandomEntryResult,
    RandomPicksResult,
    Reason,
    Sample,
    SharpeShape,
    StatValue,
    TradeDistribution,
    TrustTest,
    WalkForwardResult,
)

# --- Assumptions ------------------------------------------------------------


class Caveat(StrEnum):
    # The symbols were chosen today, so failed companies are missing.
    SURVIVORSHIP = "survivorship"
    # KR prices leave dividends out, so returns are too low by the dividend yield.
    DIVIDENDS_MISSING = "dividends_missing"
    ZERO_COST = "zero_cost"
    # Older prices exist at the broker but are not stored yet.
    HISTORY_INCOMPLETE = "history_incomplete"
    DATA_OUTDATED = "data_outdated"
    # The AI node is replaced by its deterministic backtest behaviour.
    AI_NOT_TESTED = "ai_not_tested"


class SymbolData(QuantModel):
    """The stored bars a run read for one symbol."""

    symbol: Symbol
    basis: PriceBasis
    basis_revision: int
    first_day: date
    last_day: date
    bar_count: int
    listed_since: date | None
    fetched_at_utc: datetime


class Assumptions(QuantModel):
    """Everything the numbers depend on. Shown next to every result."""

    first_day: date
    last_day: date
    sessions: int
    currency: Currency
    initial_cash: Exact
    commission_rate: Exact
    slippage_rate: Exact
    # None: the statutory rate of each sale's date.
    sell_tax_rate: Exact | None
    fill_timing: Literal["next_open", "same_close"]
    risk_free_annual: Exact
    seed: int
    symbols: tuple[SymbolData, ...]
    bars_hash: str
    engine_version: int


# --- Checks and verdict -----------------------------------------------------


class CheckName(StrEnum):
    SAMPLE = "sample"
    LUCK = "luck"
    CONCENTRATION = "concentration"
    HOLDING = "holding"
    UNSEEN = "unseen"
    COSTS = "costs"
    RESHUFFLE = "reshuffle"
    SENSITIVITY = "sensitivity"
    ATTEMPTS = "attempts"


class CheckStatus(StrEnum):
    PASS = "pass"
    WEAK = "weak"
    FAIL = "fail"
    NOT_APPLICABLE = "not_applicable"
    NOT_ENOUGH_DATA = "not_enough_data"
    NOT_RUN = "not_run"
    RUNNING = "running"


class Overall(StrEnum):
    PAPER_READY = "paper_ready"
    # Keeps fixed weights. There is no timing or choice to test, so it is described, not passed.
    HOLDING_PLAN = "holding_plan"
    REVIEW = "review"
    NOT_ENOUGH_EVIDENCE = "not_enough_evidence"
    CHECKING = "checking"


class Check(QuantModel):
    """One row of the verdict. `numbers` holds the values its sentence quotes."""

    name: CheckName
    status: CheckStatus
    # Translation key, for example `luck.fail`.
    code: str
    reasons: tuple[Reason, ...]
    numbers: dict[str, Exact]


def make_check(
    name: CheckName,
    status: CheckStatus,
    reasons: tuple[Reason, ...] = (),
    numbers: Mapping[str, Decimal] | None = None,
) -> Check:
    return Check(
        name=name,
        status=status,
        code=f"{name.value}.{status.value}",
        reasons=reasons,
        numbers=dict(numbers or {}),
    )


# These run by themselves with every validation; the others are asked for or need attempts.
REQUIRED_CHECKS = (
    CheckName.SAMPLE,
    CheckName.LUCK,
    CheckName.CONCENTRATION,
    CheckName.HOLDING,
    CheckName.UNSEEN,
    CheckName.COSTS,
    CheckName.RESHUFFLE,
)

# `paper_ready` needs these to pass. A weak answer is not enough.
DECISIVE_CHECKS = (CheckName.LUCK, CheckName.CONCENTRATION)


def decide(checks: Sequence[Check]) -> Overall:
    status = {check.name: check.status for check in checks}
    if any(status.get(name, CheckStatus.RUNNING) is CheckStatus.RUNNING for name in REQUIRED_CHECKS):
        return Overall.CHECKING
    if status[CheckName.LUCK] is CheckStatus.NOT_APPLICABLE:
        return Overall.HOLDING_PLAN
    if status[CheckName.SAMPLE] is CheckStatus.FAIL:
        return Overall.NOT_ENOUGH_EVIDENCE
    found = list(status.values())
    if CheckStatus.FAIL in found or found.count(CheckStatus.WEAK) > MAX_WEAK_CHECKS:
        return Overall.REVIEW
    # Being better than luck is the question of the whole verdict, and one lucky trade can answer it.
    decisive = [status[name] for name in DECISIVE_CHECKS]
    if CheckStatus.WEAK in decisive:
        return Overall.REVIEW
    # A test that could not be graded is a gap in the evidence, not a pass.
    if CheckStatus.NOT_ENOUGH_DATA in found or set(decisive) != {CheckStatus.PASS}:
        return Overall.NOT_ENOUGH_EVIDENCE
    return Overall.PAPER_READY


def _numbers(**values: StatValue | Decimal | int) -> dict[str, Decimal]:
    found = {
        name: value.value if isinstance(value, StatValue) else Decimal(value)
        for name, value in values.items()
    }
    return {name: value for name, value in found.items() if value is not None}


def sample_check(sample: Sample) -> Check:
    return make_check(
        CheckName.SAMPLE,
        CheckStatus(sample.grade().value),
        sample.shortfalls(),
        _numbers(
            closed_trades=sample.closed_trades, days=(sample.last_day - sample.first_day).days + 1
        ),
    )


def tested(name: CheckName, test: TrustTest, **values: StatValue | Decimal | int) -> Check:
    return make_check(name, CheckStatus(test.verdict.value), test.reasons, _numbers(**values))


def luck_check(
    test: RandomEntryResult | RandomPicksResult | None, *, fixed_weights: bool
) -> Check:
    """Only a plan of fixed weights has no luck to test. Any other gap keeps it from passing."""
    if fixed_weights:
        return make_check(CheckName.LUCK, CheckStatus.NOT_APPLICABLE)
    if test is None:
        return make_check(CheckName.LUCK, CheckStatus.NOT_ENOUGH_DATA, (Reason.LUCK_UNTESTED,))
    universe = (
        {"members": test.members, "members_ahead": test.members_ahead}
        if isinstance(test, RandomPicksResult)
        else {}
    )
    return tested(CheckName.LUCK, test, p_value=test.p_value, draws=test.draws, **universe)


def concentration_check(test: ConcentrationResult, *, fixed_weights: bool) -> Check:
    """A portfolio of fixed weights never goes flat, so it has no trades to compare."""
    if fixed_weights:
        return make_check(CheckName.CONCENTRATION, CheckStatus.NOT_APPLICABLE)
    return tested(
        CheckName.CONCENTRATION,
        test,
        trades=test.trades,
        net_profit=test.net_profit,
        best_trade_share=test.best_trade_share,
        return_without_best_trade=test.return_without_best_trade,
        trades_behind_profit=test.trades_behind_profit,
        best_days=test.best_days,
        best_days_share=test.best_days_share,
        return_without_best_days=test.return_without_best_days,
    )


def unseen_check(seen: StatValue, unseen: StatValue, sample: Sample) -> Check:
    """A flat unseen period has no Sharpe ratio. It also shows no profit, so it fails.

    A strategy that earned nothing while it was seen has nothing to keep, so it cannot pass.
    """
    numbers = _numbers(seen_sharpe=seen, unseen_sharpe=unseen)
    if shortfalls := sample.shortfalls():
        return make_check(CheckName.UNSEEN, CheckStatus.NOT_ENOUGH_DATA, shortfalls, numbers)
    if unseen.value is None or unseen.value <= 0:
        reasons = (unseen.missing_reason,) if unseen.missing_reason is not None else ()
        return make_check(CheckName.UNSEEN, CheckStatus.FAIL, reasons, numbers)
    kept = (
        seen.value is not None
        and seen.value > 0
        and unseen.value >= seen.value * UNSEEN_SHARPE_SHARE
    )
    return make_check(
        CheckName.UNSEEN, CheckStatus.PASS if kept else CheckStatus.WEAK, (), numbers
    )


def holding_check(
    full: tuple[PerformanceStats, PerformanceStats],
    unseen: tuple[PerformanceStats, PerformanceStats],
    exposure: Decimal,
    sample: Sample,
) -> Check:
    """Each pair is the strategy and its market held at `exposure`. The worse period counts."""
    numbers = _numbers(
        exposure=round(exposure, 4),
        **_against("", *full),
        **_against("unseen_", *unseen),
    )
    if shortfalls := sample.shortfalls():
        return make_check(CheckName.HOLDING, CheckStatus.NOT_ENOUGH_DATA, shortfalls, numbers)
    grades = {_grade_against(*full), _grade_against(*unseen)}
    worst = next(
        status for status in (CheckStatus.FAIL, CheckStatus.WEAK, CheckStatus.PASS) if status in grades
    )
    return make_check(CheckName.HOLDING, worst, (), numbers)


def _against(prefix: str, own: PerformanceStats, held: PerformanceStats) -> dict[str, StatValue]:
    return {
        f"{prefix}cagr": own.cagr,
        f"{prefix}held_cagr": held.cagr,
        f"{prefix}sharpe": own.sharpe,
        f"{prefix}held_sharpe": held.sharpe,
        f"{prefix}max_drawdown": own.max_drawdown,
        f"{prefix}held_max_drawdown": held.max_drawdown,
    }


def _grade_against(own: PerformanceStats, held: PerformanceStats) -> CheckStatus:
    """A pass earns more, clearly more per unit of risk, and does not fall clearly deeper.

    One advantage alone is weak: earning more by taking more risk is what borrowing does too. A
    missing number never counts in the strategy's favour.
    """
    if own.cagr.value is None or held.cagr.value is None:
        return CheckStatus.FAIL
    more = own.cagr.value > held.cagr.value
    steadier = (
        own.sharpe.value is not None
        and held.sharpe.value is not None
        and own.sharpe.value > 0
        and own.sharpe.value >= held.sharpe.value * SAFER_SHARPE_MULTIPLE
    )
    shallower = (
        own.max_drawdown.value is not None
        and held.max_drawdown.value is not None
        and own.max_drawdown.value < held.max_drawdown.value
        and own.max_drawdown.value <= held.max_drawdown.value * SAFER_DRAWDOWN_SHARE
    )
    deeper = (
        own.max_drawdown.value is None
        or held.max_drawdown.value is None
        or own.max_drawdown.value * SAFER_DRAWDOWN_SHARE > held.max_drawdown.value
    )
    if more and steadier and not deeper:
        return CheckStatus.PASS
    return CheckStatus.WEAK if more or steadier or shallower else CheckStatus.FAIL


def attempts_check(test: DeflatedSharpeResult, previewed: int = 0) -> Check:
    """`previewed` counts the versions whose trades were shown without a return. They are no attempts."""
    if test.deflated.missing_reason is Reason.TOO_FEW_TRIALS:
        numbers = _numbers(attempts=test.trials, previewed=previewed)
        return make_check(CheckName.ATTEMPTS, CheckStatus.NOT_APPLICABLE, (), numbers)
    return tested(
        CheckName.ATTEMPTS, test, attempts=test.trials, previewed=previewed, probability=test.deflated
    )


# --- Job results ------------------------------------------------------------


class PeriodStats(QuantModel):
    """The strategy in one part of the history."""

    first_day: date
    last_day: date
    total_return: StatValue
    cagr: StatValue
    sharpe: StatValue
    max_drawdown: StatValue
    closed_trades: int


class BenchmarkStats(QuantModel):
    """What the same days gave without the strategy, after the same buying costs.

    `matched_exposure` holds the benchmark at the strategy's average invested share every day.
    """

    kind: Literal["buy_and_hold", "matched_exposure"]
    exposure: Exact
    total_return: StatValue
    cagr: StatValue
    sharpe: StatValue
    max_drawdown: StatValue
    # Strategy CAGR minus this one.
    excess_cagr: StatValue


class RejectionCount(QuantModel):
    reason: str
    count: int


class Headline(QuantModel):
    cagr: StatValue
    excess_cagr: StatValue
    max_drawdown: StatValue
    probability_above_zero: StatValue
    closed_trades: int
    # A fixed-weight portfolio never goes flat, so its evidence is the sells that rebalanced it.
    trade_unit: Literal["round_trip", "rebalance_sell"]
    rejected_orders: int


class HoldingPlan(QuantModel):
    """What keeping fixed weights cost and risked."""

    rebalances: int
    # Commission, tax and slippage in the strategy's currency, and per year as a share of equity.
    costs_paid: Exact
    yearly_cost_rate: StatValue
    volatility: StatValue
    max_drawdown: StatValue
    longest_underwater_sessions: int
    worst_12_months: StatValue


class CurveSeries(QuantModel):
    """Parallel lists, one entry per session. Money is in the strategy's currency."""

    days: tuple[date, ...]
    strategy: tuple[Exact, ...]
    drawdown: tuple[Exact | None, ...]
    buy_and_hold: tuple[Exact, ...]
    matched_exposure: tuple[Exact, ...]


class ValidationSummary(QuantModel):
    """The part of a validation that is kept with the strategy revision."""

    headline: Headline
    seen: PeriodStats
    unseen: PeriodStats
    benchmarks: tuple[BenchmarkStats, ...]
    checks: tuple[Check, ...]
    # 5th to 95th percentile of reshuffled history: what a paper run may look like.
    expected_cagr: StatValue
    expected_max_drawdown: StatValue
    assumptions: Assumptions
    warnings: tuple[Caveat, ...]
    # Only for a strategy that keeps fixed weights.
    holding_plan: HoldingPlan | None
    evidence: Sample
    sharpe_shape: SharpeShape
    tunable: bool


class ValidationResult(QuantModel):
    kind: Literal["validation"] = "validation"
    summary: ValidationSummary
    performance: PerformanceStats
    monthly: tuple[MonthlyReturn, ...]
    trades: TradeDistribution
    rejections: tuple[RejectionCount, ...]
    curve: CurveSeries
    # Of the two luck tests, the one that fits the strategy, if any.
    random_entry: RandomEntryResult | None
    random_picks: RandomPicksResult | None
    # None for a strategy that keeps fixed weights, and in results of an older engine version.
    concentration: ConcentrationResult | None = None
    bootstrap: BootstrapResult
    cost_stress: CostStressResult


class AxisValues(QuantModel):
    node_id: str
    field: str
    values: tuple[Exact, ...]


class CellResult(QuantModel):
    """`row` indexes the first axis and `column` the second, which a single axis leaves at 0."""

    row: int
    column: int
    sharpe: StatValue
    cagr: StatValue
    max_drawdown: StatValue
    closed_trades: int


class ParameterPlaneJobResult(QuantModel):
    kind: Literal["parameter_plane"] = "parameter_plane"
    axes: tuple[AxisValues, ...]
    chosen: tuple[int, int]
    cells: tuple[CellResult, ...]
    test: ParameterPlaneResult
    check: Check
    assumptions: Assumptions


class WalkForwardJobResult(QuantModel):
    """Not part of the verdict. A choice's `cell_id` is `<row>-<column>` on the axes."""

    kind: Literal["walk_forward"] = "walk_forward"
    axes: tuple[AxisValues, ...]
    test: WalkForwardResult
    assumptions: Assumptions


QuantResult = Annotated[
    ValidationResult | ParameterPlaneJobResult | WalkForwardJobResult, Field(discriminator="kind")
]

JobState = Literal["queued", "running", "succeeded", "failed", "cancelled", "interrupted"]
JobKind = Literal["validation", "parameter_plane", "walk_forward"]


class QuantJob(QuantModel):
    job_id: str
    kind: JobKind
    # Run with other dates, capital, costs, fills, risk-free rate or seed than the default. It
    # never becomes the verdict, and it counts as an attempt.
    what_if: bool
    state: JobState
    workflow_id: str
    # None when the tested graph was not the saved one.
    revision: int | None
    done: int
    total: int
    eta_seconds: int | None
    input_hash: str
    seed: int
    created_at_utc: datetime
    updated_at_utc: datetime
    result: QuantResult | None
    error: str | None


# --- Strategy verdict -------------------------------------------------------


class StrategyVerdict(QuantModel):
    """The verdict of one strategy revision."""

    revision: int
    job_id: str
    tested_at_utc: datetime
    overall: Overall
    checks: tuple[Check, ...]
    summary: ValidationSummary
    # `used` when an earlier run had already shown the unseen period: another version, a what-if,
    # a map, a walk-forward, a backtest, or a preview of another version.
    unseen_period: Literal["fresh", "used"]
    # Other versions of the rule whose return over that period was shown. `attempts` counts them too.
    earlier_versions: int
    # Other versions that were only previewed: signals and trades without a return.
    previewed_versions: int


class ActiveJob(QuantModel):
    job_id: str
    kind: JobKind
    what_if: bool
    state: Literal["queued", "running"]
    done: int
    total: int


class RecentJob(QuantModel):
    job_id: str
    kind: JobKind
    state: JobState


class VerdictView(QuantModel):
    """`stale` keeps showing the last verdict, which belongs to `verdict.revision`."""

    workflow_id: str
    revision: int
    status: Literal["never_tested", "current", "stale"]
    overall: Overall | None
    verdict: StrategyVerdict | None
    active_jobs: tuple[ActiveJob, ...]
    # The newest job of each kind for the saved version, whatever became of it.
    recent_jobs: tuple[RecentJob, ...]


class VerdictListItem(QuantModel):
    workflow_id: str
    revision: int
    status: Literal["never_tested", "current", "stale"]
    overall: Overall | None
    headline: Headline | None
    tested_revision: int | None
    tested_at_utc: datetime | None


# --- Synchronous answers ----------------------------------------------------


class ConditionMatches(QuantModel):
    """How often one signal node was ready, matched, and pointed each way."""

    node_id: str
    node_type: str
    ready_days: int
    matched_days: int
    bullish_days: int
    bearish_days: int
    last_matched_day: date | None


class SignalChange(QuantModel):
    """A sizer's signal turned to this direction."""

    day: date
    symbol: Symbol
    node_id: str
    direction: Literal["bullish", "bearish", "neutral"]


class PreviewTrade(QuantModel):
    day: date
    symbol: Symbol
    side: OrderSide
    quantity: Exact
    price: Exact


class PreviewRejection(QuantModel):
    day: date
    symbol: Symbol
    side: OrderSide
    quantity: Exact
    reason: str


class PreviewResult(QuantModel):
    first_day: date
    last_day: date
    sessions: int
    symbols: tuple[SymbolData, ...]
    conditions: tuple[ConditionMatches, ...]
    signals: tuple[SignalChange, ...]
    trades: tuple[PreviewTrade, ...]
    rejections: tuple[PreviewRejection, ...]
    warnings: tuple[Caveat, ...]


class FormulaProblem(QuantModel):
    code: str
    position: int
    message: str


class FormulaCheckResult(QuantModel):
    """`warm_up` is the smallest lookback the price source may have."""

    ok: bool
    canonical: str | None
    warm_up: int | None
    uses_all_history: bool | None
    error: FormulaProblem | None


class TunableParameter(QuantModel):
    node_id: str
    field: str
    value: Exact
    suggested: tuple[Exact, ...]


class RankedSymbolView(QuantModel):
    symbol: Symbol
    rank: int | None
    score: Exact | None
    # In the order of config.factors.
    values: tuple[Exact, ...]
    percentiles: tuple[Exact, ...]
    # Weight a new portfolio would give it; None when it is not selected.
    target_weight: Exact | None
    excluded: Literal["no_bars", "short_history", "negative_momentum"] | None


class RankPreview(QuantModel):
    period_start: date
    # The session whose closes were ranked, or None when no symbol has bars.
    ranked_on: date | None
    symbols: tuple[RankedSymbolView, ...]
    warnings: tuple[Caveat, ...]
