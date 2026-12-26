"""Wire types for quant analysis. Every number is Decimal and every gap carries a reason (G.6)."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, PlainSerializer, model_validator

from app.domain.models import Currency, OrderSide
from app.quant.cutoffs import SAMPLE_PASS, SAMPLE_WEAK, SampleBar

MIN_RETURNS = 60
MAX_PLANE_SIDE = 15

# A small product of two Decimals prints as "9.5E-7", which readers of decimal text do not accept.
_PlainText = PlainSerializer(lambda value: format(value, "f"), return_type=str, when_used="json")

# strict: Pydantic would otherwise turn a float into a Decimal silently and bypass to_stat().
Exact = Annotated[Decimal, Field(strict=True, allow_inf_nan=False), _PlainText]
NonNegative = Annotated[Decimal, Field(strict=True, allow_inf_nan=False, ge=Decimal("0"))]
Positive = Annotated[Decimal, Field(strict=True, allow_inf_nan=False, gt=Decimal("0"))]


class Reason(StrEnum):
    """Why a statistic is missing or a verdict is limited."""

    TOO_FEW_RETURNS = "too_few_returns"
    NON_POSITIVE_VALUE = "non_positive_value"
    ZERO_VARIANCE = "zero_variance"
    NO_DOWNSIDE = "no_downside"
    NO_DRAWDOWN = "no_drawdown"
    NO_BENCHMARK = "no_benchmark"
    NO_FILLS = "no_fills"
    NO_CLOSED_TRADES = "no_closed_trades"
    NO_WINNING_TRADES = "no_winning_trades"
    NO_LOSING_TRADES = "no_losing_trades"
    NOT_FINITE = "not_finite"
    NON_POSITIVE_BASE = "non_positive_base"
    ABOVE_TESTED_RANGE = "above_tested_range"
    BELOW_TESTED_RANGE = "below_tested_range"
    TOO_FEW_TRADES = "too_few_trades"
    SHORT_HISTORY = "short_history"
    TOO_FEW_TRIALS = "too_few_trials"
    TOO_FEW_PLACEMENTS = "too_few_placements"
    TOO_FEW_NEIGHBOURS = "too_few_neighbours"
    DEGENERATE_BASELINE = "degenerate_baseline"
    NO_HOLDING_RUNS = "no_holding_runs"
    NO_FOLDS = "no_folds"
    NO_ELIGIBLE_CELL = "no_eligible_cell"
    # No test can say yet whether this kind of strategy was lucky.
    LUCK_UNTESTED = "luck_untested"
    # The strategy ended with no more than it started with.
    NO_PROFIT = "no_profit"
    # More members of the universe beat the market than a choice without hindsight would hold.
    HINDSIGHT_UNIVERSE = "hindsight_universe"


class Verdict(StrEnum):
    PASS = "pass"
    WEAK = "weak"
    FAIL = "fail"
    NOT_ENOUGH_DATA = "not_enough_data"


class QuantModel(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


# --- Inputs -----------------------------------------------------------------


class DatedValue(QuantModel):
    """One value per session: a benchmark close, a symbol close, or an equity level."""

    day: date
    value: NonNegative


class EquityPoint(DatedValue):
    """End-of-session equity in one currency, with the cash part of it."""

    cash: Exact


class TradeFill(QuantModel):
    """One execution. `costs` is commission plus tax; slippage is already inside `price`."""

    day: date
    symbol: str = Field(min_length=1)
    side: OrderSide
    quantity: Positive
    price: Positive
    costs: NonNegative = Decimal("0")


class SessionPrices(QuantModel):
    """Where one session began and ended for the traded symbol."""

    day: date
    open: Positive
    close: Positive


class TradeProfit(QuantModel):
    """What one flat-to-flat position earned after costs. `closed` is None while it is held."""

    symbol: str
    opened: date
    closed: date | None
    pnl: Exact


class Sample(QuantModel):
    """How much evidence a trust test rests on. Both days are inclusive."""

    closed_trades: int = Field(ge=0)
    first_day: date
    last_day: date

    def spans(self, years: int) -> bool:
        return self.last_day + timedelta(days=1) >= add_years(self.first_day, years)

    def reaches(self, bar: SampleBar) -> bool:
        return self.closed_trades >= bar.closed_trades and self.spans(bar.years)

    def grade(self) -> Verdict:
        if self.reaches(SAMPLE_PASS):
            return Verdict.PASS
        return Verdict.WEAK if any(map(self.reaches, SAMPLE_WEAK)) else Verdict.FAIL

    def shortfalls(self) -> tuple[Reason, ...]:
        """What is missing for the lowest bar this record is long enough for. Empty unless it fails."""
        if self.grade() is not Verdict.FAIL:
            return ()
        found: list[Reason] = []
        shortest = min(SAMPLE_WEAK, key=lambda bar: bar.years)
        within = [bar.closed_trades for bar in SAMPLE_WEAK if self.spans(bar.years)]
        if self.closed_trades < min(within, default=shortest.closed_trades):
            found.append(Reason.TOO_FEW_TRADES)
        if not within:
            found.append(Reason.SHORT_HISTORY)
        return tuple(found)


def add_years(day: date, years: int) -> date:
    """Same calendar day `years` later; 29 February becomes 1 March in a common year."""
    try:
        return day.replace(year=day.year + years)
    except ValueError:
        return date(day.year + years, 3, 1)


class PlaneCell(QuantModel):
    """One backtest on a two-parameter grid. `sharpe` is None when it was undefined."""

    row: int = Field(ge=0, lt=MAX_PLANE_SIDE)
    column: int = Field(ge=0, lt=MAX_PLANE_SIDE)
    sharpe: Exact | None


class CostLevel(QuantModel):
    """Engine result with commission and slippage scaled by `multiple`."""

    multiple: Positive
    strategy_return: Exact
    benchmark_return: Exact


class Sleeve(QuantModel):
    """One member of a portfolio: a saved run or a symbol."""

    name: str = Field(min_length=1)
    currency: Currency
    weight: Annotated[Decimal, Field(strict=True, gt=Decimal("0"), le=Decimal("1"))]
    values: tuple[DatedValue, ...]


# --- Outputs ----------------------------------------------------------------


class StatValue(QuantModel):
    """A statistic, or None with the reason it is undefined."""

    value: Exact | None
    low: Exact | None = None
    high: Exact | None = None
    sample: int = Field(ge=0)
    missing_reason: Reason | None = None

    @model_validator(mode="after")
    def _explained(self) -> Self:
        if (self.value is None) != (self.missing_reason is not None):
            raise ValueError("a missing value needs a reason and a present value has none")
        return self


class SeriesPoint(QuantModel):
    day: date
    value: Exact | None
    missing_reason: Reason | None = None

    @model_validator(mode="after")
    def _explained(self) -> Self:
        if (self.value is None) != (self.missing_reason is not None):
            raise ValueError("a missing value needs a reason and a present value has none")
        return self


class MonthlyReturn(QuantModel):
    """Month-end over previous month-end. The first and last months may be partial."""

    year: int
    month: int = Field(ge=1, le=12)
    value: Exact | None
    missing_reason: Reason | None = None


class DrawdownReport(QuantModel):
    """Underwater curve (zero or negative) and its deepest episode (`max_drawdown` is positive)."""

    curve: tuple[SeriesPoint, ...]
    max_drawdown: StatValue
    peak_day: date | None
    trough_day: date | None
    recovered_day: date | None
    longest_underwater_sessions: int


class PerformanceStats(QuantModel):
    first_day: date
    last_day: date
    periods_per_year: int
    risk_free_annual: Exact
    total_return: StatValue
    cagr: StatValue
    volatility: StatValue
    sharpe: StatValue
    sortino: StatValue
    max_drawdown: StatValue
    calmar: StatValue
    beta: StatValue
    alpha: StatValue
    exposure: StatValue
    turnover: StatValue
    skewness: StatValue
    kurtosis: StatValue


class ClosedTrade(QuantModel):
    """One symbol from flat to flat. Partial exits stay inside the same trade."""

    symbol: str
    opened: date
    closed: date
    bought_amount: Exact
    sold_amount: Exact
    costs: Exact
    pnl: Exact
    return_rate: Exact | None


class TradeDistribution(QuantModel):
    trades: tuple[ClosedTrade, ...]
    open_trades: int
    win_rate: StatValue
    average_win: StatValue
    average_loss: StatValue
    payoff_ratio: StatValue
    profit_factor: StatValue
    mean_return: StatValue
    percentile_5: StatValue
    percentile_25: StatValue
    median_return: StatValue
    percentile_75: StatValue
    percentile_95: StatValue
    average_holding_days: StatValue


class TrustTest(QuantModel):
    """Shared verdict fields. A pass without enough evidence cannot be constructed."""

    verdict: Verdict
    reasons: tuple[Reason, ...]
    evidence: Sample

    @model_validator(mode="after")
    def _evidence_backs_pass(self) -> Self:
        if self.verdict is Verdict.PASS and (self.reasons or self.evidence.shortfalls()):
            raise ValueError("a pass needs enough evidence and no open reason")
        if self.verdict is Verdict.NOT_ENOUGH_DATA and not self.reasons:
            raise ValueError("not_enough_data needs a reason")
        return self


class HistogramBin(QuantModel):
    """How many outcomes fell from `low` up to `high`. Bins touch and have equal width."""

    low: Exact
    high: Exact
    count: int = Field(ge=0)


class RandomEntryResult(TrustTest):
    kind: Literal["random_entry"] = "random_entry"
    p_value: StatValue
    strategy_return: StatValue
    random_median: StatValue
    random_low: StatValue
    random_high: StatValue
    # Total returns of the random runs. The scale also covers the strategy's own return.
    distribution: tuple[HistogramBin, ...]
    runs: int
    draws: int
    exhaustive: bool
    seed: int


class RandomPicksResult(TrustTest):
    """Random rankings of the same universe under the same rules.

    `strategy_return` is the account's. The random paths follow the same rules in fractional shares and
    settle at once. `modelled_return` is what the strategy makes that way: p compares it with them, and
    the returns shown here are all moved by the difference between the two.

    `hindsight` turns any graded verdict into a fail: the test compares a rank with its universe, and
    says nothing about how the universe was chosen.
    """

    kind: Literal["random_picks"] = "random_picks"
    p_value: StatValue
    strategy_return: StatValue
    modelled_return: StatValue
    random_median: StatValue
    random_low: StatValue
    random_high: StatValue
    distribution: tuple[HistogramBin, ...]
    periods: int
    draws: int
    exhaustive: bool
    seed: int
    # The broad fund that members are compared with, and how many of them beat it.
    market: str
    members: int
    members_ahead: int
    hindsight: bool


class ConcentrationResult(TrustTest):
    """Shares are of the net profit, and returns are of the starting money. Not compounded."""

    kind: Literal["concentration"] = "concentration"
    trades: int
    net_profit: Exact
    best_trade: TradeProfit | None
    best_trade_share: StatValue
    return_without_best_trade: StatValue
    # The fewest best trades that together made the whole net profit. 0 without a profit.
    trades_behind_profit: int
    best_days: int
    best_days_share: StatValue
    return_without_best_days: StatValue


class BootstrapResult(TrustTest):
    """`value` is the median path; `low` and `high` are the 5th and 95th percentiles."""

    kind: Literal["bootstrap"] = "bootstrap"
    cagr: StatValue
    max_drawdown: StatValue
    losing_share: StatValue
    # CAGR of the reshuffled histories.
    distribution: tuple[HistogramBin, ...]
    block: int
    draws: int
    seed: int


class WalkForwardFold(QuantModel):
    """Train on [train_start, test_start) and trade the winner on [test_start, test_end)."""

    train_start: date
    test_start: date
    test_end: date


class WalkForwardChoice(QuantModel):
    fold: WalkForwardFold
    cell_id: str | None
    train_sharpe: StatValue


class WalkForwardResult(TrustTest):
    kind: Literal["walk_forward"] = "walk_forward"
    choices: tuple[WalkForwardChoice, ...]
    test_curve: tuple[SeriesPoint, ...]
    train_sharpe: StatValue
    test_sharpe: StatValue
    efficiency: StatValue


class ParameterPlaneResult(TrustTest):
    kind: Literal["parameter_plane"] = "parameter_plane"
    chosen_sharpe: StatValue
    neighbour_median: StatValue
    neighbour_ratio: StatValue
    chosen_on_edge: bool


class CostStressResult(TrustTest):
    """`break_even_multiple` is where the return reaches zero, the other where the benchmark wins."""

    kind: Literal["cost_stress"] = "cost_stress"
    break_even_multiple: StatValue
    benchmark_break_even_multiple: StatValue
    returns: tuple[StatValue, ...]
    excess_returns: tuple[StatValue, ...]
    multiples: tuple[Exact, ...]


class SharpeShape(QuantModel):
    """What the deflated Sharpe test needs from a curve. `sharpe` is per period; raw kurtosis."""

    sharpe: StatValue
    skewness: StatValue
    kurtosis: StatValue


class DeflatedSharpeResult(TrustTest):
    """All Sharpe values here are per period, not annualised."""

    kind: Literal["deflated_sharpe"] = "deflated_sharpe"
    sharpe: StatValue
    probabilistic: StatValue
    threshold: StatValue
    deflated: StatValue
    trials: int


class CorrelationCell(QuantModel):
    first: str
    second: str
    correlation: StatValue


class RiskShare(QuantModel):
    name: str
    weight: Exact
    share: StatValue


class PortfolioReport(QuantModel):
    """Daily rebalanced to the given weights; unallocated weight is cash earning nothing."""

    basis: Literal["before_rebalancing_costs"] = "before_rebalancing_costs"
    currency: Currency
    sample: int
    correlations: tuple[CorrelationCell, ...]
    risk_shares: tuple[RiskShare, ...]
    curve: tuple[SeriesPoint, ...]
    total_return: StatValue
    cagr: StatValue
    volatility: StatValue
    sharpe: StatValue
    max_drawdown: StatValue
