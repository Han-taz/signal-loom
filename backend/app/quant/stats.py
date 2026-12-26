"""Performance statistics. Kernels take floats; to_stat() is the only way back to Decimal.

Kernels return None when a statistic is undefined. The public report functions turn that into a
StatValue with a reason and apply the 60-return minimum to every estimate.
"""

from __future__ import annotations

import math
import random
from collections.abc import Callable, Mapping, Sequence
from datetime import date
from decimal import Decimal
from statistics import fmean

from app.domain.models import OrderSide
from app.quant.models import (
    MIN_RETURNS,
    ClosedTrade,
    DatedValue,
    DrawdownReport,
    EquityPoint,
    MonthlyReturn,
    PerformanceStats,
    Reason,
    SeriesPoint,
    StatValue,
    TradeDistribution,
    TradeFill,
    TradeProfit,
)
from app.quant.returns import (
    ReturnSeries,
    common_returns,
    exposures,
    ratio_of,
    require_ordered,
    returns_of,
    underwater,
)

# Daily returns are ratios near 1, so rounding noise in their spread stays below this.
FLAT = 1e-12
INTERVAL_DRAWS = 1000


# --- Exit -------------------------------------------------------------------


def to_stat(x: float) -> Decimal | None:
    """Six significant digits in plain notation, or None for NaN and infinity."""
    if not math.isfinite(x):
        return None
    if x == 0:
        return Decimal("0")
    return Decimal(format(Decimal(f"{x:.6g}"), "f"))


def stat(x: float | None, sample: int, missing: Reason) -> StatValue:
    """Wrap a kernel result; `missing` explains a None."""
    if x is None:
        return StatValue(value=None, sample=sample, missing_reason=missing)
    value = to_stat(x)
    reason = Reason.NOT_FINITE if value is None else None
    return StatValue(value=value, sample=sample, missing_reason=reason)


def banded_stat(x: float, low: float, high: float, sample: int) -> StatValue:
    base = stat(x, sample, Reason.NOT_FINITE)
    return base.model_copy(update={"low": to_stat(low), "high": to_stat(high)})


def series_point(day: date, x: float | None, missing: Reason) -> SeriesPoint:
    wrapped = stat(x, 1, missing)
    return SeriesPoint(day=day, value=wrapped.value, missing_reason=wrapped.missing_reason)


# --- Kernels ----------------------------------------------------------------


def stdev(values: Sequence[float]) -> float | None:
    """Sample deviation (n - 1), or None when the values do not vary."""
    if len(values) < 2:
        return None
    mu = fmean(values)
    spread = math.sqrt(math.fsum((v - mu) ** 2 for v in values) / (len(values) - 1))
    return None if spread < FLAT else spread


def sharpe(values: Sequence[float], rf: float = 0.0) -> float | None:
    """Per-period Sharpe ratio. `rf` is a per-period rate."""
    spread = stdev(values)
    return None if spread is None else (fmean(values) - rf) / spread


def sortino(values: Sequence[float], rf: float = 0.0) -> float | None:
    """Per-period Sortino ratio with the downside averaged over all periods."""
    if not values:
        return None
    downside = math.sqrt(math.fsum(min(v - rf, 0.0) ** 2 for v in values) / len(values))
    return None if downside < FLAT else (fmean(values) - rf) / downside


def growth(values: Sequence[float]) -> float:
    """Log growth of one unit compounded through `values`."""
    return math.fsum(map(math.log1p, values))


def annual_growth(log_growth: float, periods: int, count: int) -> float | None:
    """CAGR from total log growth over `count` periods."""
    return None if count == 0 else rate_from(log_growth * periods / count)


def rate_from(log_growth: float) -> float:
    try:
        return math.expm1(log_growth)
    except OverflowError:
        return math.inf


def beta_alpha(
    values: Sequence[float], market: Sequence[float], rf: float = 0.0
) -> tuple[float, float] | None:
    """Regression slope on the benchmark and the per-period intercept over `rf`."""
    if stdev(market) is None:
        return None
    mu, mu_m = fmean(values), fmean(market)
    covariance = math.fsum((v - mu) * (m - mu_m) for v, m in zip(values, market, strict=True))
    beta = covariance / math.fsum((m - mu_m) ** 2 for m in market)
    return beta, (mu - rf) - beta * (mu_m - rf)


def moments(values: Sequence[float]) -> tuple[float, float] | None:
    """Population skewness and raw kurtosis (3 for a normal distribution)."""
    if stdev(values) is None:
        return None
    mu, n = fmean(values), len(values)
    m2 = math.fsum((v - mu) ** 2 for v in values) / n
    m3 = math.fsum((v - mu) ** 3 for v in values) / n
    m4 = math.fsum((v - mu) ** 4 for v in values) / n
    return m3 / m2**1.5, m4 / m2**2


def percentile(ordered: Sequence[float], q: float) -> float:
    """Linear interpolation between the two closest ranks of sorted values."""
    place = (len(ordered) - 1) * q
    below = math.floor(place)
    above = min(below + 1, len(ordered) - 1)
    return ordered[below] + (ordered[above] - ordered[below]) * (place - below)


def block_length(count: int) -> int:
    return min(count, max(5, round(math.cbrt(count))))


def resample(values: Sequence[float], block: int, draws: int, seed: int) -> list[list[float]]:
    """Circular block bootstrap paths, each as long as `values`. The seed fixes every path."""
    rng = random.Random(seed)
    count = len(values)
    doubled = [*values, *values]
    paths: list[list[float]] = []
    for _ in range(draws):
        path: list[float] = []
        while len(path) < count:
            start = rng.randrange(count)
            path += doubled[start : start + block]
        paths.append(path[:count])
    return paths


# --- Reports ----------------------------------------------------------------


def performance(
    points: Sequence[EquityPoint],
    *,
    periods_per_year: int,
    risk_free_annual: Decimal = Decimal("0"),
    benchmark: Sequence[DatedValue] | None = None,
    fills: Sequence[TradeFill] = (),
    seed: int = 0,
    intervals: bool = True,
) -> PerformanceStats:
    """Statistics of one curve in one currency, on sessions of one market, after warm-up.

    `intervals=False` leaves out the resampled Sharpe interval, which takes most of the time.

    The risk-free rate is spread evenly: `risk_free_annual / periods_per_year` per session.
    Beta and alpha use the days the curve and the benchmark share.
    """
    require_ordered(points)
    rf = float(risk_free_annual) / periods_per_year
    root = math.sqrt(periods_per_year)
    outcome = returns_of(points)
    values = () if isinstance(outcome, Reason) else outcome.values
    count = len(points) - 1
    # When returns do not exist at all, that reason wins over every kernel's own.
    blocked = outcome if isinstance(outcome, Reason) else None
    short = blocked or (Reason.TOO_FEW_RETURNS if count < MIN_RETURNS else None)

    def estimate(kernel: Callable[[], float | None], missing: Reason) -> StatValue:
        if short is not None:
            return stat(None, count, short)
        return stat(kernel(), count, missing)

    def scaled(x: float | None, factor: float) -> float | None:
        return None if x is None else x * factor

    drawdown = drawdown_report(points).max_drawdown
    deepest = _deepest(points)
    log_growth = growth(values)
    cagr = annual_growth(log_growth, periods_per_year, count)
    shape = moments(values)
    invested = exposures(points)
    calmar = None if cagr is None or not deepest else cagr / deepest

    sharpe_stat = estimate(lambda: scaled(sharpe(values, rf), root), Reason.ZERO_VARIANCE)
    if intervals and sharpe_stat.value is not None:
        sharpe_stat = _with_interval(sharpe_stat, values, rf, root, seed)

    beta, alpha = _market_stats(points, benchmark, rf, periods_per_year)
    return PerformanceStats(
        first_day=points[0].day,
        last_day=points[-1].day,
        periods_per_year=periods_per_year,
        risk_free_annual=risk_free_annual,
        total_return=stat(
            rate_from(log_growth) if count and blocked is None else None,
            count,
            blocked or Reason.TOO_FEW_RETURNS,
        ),
        cagr=estimate(lambda: cagr, Reason.TOO_FEW_RETURNS),
        volatility=estimate(lambda: scaled(stdev(values) or 0.0, root), Reason.ZERO_VARIANCE),
        sharpe=sharpe_stat,
        sortino=estimate(lambda: scaled(sortino(values, rf), root), Reason.NO_DOWNSIDE),
        max_drawdown=drawdown,
        calmar=estimate(lambda: calmar, Reason.NO_DRAWDOWN),
        beta=beta,
        alpha=alpha,
        exposure=stat(
            None if isinstance(invested, Reason) else fmean(invested),
            len(points),
            Reason.NON_POSITIVE_VALUE,
        ),
        turnover=(
            estimate(lambda: _turnover(points, fills, periods_per_year), Reason.NO_FILLS)
            if fills
            else stat(None, count, Reason.NO_FILLS)
        ),
        skewness=estimate(lambda: shape[0] if shape else None, Reason.ZERO_VARIANCE),
        kurtosis=estimate(lambda: shape[1] if shape else None, Reason.ZERO_VARIANCE),
    )


def period_sharpe(levels: Sequence[DatedValue], rf_per_period: Decimal = Decimal("0")) -> StatValue:
    """Unannualised Sharpe, the form the trial log and the deflated Sharpe test need."""
    outcome = returns_of(levels)
    if isinstance(outcome, Reason):
        return stat(None, len(levels) - 1, outcome)
    count = len(outcome.values)
    if count < MIN_RETURNS:
        return stat(None, count, Reason.TOO_FEW_RETURNS)
    return stat(sharpe(outcome.values, float(rf_per_period)), count, Reason.ZERO_VARIANCE)


def monthly_returns(levels: Sequence[DatedValue]) -> tuple[MonthlyReturn, ...]:
    """Calendar-month returns; compounding them gives the total return."""
    require_ordered(levels)
    month_ends: dict[tuple[int, int], Decimal] = {}
    for level in levels:
        month_ends[(level.day.year, level.day.month)] = level.value
    out: list[MonthlyReturn] = []
    base = levels[0].value
    for (year, month), end in month_ends.items():
        change = ratio_of(end - base, base)
        value = stat(change, 1, Reason.NON_POSITIVE_VALUE)
        out.append(
            MonthlyReturn(
                year=year, month=month, value=value.value, missing_reason=value.missing_reason
            )
        )
        base = end
    return tuple(out)


def drawdown_report(levels: Sequence[DatedValue]) -> DrawdownReport:
    depths = underwater(levels)
    days = [level.day for level in levels]
    if isinstance(depths, Reason):
        return DrawdownReport(
            curve=tuple(series_point(day, None, depths) for day in days),
            max_drawdown=stat(None, len(days), depths),
            peak_day=None,
            trough_day=None,
            recovered_day=None,
            longest_underwater_sessions=0,
        )
    trough = min(range(len(depths)), key=depths.__getitem__)
    fell = depths[trough] < 0
    peak = max(i for i in range(trough + 1) if depths[i] == 0)
    recovered = next((i for i in range(trough, len(depths)) if depths[i] == 0), None)
    longest = current = 0
    for depth in depths:
        current = current + 1 if depth < 0 else 0
        longest = max(longest, current)
    return DrawdownReport(
        curve=tuple(
            series_point(day, depth, Reason.NOT_FINITE)
            for day, depth in zip(days, depths, strict=True)
        ),
        max_drawdown=stat(-depths[trough], len(days), Reason.NOT_FINITE),
        peak_day=days[peak] if fell else None,
        trough_day=days[trough] if fell else None,
        recovered_day=days[recovered] if fell and recovered is not None else None,
        longest_underwater_sessions=longest,
    )


def rolling_sharpe(
    levels: Sequence[DatedValue],
    *,
    window: int,
    periods_per_year: int,
    risk_free_annual: Decimal = Decimal("0"),
) -> tuple[SeriesPoint, ...]:
    """Annualised Sharpe of the trailing `window` returns. Empty until one window is full."""
    _check_window(window)
    outcome = returns_of(levels)
    if isinstance(outcome, Reason):
        return tuple(series_point(level.day, None, outcome) for level in levels[window:])
    rf, root = float(risk_free_annual) / periods_per_year, math.sqrt(periods_per_year)
    out: list[SeriesPoint] = []
    for end in range(window, len(outcome.values) + 1):
        value = sharpe(outcome.values[end - window : end], rf)
        annual = None if value is None else value * root
        out.append(series_point(outcome.days[end - 1], annual, Reason.ZERO_VARIANCE))
    return tuple(out)


def rolling_beta(
    levels: Sequence[DatedValue], benchmark: Sequence[DatedValue], *, window: int
) -> tuple[SeriesPoint, ...]:
    """Beta over the trailing `window` shared returns. Empty until one window is full."""
    _check_window(window)
    outcome = common_returns((levels, benchmark))
    if isinstance(outcome, Reason):
        return tuple(series_point(level.day, None, outcome) for level in levels[window:])
    own, market = outcome
    out: list[SeriesPoint] = []
    for end in range(window, len(own.values) + 1):
        pair = beta_alpha(own.values[end - window : end], market.values[end - window : end])
        out.append(series_point(own.days[end - 1], pair and pair[0], Reason.ZERO_VARIANCE))
    return tuple(out)


def trade_distribution(fills: Sequence[TradeFill]) -> TradeDistribution:
    """Pair fills into flat-to-flat trades per symbol, in the order given."""
    trades, still_open = _split_trades(fills)
    count = len(trades)
    rates = sorted(float(t.pnl / t.bought_amount) for t in trades)
    wins = [t.pnl for t in trades if t.pnl > 0]
    losses = [-t.pnl for t in trades if t.pnl < 0]
    gained, lost = sum(wins, Decimal("0")), sum(losses, Decimal("0"))
    mean_win = ratio_of(gained, Decimal(len(wins)))
    mean_loss = ratio_of(lost, Decimal(len(losses)))
    payoff = None if mean_win is None or mean_loss is None else mean_win / mean_loss

    def over_trades(x: float | None, missing: Reason = Reason.NO_CLOSED_TRADES) -> StatValue:
        return stat(x, count, missing if count else Reason.NO_CLOSED_TRADES)

    def at(q: float) -> StatValue:
        return over_trades(percentile(rates, q) if rates else None)

    return TradeDistribution(
        trades=trades,
        open_trades=len(still_open),
        win_rate=over_trades(len(wins) / count if count else None),
        average_win=over_trades(mean_win, Reason.NO_WINNING_TRADES),
        average_loss=over_trades(mean_loss, Reason.NO_LOSING_TRADES),
        payoff_ratio=over_trades(
            payoff, Reason.NO_LOSING_TRADES if mean_loss is None else Reason.NO_WINNING_TRADES
        ),
        profit_factor=over_trades(ratio_of(gained, lost), Reason.NO_LOSING_TRADES),
        mean_return=over_trades(fmean(rates) if rates else None),
        percentile_5=at(0.05),
        percentile_25=at(0.25),
        median_return=at(0.5),
        percentile_75=at(0.75),
        percentile_95=at(0.95),
        average_holding_days=over_trades(
            fmean((t.closed - t.opened).days for t in trades) if trades else None
        ),
    )


def trade_profits(
    fills: Sequence[TradeFill], last_prices: Mapping[str, Decimal]
) -> tuple[TradeProfit, ...]:
    """The profit of every trade, with open positions valued at `last_prices`."""
    closed, still_open = _split_trades(fills)
    found = [
        TradeProfit(symbol=t.symbol, opened=t.opened, closed=t.closed, pnl=t.pnl) for t in closed
    ]
    for symbol, own in still_open.items():
        pnl = Decimal("0")
        for fill in own:
            # Shares bought are worth the last price, and shares sold are not there to be worth it.
            gained = (last_prices[symbol] - fill.price) * fill.quantity
            pnl += (gained if fill.side is OrderSide.BUY else -gained) - fill.costs
        found.append(TradeProfit(symbol=symbol, opened=own[0].day, closed=None, pnl=pnl))
    return tuple(found)


# --- Helpers ----------------------------------------------------------------


def _check_window(window: int) -> None:
    if window < MIN_RETURNS:
        raise ValueError(f"window must be at least {MIN_RETURNS} returns")


def _deepest(points: Sequence[DatedValue]) -> float | None:
    depths = underwater(points)
    return None if isinstance(depths, Reason) else -min(depths)


def _with_interval(
    base: StatValue, values: Sequence[float], rf: float, root: float, seed: int
) -> StatValue:
    paths = resample(values, block_length(len(values)), INTERVAL_DRAWS, seed)
    found = sorted(s * root for path in paths if (s := sharpe(path, rf)) is not None)
    # Dropping flat resamples would bias the interval, so omit it if any path is flat.
    if len(found) < INTERVAL_DRAWS:
        return base
    return base.model_copy(
        update={
            "low": to_stat(percentile(found, 0.025)),
            "high": to_stat(percentile(found, 0.975)),
        }
    )


def _market_stats(
    points: Sequence[DatedValue],
    benchmark: Sequence[DatedValue] | None,
    rf: float,
    periods: int,
) -> tuple[StatValue, StatValue]:
    if not benchmark:
        none = stat(None, 0, Reason.NO_BENCHMARK)
        return none, none
    pair: tuple[ReturnSeries, ...] | Reason = common_returns((points, benchmark))
    if isinstance(pair, Reason):
        none = stat(None, 0, pair)
        return none, none
    own, market = pair
    count = len(own.values)
    if count < MIN_RETURNS:
        none = stat(None, count, Reason.TOO_FEW_RETURNS)
        return none, none
    fitted = beta_alpha(own.values, market.values, rf)
    beta, alpha = fitted if fitted is not None else (None, None)
    return (
        stat(beta, count, Reason.ZERO_VARIANCE),
        stat(None if alpha is None else alpha * periods, count, Reason.ZERO_VARIANCE),
    )


def _turnover(
    points: Sequence[EquityPoint], fills: Sequence[TradeFill], periods: int
) -> float | None:
    """Smaller side of trading over mean equity, per year. Fills outside the curve are ignored."""
    traded = {side: Decimal("0") for side in OrderSide}
    for fill in fills:
        if points[0].day <= fill.day <= points[-1].day:
            traded[fill.side] += fill.quantity * fill.price
    mean_equity = sum((p.value for p in points), Decimal("0")) / len(points)
    share = ratio_of(min(traded.values()), mean_equity)
    return None if share is None else share * periods / (len(points) - 1)


def _split_trades(
    fills: Sequence[TradeFill],
) -> tuple[tuple[ClosedTrade, ...], dict[str, list[TradeFill]]]:
    """Closed trades in the order they closed, and the fills of the positions still held."""
    open_fills: dict[str, list[TradeFill]] = {}
    held: dict[str, Decimal] = {}
    closed: list[ClosedTrade] = []
    last_day: date | None = None
    for fill in fills:
        if last_day is not None and fill.day < last_day:
            raise ValueError("fills must be in time order")
        last_day = fill.day
        signed = fill.quantity if fill.side is OrderSide.BUY else -fill.quantity
        position = held.get(fill.symbol, Decimal("0")) + signed
        if position < 0:
            raise ValueError(f"{fill.symbol} sold more than it held on {fill.day}")
        held[fill.symbol] = position
        open_fills.setdefault(fill.symbol, []).append(fill)
        if position == 0:
            closed.append(_closed_trade(open_fills.pop(fill.symbol)))
    return tuple(closed), open_fills


def _closed_trade(fills: Sequence[TradeFill]) -> ClosedTrade:
    def amount(side: OrderSide) -> Decimal:
        return sum((f.quantity * f.price for f in fills if f.side is side), Decimal("0"))

    bought, sold = amount(OrderSide.BUY), amount(OrderSide.SELL)
    costs = sum((f.costs for f in fills), Decimal("0"))
    pnl = sold - bought - costs
    return ClosedTrade(
        symbol=fills[0].symbol,
        opened=fills[0].day,
        closed=fills[-1].day,
        bought_amount=bought,
        sold_amount=sold,
        costs=costs,
        pnl=pnl,
        return_rate=to_stat(float(pnl / bought)),
    )
