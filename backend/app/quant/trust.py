"""Trust tests: is a result better than luck, search, or cheap costs would explain?

Each test returns its own verdict and the numbers behind it. Nothing here merges them.
Verdict cut-offs are product policy and live in cutoffs.py.
"""

from __future__ import annotations

import math
import random
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from functools import cache
from itertools import accumulate, combinations, groupby, pairwise, permutations
from statistics import NormalDist, fmean, median

from app.domain.models import OrderSide
from app.quant.cutoffs import (
    BEST_DAYS,
    BEST_TRADE_SHARE,
    COST_MULTIPLE,
    DEFLATED_SHARPE,
    LOSING_SHARE,
    LUCK_P,
    MIN_TRIALS,
    NEIGHBOUR_RATIO,
    UNSEEN_SHARPE_SHARE,
    Cutoff,
)
from app.quant.models import (
    MIN_RETURNS,
    BootstrapResult,
    ConcentrationResult,
    CostLevel,
    CostStressResult,
    DatedValue,
    DeflatedSharpeResult,
    EquityPoint,
    HistogramBin,
    ParameterPlaneResult,
    PlaneCell,
    RandomEntryResult,
    Reason,
    Sample,
    SessionPrices,
    SharpeShape,
    StatValue,
    TradeFill,
    TradeProfit,
    Verdict,
    WalkForwardChoice,
    WalkForwardFold,
    WalkForwardResult,
    add_years,
)
from app.quant.returns import returns_of
from app.quant.stats import (
    FLAT,
    annual_growth,
    banded_stat,
    block_length,
    moments,
    percentile,
    rate_from,
    resample,
    series_point,
    sharpe,
    stat,
    stdev,
    to_stat,
)

DEFAULT_DRAWS = 2000
HISTOGRAM_BINS = 40
MIN_NEIGHBOURS = 3
MIN_LINE_NEIGHBOURS = 2
# Fewer arrangements than this cannot produce p <= 0.05.
MIN_PLACEMENTS = 20
# Fill prices are rounded to four decimals, which matters for a price of a few dollars.
_PRICE_ROUNDING = Decimal("0.0001")
EULER_GAMMA = 0.5772156649015329
NORMAL = NormalDist()


def judge(
    evidence: Sample, missing: Iterable[Reason], grade: Callable[[], Verdict]
) -> tuple[Verdict, tuple[Reason, ...]]:
    """Grade only when the evidence suffices; otherwise name everything that is missing."""
    reasons = tuple(dict.fromkeys([*missing, *evidence.shortfalls()]))
    return (Verdict.NOT_ENOUGH_DATA, reasons) if reasons else (grade(), ())


def histogram(rates: Sequence[float], anchor: float) -> tuple[HistogramBin, ...]:
    """Counts of equal width with one edge exactly at `anchor`, so that no bar mixes both sides."""
    if not rates or not all(map(math.isfinite, (*rates, anchor))):
        return ()
    low, high = min(*rates, anchor), max(*rates, anchor)
    width = (high - low) / HISTOGRAM_BINS
    if width <= FLAT:
        return ()
    # A result equal to the anchor counts as reaching it, as it does for p.
    slots = [math.floor((rate - anchor) / width + 1e-6) for rate in rates]
    counts = Counter(slots)
    first, last = min(0, *slots), max(0, *slots)
    edges = [to_stat(anchor + slot * width) for slot in range(first, last + 2)]
    return tuple(
        HistogramBin(low=lower, high=upper, count=counts[first + index])
        for index, (lower, upper) in enumerate(pairwise(edges))
        if lower is not None and upper is not None
    )


# --- Random entry -----------------------------------------------------------


@dataclass(frozen=True)
class _Step:
    """One fill of a held run, in terms that mean the same on any other day."""

    offset: int
    buy: bool
    at_open: bool
    # Where it filled, relative to the day's open, or to its close when `at_open` is false.
    ratio: float
    # Of the cash for a purchase, costs included; of the shares held for a sale.
    part: float
    # Commission and tax as a share of the amount.
    charge: float


@dataclass(frozen=True)
class _Run:
    """One flat-to-flat position. A run without an exit is marked at the close of its last session."""

    start: int
    length: int
    steps: tuple[_Step, ...]


def random_entry(
    sessions: Sequence[SessionPrices],
    fills: Sequence[TradeFill],
    *,
    cash: Decimal,
    first: int,
    at_open: bool,
    slippage: Decimal,
    closed_trades: int,
    draws: int = DEFAULT_DRAWS,
    seed: int = 0,
) -> RandomEntryResult:
    """Did the timing beat the same trades placed at random over the same sessions?

    `sessions` and `fills` belong to the one symbol an account traded, which started with `cash`
    and could first buy on session `first`. Every flat-to-flat position keeps its length, its fills
    with their share of the cash or the shares, and its cost rates; only its dates move. An order
    that was never filled is in no path. So the strategy's own placement gives exactly the return of
    its account. Every arrangement without overlap is equally likely. When all of them fit in
    `draws` they are enumerated, and p is exact.
    """
    if draws < 1 or not 0 <= first < len(sessions):
        raise ValueError("draws must be positive and first a session")
    evidence = Sample(
        closed_trades=closed_trades, first_day=sessions[0].day, last_day=sessions[-1].day
    )

    def result(
        reasons: Iterable[Reason], scores: list[float], actual: float | None, exact: bool
    ) -> RandomEntryResult:
        missing = list(reasons)
        why = missing[0] if missing else Reason.NOT_FINITE
        beaten_by = sum(score >= actual - FLAT for score in scores) if actual is not None else 0
        p = None
        if scores:
            p = beaten_by / len(scores) if exact else (1 + beaten_by) / (len(scores) + 1)
        ordered = sorted(scores)

        def band(q: float) -> StatValue:
            return stat(rate_from(percentile(ordered, q)) if ordered else None, len(scores), why)

        def grade() -> Verdict:
            assert p is not None
            return at_most(p, LUCK_P)

        verdict, all_reasons = judge(evidence, missing, grade)
        return RandomEntryResult(
            verdict=verdict,
            reasons=all_reasons,
            evidence=evidence,
            p_value=stat(p, len(scores), why),
            strategy_return=stat(
                None if actual is None else rate_from(actual), len(sessions) - 1, why
            ),
            random_median=band(0.5),
            random_low=band(0.05),
            random_high=band(0.95),
            distribution=(
                histogram([rate_from(score) for score in scores], rate_from(actual))
                if actual is not None
                else ()
            ),
            runs=len(runs),
            draws=len(scores),
            exhaustive=exact,
            seed=seed,
        )

    runs = _held_runs(sessions, fills, cash, at_open, slippage)
    if not runs:
        return result([Reason.NO_HOLDING_RUNS], [], None, False)

    opens = [float(session.open) for session in sessions]
    closes = [float(session.close) for session in sessions]

    @cache
    def growth(which: int, start: int) -> float:
        """Log growth of the account over run `which` when it begins on session `start`."""
        run, idle, shares = runs[which], 1.0, 0.0
        for step in run.steps:
            day = start + step.offset
            price = (opens if step.at_open else closes)[day] * step.ratio
            if step.buy:
                spent = idle * step.part
                idle -= spent
                shares += spent / (1 + step.charge) / price
            else:
                sold = shares * step.part
                shares -= sold
                idle += sold * price * (1 - step.charge)
        return math.log(idle + shares * closes[start + run.length - 1])

    def score(order: Sequence[int], starts: Iterable[int]) -> float:
        return math.fsum(growth(which, start) for which, start in zip(order, starts, strict=True))

    actual = score(range(len(runs)), [run.start for run in runs])
    lengths = [run.length for run in runs]
    free = len(sessions) - first - sum(lengths)
    total = math.comb(free + len(runs), len(runs)) * math.factorial(len(runs))
    exact = total <= draws
    arrangements = (
        _every_arrangement(lengths, free)
        if exact
        else _random_arrangements(lengths, free, draws, seed)
    )
    scores = [score(order, (first + start for start in starts)) for order, starts in arrangements]
    missing: list[Reason] = []
    if max(scores) - min(scores) <= FLAT:
        missing.append(Reason.DEGENERATE_BASELINE)
    if total < MIN_PLACEMENTS:
        missing.append(Reason.TOO_FEW_PLACEMENTS)
    return result(missing, scores, actual, exact)


def _held_runs(
    sessions: Sequence[SessionPrices],
    fills: Sequence[TradeFill],
    cash: Decimal,
    at_open: bool,
    slippage: Decimal,
) -> list[_Run]:
    """Split the fills where a session ends without a position.

    A limit order that filled during the session is kept relative to the close of that day. Taken
    relative to the open, its discount would be a gift to every random path, although the strategy
    only got it because the price was falling.
    """
    index = {session.day: i for i, session in enumerate(sessions)}
    if any(fill.day not in index for fill in fills):
        raise ValueError("a fill is not on the given sessions")
    runs: list[_Run] = []
    steps: list[_Step] = []
    start, held = 0, Decimal(0)
    for day, group in groupby(fills, key=lambda fill: index[fill.day]):
        if not steps:
            start = day
        for fill in group:
            session = sessions[day]
            opened = at_open and abs(fill.price / session.open - 1) <= slippage + _PRICE_ROUNDING
            amount = fill.quantity * fill.price
            buy = fill.side is OrderSide.BUY
            spent = amount + fill.costs
            steps.append(
                _Step(
                    offset=day - start,
                    buy=buy,
                    at_open=opened,
                    ratio=float(fill.price / (session.open if opened else session.close)),
                    part=float(spent / cash if buy else fill.quantity / held),
                    charge=float(fill.costs / amount),
                )
            )
            cash += -spent if buy else amount - fill.costs
            held += fill.quantity if buy else -fill.quantity
        if held == 0:
            runs.append(_Run(start, day - start + 1, tuple(steps)))
            steps = []
    if steps:
        runs.append(_Run(start, len(sessions) - start, tuple(steps)))
    return runs


Arrangement = tuple[Sequence[int], list[int]]


def _starts(order: Sequence[int], picks: Sequence[int], lengths: Sequence[int]) -> list[int]:
    """Turn distinct picks from range(free + runs) into non-overlapping start bars."""
    starts: list[int] = []
    used = 0
    for i, (which, pick) in enumerate(zip(order, picks, strict=True)):
        starts.append(pick - i + used)
        used += lengths[which]
    return starts


def _every_arrangement(lengths: Sequence[int], free: int) -> Iterator[Arrangement]:
    for order in permutations(range(len(lengths))):
        for picks in combinations(range(free + len(lengths)), len(lengths)):
            yield order, _starts(order, picks, lengths)


def _random_arrangements(
    lengths: Sequence[int], free: int, draws: int, seed: int
) -> Iterator[Arrangement]:
    rng = random.Random(seed)
    order = list(range(len(lengths)))
    slots = range(free + len(lengths))
    for _ in range(draws):
        rng.shuffle(order)
        yield order, _starts(order, sorted(rng.sample(slots, len(order))), lengths)


# --- Concentration ----------------------------------------------------------


def profit_concentration(
    points: Sequence[EquityPoint],
    trades: Sequence[TradeProfit],
    evidence: Sample,
) -> ConcentrationResult:
    """How much of the net profit came from the best trade, and from the best few days?

    All of it is money made on the account as it was: nothing is reinvested differently. A position
    that is still open counts with its value at the last close. A weak or failed result is a fact
    about the record, so it is given even when the record is too short for a pass.
    """
    net = sum((trade.pnl for trade in trades), Decimal(0))
    start = points[-1].value - net
    best = max(trades, key=lambda trade: trade.pnl, default=None)
    top_days = sorted(
        (float(after.value - before.value) for before, after in pairwise(points)), reverse=True
    )[:BEST_DAYS]
    in_days = math.fsum(max(0.0, gain) for gain in top_days)
    count = len(trades)
    why = Reason.NO_PROFIT if trades else Reason.NO_FILLS

    def share(part: float) -> StatValue:
        return stat(part / float(net) if net > 0 else None, count, why)

    def kept(part: float) -> StatValue:
        known = start > 0 and best is not None
        return stat((float(net) - part) / float(start) if known else None, count, why)

    verdict, reasons = judge(evidence, [] if trades else [Reason.NO_FILLS], lambda: Verdict.PASS)
    if best is not None:
        if net <= 0:
            verdict, reasons = Verdict.FAIL, (Reason.NO_PROFIT,)
        elif best.pnl >= net:
            verdict, reasons = Verdict.FAIL, ()
        elif best.pnl > net * BEST_TRADE_SHARE:
            verdict, reasons = Verdict.WEAK, ()
    gains = accumulate(sorted((trade.pnl for trade in trades), reverse=True))
    return ConcentrationResult(
        verdict=verdict,
        reasons=reasons,
        evidence=evidence,
        trades=count,
        net_profit=net,
        best_trade=best,
        best_trade_share=share(float(best.pnl) if best else 0.0),
        return_without_best_trade=kept(float(best.pnl) if best else 0.0),
        trades_behind_profit=(
            next(n for n, total in enumerate(gains, start=1) if total >= net) if net > 0 else 0
        ),
        best_days=len(top_days),
        best_days_share=share(in_days),
        return_without_best_days=kept(in_days),
    )


# --- Block bootstrap --------------------------------------------------------


def block_bootstrap(
    levels: Sequence[DatedValue],
    *,
    periods_per_year: int,
    closed_trades: int,
    block: int | None = None,
    draws: int = DEFAULT_DRAWS,
    seed: int = 0,
) -> BootstrapResult:
    """How different could this record have been if its days had come in another order?"""
    outcome = returns_of(levels)
    count = len(levels) - 1
    size = block if block is not None else block_length(max(count, 1))
    if not 1 <= size <= max(count, 1) or draws < 1:
        raise ValueError("block must be between 1 and the number of returns, and draws positive")
    evidence = Sample(
        closed_trades=closed_trades, first_day=levels[0].day, last_day=levels[-1].day
    )
    blocked = outcome if isinstance(outcome, Reason) else None
    if blocked is None and count < MIN_RETURNS:
        blocked = Reason.TOO_FEW_RETURNS
    if blocked is not None or isinstance(outcome, Reason):
        none = stat(None, count, blocked or Reason.TOO_FEW_RETURNS)
        verdict, reasons = judge(evidence, [none.missing_reason or Reason.NOT_FINITE], _ungraded)
        return BootstrapResult(
            verdict=verdict,
            reasons=reasons,
            evidence=evidence,
            cagr=none,
            max_drawdown=none,
            losing_share=none,
            distribution=(),
            block=size,
            draws=0,
            seed=seed,
        )

    growths: list[float] = []
    drawdowns: list[float] = []
    # Blocks of logs compound by addition, which keeps 2,000 ten-year paths near one second.
    for path in resample([math.log1p(v) for v in outcome.values], size, draws, seed):
        curve = list(accumulate(path, initial=0.0))
        growths.append(math.fsum(path))
        peaks = accumulate(curve, max)
        drawdowns.append(-math.expm1(min(map(float.__sub__, curve, peaks))))
    losing = sum(g < -FLAT for g in growths) / draws
    ordered = sorted(growths)

    def at(q: float) -> float:
        return annual_growth(percentile(ordered, q), periods_per_year, count) or 0.0

    drawdowns.sort()
    missing = [Reason.DEGENERATE_BASELINE] if ordered[-1] - ordered[0] <= FLAT else []
    verdict, reasons = judge(evidence, missing, lambda: at_most(losing, LOSING_SHARE))
    return BootstrapResult(
        verdict=verdict,
        reasons=reasons,
        evidence=evidence,
        cagr=banded_stat(at(0.5), at(0.05), at(0.95), count),
        max_drawdown=banded_stat(
            percentile(drawdowns, 0.5),
            percentile(drawdowns, 0.05),
            percentile(drawdowns, 0.95),
            count,
        ),
        losing_share=stat(losing, draws, Reason.NOT_FINITE),
        distribution=histogram(
            [annual_growth(g, periods_per_year, count) or 0.0 for g in ordered], 0.0
        ),
        block=size,
        draws=draws,
        seed=seed,
    )


# --- Walk-forward -----------------------------------------------------------


def walk_forward_folds(
    first_day: date, last_day: date, *, train_years: int = 3, test_years: int = 1
) -> tuple[WalkForwardFold, ...]:
    """Rolling windows that step by one test period. A short final test period is dropped."""
    if train_years < 1 or test_years < 1:
        raise ValueError("train_years and test_years must be positive")
    folds: list[WalkForwardFold] = []
    offset = 0
    while True:
        test_end = add_years(first_day, offset + train_years + test_years)
        if test_end > last_day + timedelta(days=1):
            return tuple(folds)
        folds.append(
            WalkForwardFold(
                train_start=add_years(first_day, offset),
                test_start=add_years(first_day, offset + train_years),
                test_end=test_end,
            )
        )
        offset += test_years


def choose_cells(
    cells: Mapping[str, Sequence[DatedValue]],
    folds: Sequence[WalkForwardFold],
    *,
    periods_per_year: int,
) -> tuple[WalkForwardChoice, ...]:
    """Pick the best training Sharpe per fold from one full-history curve per cell.

    Only points before `test_start` are read. Ties go to the smaller cell id.
    """
    root = math.sqrt(periods_per_year)
    choices: list[WalkForwardChoice] = []
    for fold in folds:
        best: tuple[float, str, int] | None = None
        for cell_id in sorted(cells):
            window = [p for p in cells[cell_id] if fold.train_start <= p.day < fold.test_start]
            outcome = returns_of(window) if window else Reason.TOO_FEW_RETURNS
            if isinstance(outcome, Reason) or len(outcome.values) < MIN_RETURNS:
                continue
            value = sharpe(outcome.values)
            if value is not None and (best is None or value > best[0] + FLAT):
                best = (value, cell_id, len(outcome.values))
        choices.append(
            WalkForwardChoice(
                fold=fold,
                cell_id=best[1] if best else None,
                train_sharpe=stat(
                    best[0] * root if best else None,
                    best[2] if best else 0,
                    Reason.NO_ELIGIBLE_CELL,
                ),
            )
        )
    return tuple(choices)


def walk_forward(
    choices: Sequence[WalkForwardChoice],
    test_curves: Sequence[Sequence[DatedValue]],
    *,
    periods_per_year: int,
    closed_trades: int,
) -> WalkForwardResult:
    """Join the winners' test curves and compare their Sharpe with the training Sharpe.

    `test_curves[i]` is the engine run of `choices[i].cell_id`. Its first point is the base and may
    lie before the test window; every later point must be inside it.
    """
    if not choices:
        raise ValueError("no walk-forward fold fits the history")
    if len(choices) != len(test_curves):
        raise ValueError("one test curve per choice is required")
    evidence = Sample(
        closed_trades=closed_trades,
        first_day=choices[0].fold.test_start,
        last_day=choices[-1].fold.test_end - timedelta(days=1),
    )
    missing: list[Reason] = []
    days: list[date] = []
    values: list[float] = []
    train: list[float] = []
    for choice, curve in zip(choices, test_curves, strict=True):
        if choice.train_sharpe.value is None:
            missing.append(Reason.NO_ELIGIBLE_CELL)
            continue
        train.append(float(choice.train_sharpe.value))
        outcome = returns_of(curve)
        if isinstance(outcome, Reason):
            missing.append(outcome)
            continue
        if any(not choice.fold.test_start <= day < choice.fold.test_end for day in outcome.days):
            raise ValueError("a test curve leaves its test window")
        days += outcome.days
        values += outcome.values

    count = len(values)
    test = sharpe(values) if count >= MIN_RETURNS else None
    why = missing[0] if missing else (
        Reason.TOO_FEW_RETURNS if count < MIN_RETURNS else Reason.ZERO_VARIANCE
    )
    if missing:
        test = None
    elif test is None:
        missing.append(why)
    annual = None if test is None else test * math.sqrt(periods_per_year)
    train_mean = fmean(train) if train else None
    efficiency = (
        annual / train_mean
        if annual is not None and train_mean is not None and train_mean > 0
        else None
    )

    def grade() -> Verdict:
        if annual is None or annual <= 0:
            return Verdict.FAIL
        strong = efficiency is not None and efficiency >= UNSEEN_SHARPE_SHARE
        return Verdict.PASS if strong else Verdict.WEAK

    verdict, reasons = judge(evidence, missing, grade)
    return WalkForwardResult(
        verdict=verdict,
        reasons=reasons,
        evidence=evidence,
        choices=tuple(choices),
        test_curve=tuple(
            series_point(day, rate_from(total), Reason.NOT_FINITE)
            for day, total in zip(days, accumulate(map(math.log1p, values)), strict=True)
        ),
        train_sharpe=stat(train_mean, len(train), Reason.NO_ELIGIBLE_CELL),
        test_sharpe=stat(annual, count, why),
        efficiency=stat(
            efficiency, count, why if annual is None else Reason.NON_POSITIVE_BASE
        ),
    )


# --- Parameter plane --------------------------------------------------------


def parameter_plane(
    cells: Sequence[PlaneCell], chosen: tuple[int, int], evidence: Sample
) -> ParameterPlaneResult:
    """Median Sharpe of the cells around the chosen one over its own.

    Those are the up to eight adjacent cells of a grid, or the up to four nearest of a line.
    """
    grid = {(cell.row, cell.column): cell.sharpe for cell in cells}
    if len(grid) != len(cells):
        raise ValueError("each grid position may appear once")
    if chosen not in grid:
        raise ValueError("the chosen cell is not on the grid")
    lines = [len({position[axis] for position in grid}) == 1 for axis in (0, 1)]
    rows, columns = ((0,) if line else (-2, -1, 0, 1, 2) if any(lines) else (-1, 0, 1) for line in lines)
    around = [(chosen[0] + dr, chosen[1] + dc) for dr in rows for dc in columns if dr or dc]
    own = grid[chosen]
    near = [float(s) for spot in around if (s := grid.get(spot)) is not None]
    middle = median(near) if near else None
    ratio = None
    if own is not None and own > 0 and middle is not None:
        ratio = middle / float(own)

    missing: list[Reason] = []
    if own is None:
        missing.append(Reason.ZERO_VARIANCE)
    if len(near) < (MIN_LINE_NEIGHBOURS if any(lines) else MIN_NEIGHBOURS):
        missing.append(Reason.TOO_FEW_NEIGHBOURS)
    if len(set(grid.values())) == 1:
        # Every cell gave the same result: the parameters did nothing, so nothing was tested.
        missing.append(Reason.DEGENERATE_BASELINE)

    def grade() -> Verdict:
        return Verdict.FAIL if ratio is None else _at_least(ratio, NEIGHBOUR_RATIO)

    verdict, reasons = judge(evidence, missing, grade)
    no_ratio = Reason.NON_POSITIVE_BASE
    if own is None:
        no_ratio = Reason.ZERO_VARIANCE
    elif middle is None:
        no_ratio = Reason.TOO_FEW_NEIGHBOURS
    return ParameterPlaneResult(
        verdict=verdict,
        reasons=reasons,
        evidence=evidence,
        chosen_sharpe=stat(None if own is None else float(own), 1, Reason.ZERO_VARIANCE),
        neighbour_median=stat(middle, len(near), Reason.TOO_FEW_NEIGHBOURS),
        neighbour_ratio=stat(ratio, len(near), no_ratio),
        chosen_on_edge=any(
            (chosen[0] + dr, chosen[1] + dc) not in grid
            for dr in rows
            for dc in columns
            if max(abs(dr), abs(dc)) == 1
        ),
    )


# --- Cost stress ------------------------------------------------------------


def cost_stress(levels: Sequence[CostLevel], evidence: Sample) -> CostStressResult:
    """Does the strategy still make money when costs are higher?

    Also gives the multiples at which its return, and its lead over the benchmark, reach zero.
    Interpolates between tested multiples and never extrapolates.
    """
    ordered = sorted(levels, key=lambda level: level.multiple)
    multiples = [level.multiple for level in ordered]
    if len(set(multiples)) != len(multiples) or not multiples or multiples[0] != 1:
        raise ValueError("multiples must be distinct and start at 1")
    if COST_MULTIPLE not in multiples:
        raise ValueError(f"{COST_MULTIPLE}x costs must be tested")
    returns = [float(level.strategy_return) for level in ordered]
    excess = [float(level.strategy_return - level.benchmark_return) for level in ordered]

    def reaches_zero(values: Sequence[float]) -> StatValue:
        if values[0] <= 0:
            return stat(None, len(ordered), Reason.BELOW_TESTED_RANGE)
        for (m0, v0), (m1, v1) in pairwise(zip(map(float, multiples), values, strict=True)):
            if v1 <= 0:
                return stat(m0 + (m1 - m0) * v0 / (v0 - v1), len(ordered), Reason.NOT_FINITE)
        return stat(None, len(ordered), Reason.ABOVE_TESTED_RANGE)

    # Costs that change nothing mean the strategy did not trade.
    unmoved = len({level.strategy_return for level in ordered}) == 1

    def grade() -> Verdict:
        if returns[0] <= 0:
            return Verdict.FAIL
        return Verdict.PASS if returns[multiples.index(COST_MULTIPLE)] > 0 else Verdict.WEAK

    verdict, reasons = judge(evidence, [Reason.DEGENERATE_BASELINE] if unmoved else [], grade)
    return CostStressResult(
        verdict=verdict,
        reasons=reasons,
        evidence=evidence,
        break_even_multiple=reaches_zero(returns),
        benchmark_break_even_multiple=reaches_zero(excess),
        returns=tuple(stat(r, 1, Reason.NOT_FINITE) for r in returns),
        excess_returns=tuple(stat(e, 1, Reason.NOT_FINITE) for e in excess),
        multiples=tuple(multiples),
    )


# --- Probabilistic and deflated Sharpe --------------------------------------
# Bailey and Lopez de Prado, "The Deflated Sharpe Ratio: Correcting for Selection Bias, Backtest
# Overfitting and Non-Normality", Journal of Portfolio Management 40(5), 2014, equation 2.
# https://www.davidhbailey.com/dhbpapers/deflated-sharpe.pdf


def expected_max_sharpe(trial_variance: float, trials: int) -> float:
    """Best Sharpe expected from `trials` independent attempts with no skill (SR0)."""
    if trials < 2:
        raise ValueError("the expected maximum needs at least two trials")
    return math.sqrt(trial_variance) * (
        (1 - EULER_GAMMA) * NORMAL.inv_cdf(1 - 1 / trials)
        + EULER_GAMMA * NORMAL.inv_cdf(1 - 1 / (trials * math.e))
    )


def probabilistic_sharpe(
    observed: float, threshold: float, count: int, skewness: float, kurtosis: float
) -> float | None:
    """Probability that the true Sharpe exceeds `threshold`. Per-period values, raw kurtosis."""
    spread = 1 - skewness * observed + (kurtosis - 1) / 4 * observed**2
    if spread <= 0 or count < 2:
        return None
    return NORMAL.cdf((observed - threshold) * math.sqrt(count - 1) / math.sqrt(spread))


def sharpe_shape(levels: Sequence[DatedValue]) -> SharpeShape:
    """Per-period Sharpe with the skewness and kurtosis that widen its error."""
    outcome, count = returns_of(levels), len(levels) - 1
    why = Reason.ZERO_VARIANCE
    observed: float | None = None
    shape: tuple[float, float] | None = None
    if isinstance(outcome, Reason):
        why = outcome
    elif count < MIN_RETURNS:
        why = Reason.TOO_FEW_RETURNS
    else:
        observed, shape = sharpe(outcome.values), moments(outcome.values)
    return SharpeShape(
        sharpe=stat(observed, count, why),
        skewness=stat(shape and shape[0], count, why),
        kurtosis=stat(shape and shape[1], count, why),
    )


def most_spread(*samples: list[Decimal]) -> list[Decimal]:
    """The sample with the largest deviation, the first of equals."""
    return max(samples, key=lambda values: stdev([float(value) for value in values]) or 0.0)


def deflated_sharpe(
    shape: SharpeShape,
    trial_sharpes: Sequence[Decimal],
    evidence: Sample,
    *,
    tried: int | None = None,
) -> DeflatedSharpeResult:
    """Does the Sharpe survive the number of variants tried?

    `trial_sharpes` holds the per-period Sharpe of every distinct variant tested, this one
    included. With fewer than ten the variance is unreliable, so only the probabilistic Sharpe is
    given, and more than one trial then caps the verdict at weak. `tried` is larger than the list
    when some attempts gave a result that is already in it.
    """
    if not trial_sharpes:
        raise ValueError("the trial list must include the strategy itself")
    trials, count = tried or len(trial_sharpes), shape.sharpe.sample
    why = shape.sharpe.missing_reason or Reason.ZERO_VARIANCE

    def probability(above: float) -> float | None:
        known = (shape.sharpe.value, shape.skewness.value, shape.kurtosis.value)
        if known[0] is None or known[1] is None or known[2] is None:
            return None
        return probabilistic_sharpe(
            float(known[0]), above, count, float(known[1]), float(known[2])
        )

    plain = probability(0.0)
    missing = [why] if plain is None else []
    deflated = threshold = None
    why_threshold = Reason.TOO_FEW_TRIALS
    if trials >= MIN_TRIALS and len(trial_sharpes) == 1:
        # Every attempt gave the same result, so there was no better one to pick.
        threshold, deflated = 0.0, plain
    elif trials >= MIN_TRIALS:
        spread = stdev([float(s) for s in trial_sharpes])
        if spread is None:
            why_threshold = Reason.DEGENERATE_BASELINE
            missing.append(why_threshold)
        else:
            threshold = expected_max_sharpe(spread**2, trials)
            deflated = probability(threshold)

    def grade() -> Verdict:
        decisive = plain if deflated is None else deflated
        assert decisive is not None
        verdict = _at_least(decisive, DEFLATED_SHARPE)
        unadjusted = deflated is None and trials > 1
        return Verdict.WEAK if unadjusted and verdict is Verdict.PASS else verdict

    verdict, reasons = judge(evidence, missing, grade)
    if not reasons and deflated is None and trials > 1:
        reasons = (Reason.TOO_FEW_TRIALS,)
    return DeflatedSharpeResult(
        verdict=verdict,
        reasons=reasons,
        evidence=evidence,
        sharpe=shape.sharpe,
        probabilistic=stat(plain, count, why),
        threshold=stat(threshold, trials, why_threshold),
        deflated=stat(deflated, count, why if threshold is not None else why_threshold),
        trials=trials,
    )


# --- Grades -----------------------------------------------------------------


def at_most(x: float, cutoff: Cutoff) -> Verdict:
    if x <= float(cutoff.strong):
        return Verdict.PASS
    return Verdict.WEAK if x <= float(cutoff.weak) else Verdict.FAIL


def _at_least(x: float, cutoff: Cutoff) -> Verdict:
    if x >= float(cutoff.strong):
        return Verdict.PASS
    return Verdict.WEAK if x >= float(cutoff.weak) else Verdict.FAIL


def _ungraded() -> Verdict:
    return Verdict.NOT_ENOUGH_DATA
