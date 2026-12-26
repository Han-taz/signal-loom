"""Luck test of a rank: would random picks from the same universe have done as well?

A random path follows the strategy's own rules, dates, number of places, weights, cash filter and
costs, and differs only in the ranking. One relabelling of the symbols holds for the whole path:
the place that symbol A had every month goes to symbol B. So a random ranking keeps names for as
long as the real one does. Fresh picks each month would spread their luck over many names, and
almost any steady ranking would look skilled or unlucky next to them.
"""

from __future__ import annotations

import math
import random
from bisect import bisect_left, bisect_right
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from itertools import permutations
from typing import Literal

from app.domain.models import Symbol
from app.engine.market_hours import exchange_trading_date
from app.quant.cutoffs import HINDSIGHT_P, LUCK_P
from app.quant.models import RandomPicksResult, Reason, Sample, StatValue, Verdict
from app.quant.stats import FLAT, percentile, rate_from, stat
from app.quant.trust import MIN_PLACEMENTS, at_most, histogram, judge
from app.workflow.models import OHLCVBar
from app.workflow.universe_rank import (
    SIZE_TOLERANCE,
    UniverseRankConfig,
    period_start,
    rank_universe,
)

# Draws times periods. A weekly rank gets fewer draws, so that a test takes a few seconds.
_WORK = 120_000
_DRAWS = (500, 2000)
# A path is followed close by close once a rebalance finds it this near the largest fall allowed.
_NEAR_FLOOR = 1.5
# Members need this many sessions before their return is compared with the market's.
_COMPARED_SESSIONS = 245


@dataclass(frozen=True)
class _Period:
    """One rebalance and the time until the next. Symbols are positions in the universe."""

    # Best first; symbols without a rank come last.
    order: tuple[int, ...]
    ranked: frozenset[int]
    eligible: frozenset[int]
    # Relative share by weighting rule: 1, or the inverse of the volatility.
    share: tuple[float, ...]
    # Value of one unit of each symbol at the next rebalance.
    growth: tuple[float, ...]
    # The same at every close until then, one row for each session.
    closes: tuple[tuple[float, ...], ...]


def random_picks(
    config: UniverseRankConfig,
    bars: Mapping[Symbol, Sequence[OHLCVBar]],
    days: Sequence[date],
    *,
    market: Symbol,
    fill_timing: Literal["next_open", "same_close"],
    buy_cost: Decimal,
    sell_costs: Mapping[Symbol, Decimal],
    evidence: Sample,
    strategy_return: Decimal,
    max_drawdown: Decimal,
    seed: int,
    draws: int | None = None,
) -> RandomPicksResult:
    """`days` are the sessions of the strategy's curve. `market` is a broad fund with bars.

    `strategy_return` is what the account really made. An engine run for each random path would take
    hours, so the paths follow the node in one floating-point model without whole shares and
    settlement days. p compares the strategy in that model with random paths in the same model, and
    what separates its account from its model is then applied to every path alike. Comparing the
    account itself would compare two ways of counting.

    The account buys nothing after a fall of `max_drawdown`, so neither does any path. Without that
    rule the model described another strategy: in a falling market the account had stopped.
    """
    symbols = tuple(sorted(config.symbols, key=lambda symbol: symbol.canonical))
    periods = _periods(config, symbols, bars, days, fill_timing)
    book = _Book(
        config, periods, buy_cost, tuple(sell_costs[symbol] for symbol in symbols), max_drawdown
    )
    everyone = range(len(symbols))
    modelled = book.score(tuple(everyone))
    actual = math.log1p(float(strategy_return))
    frictions = actual - modelled
    draws = draws or max(_DRAWS[0], min(_DRAWS[1], _WORK // max(1, len(periods))))
    exact = math.factorial(len(symbols)) <= draws
    labels: Iterable[Sequence[int]] = (
        permutations(everyone) if exact else _shuffles(len(symbols), draws, seed)
    )
    scores = sorted(book.score(label) for label in labels)
    beaten_by = sum(score >= modelled - FLAT for score in scores)
    p = beaten_by / len(scores) if exact else (1 + beaten_by) / (len(scores) + 1)

    missing: list[Reason] = []
    if scores[-1] - scores[0] <= FLAT:
        missing.append(Reason.DEGENERATE_BASELINE)
    elif len({round(score, 9) for score in scores}) < MIN_PLACEMENTS:
        missing.append(Reason.TOO_FEW_PLACEMENTS)
    verdict, reasons = judge(evidence, missing, lambda: at_most(p, LUCK_P))
    ahead, compared = _ahead_of_market(symbols, bars, days, market)
    hindsight = _tail(ahead, compared) <= float(HINDSIGHT_P)
    if hindsight and verdict is not Verdict.NOT_ENOUGH_DATA:
        verdict, reasons = Verdict.FAIL, (Reason.HINDSIGHT_UNIVERSE,)

    def rate(score: float) -> StatValue:
        return stat(rate_from(score + frictions), len(scores), Reason.NOT_FINITE)

    return RandomPicksResult(
        verdict=verdict,
        reasons=reasons,
        evidence=evidence,
        p_value=stat(p, len(scores), Reason.NOT_FINITE),
        strategy_return=stat(rate_from(actual), len(days) - 1, Reason.NOT_FINITE),
        modelled_return=stat(rate_from(modelled), len(days) - 1, Reason.NOT_FINITE),
        random_median=rate(percentile(scores, 0.5)),
        random_low=rate(percentile(scores, 0.05)),
        random_high=rate(percentile(scores, 0.95)),
        distribution=histogram(
            # A path as good as the strategy must stay on its side after the shift.
            [
                rate_from(actual if abs(score - modelled) <= FLAT else score + frictions)
                for score in scores
            ],
            rate_from(actual),
        ),
        periods=len(periods),
        draws=len(scores),
        exhaustive=exact,
        seed=seed,
        market=market.canonical,
        members=compared,
        members_ahead=ahead,
        hindsight=hindsight,
    )


def _shuffles(count: int, draws: int, seed: int) -> Iterator[Sequence[int]]:
    rng = random.Random(seed)
    label = list(range(count))
    for _ in range(draws):
        rng.shuffle(label)
        yield label


def _periods(
    config: UniverseRankConfig,
    symbols: Sequence[Symbol],
    bars: Mapping[Symbol, Sequence[OHLCVBar]],
    days: Sequence[date],
    fill_timing: Literal["next_open", "same_close"],
) -> tuple[_Period, ...]:
    dated = [[(exchange_trading_date(s.exchange, b.timestamp_utc), b) for b in bars[s]] for s in symbols]
    known = [[day for day, _ in series] for series in dated]
    calendar = sorted({day for series in known for day in series})
    starts = dict.fromkeys(period_start(day, config.cadence) for day in days)
    # The first session on which the node may act in each period, and the ranking it acts on.
    trades: list[tuple[int, date]] = []
    for start in starts:
        first = bisect_left(calendar, start)
        acts = max(first, bisect_left(calendar, days[0]))
        if acts - first < config.reconcile_sessions and calendar[acts] <= days[-1]:
            trades.append((acts, start))

    def close(index: int, day: date) -> float | None:
        """The last known close, or None before the listing."""
        count = bisect_right(known[index], day)
        return float(dated[index][count - 1][1].close) if count else None

    def paid(index: int, acts: int) -> float | None:
        """What an order of session `acts` fills at: the next open, or that session's close."""
        if fill_timing == "same_close" or acts + 1 >= len(calendar):
            return close(index, calendar[acts])
        day = calendar[acts + 1]
        at = bisect_left(known[index], day)
        traded = at < len(known[index]) and known[index][at] == day
        return float(dated[index][at][1].open) if traded else close(index, day)

    everyone = range(len(symbols))
    end = bisect_right(calendar, days[-1])
    rows = [[close(i, day) for i in everyone] for day in calendar[:end]]
    marks = [[paid(i, acts) for i in everyone] for acts, _ in trades]
    marks.append([close(i, days[-1]) for i in everyone])
    places = {symbol: index for index, symbol in enumerate(symbols)}
    found: list[_Period] = []
    for turn, (_, start) in enumerate(trades):
        ranking = rank_universe(
            config,
            {
                symbol: [bar.close for _, bar in dated[i][: bisect_left(known[i], start)][-config.closes_needed :]]
                for i, symbol in enumerate(symbols)
            },
        )
        ranked = frozenset(places[item.symbol] for item in ranking if item.rank is not None)
        if len(ranked) < config.candidates_needed:
            ranked = frozenset()
        volatility = {places[item.symbol]: item.volatility for item in ranking}
        found.append(
            _Period(
                order=tuple(places[item.symbol] for item in ranking),
                ranked=ranked,
                eligible=frozenset(
                    places[item.symbol] for item in ranking if item.excluded is None
                )
                & ranked,
                share=tuple(
                    1 / float(size) if (size := volatility[i]) else 0.0 for i in everyone
                ),
                growth=tuple(
                    after / before if before and after else 1.0
                    for before, after in zip(marks[turn], marks[turn + 1], strict=True)
                ),
                closes=tuple(
                    tuple(
                        after / before if before and after else 1.0
                        for before, after in zip(marks[turn], row, strict=True)
                    )
                    for row in rows[
                        trades[turn][0] + 1 : trades[turn + 1][0] + 1 if turn + 1 < len(trades) else end
                    ]
                ),
            )
        )
    return tuple(found)


class _Book:
    """Follows the node's rules from rebalance to rebalance, in multiples of the starting equity."""

    def __init__(
        self,
        config: UniverseRankConfig,
        periods: Sequence[_Period],
        buy_cost: Decimal,
        sell_costs: Sequence[Decimal],
        max_drawdown: Decimal,
    ) -> None:
        self._periods = periods
        self._places = config.top_n
        self._keep = config.keep_rank
        self._buffer = float(config.cash_buffer)
        self._equal = config.weighting == "equal"
        self._tolerance = float(SIZE_TOLERANCE)
        self._buy = 1 - float(buy_cost)
        self._sell = [1 - float(cost) for cost in sell_costs]
        self._floor = 1 - float(max_drawdown)

    def score(self, label: Sequence[int]) -> float:
        """Log return when symbol `label[i]` takes the ranks of symbol i."""
        result, lowest = self._follow(label, by_close=False)
        # Highs between two rebalances matter only for a path that comes near the limit.
        return self._follow(label, by_close=True)[0] if lowest < self._floor * _NEAR_FLOOR else result

    def _follow(self, label: Sequence[int], *, by_close: bool) -> tuple[float, float]:
        """Log return, and the lowest equity at a rebalance over the highest before it."""
        held: dict[int, float] = {}
        idle = peak = lowest = 1.0
        for period in self._periods:
            equity = idle + math.fsum(held.values())
            peak = max(peak, equity)
            lowest = min(lowest, equity / peak)
            if period.ranked:
                may_buy = equity > peak * self._floor
                idle = self._rebalance(period, [label[i] for i in period.order], held, idle, may_buy)
            if by_close:
                for row in period.closes:
                    peak = max(peak, idle + sum([value * row[s] for s, value in held.items()]))
            for symbol in held:
                held[symbol] *= period.growth[symbol]
        return math.log(idle + math.fsum(held.values())), lowest

    def _rebalance(
        self,
        period: _Period,
        order: Sequence[int],
        held: dict[int, float],
        idle: float,
        may_buy: bool,
    ) -> float:
        eligible, places = period.eligible, self._places
        chosen = [s for s in order[: self._keep] if s in held and s in eligible][:places]
        free = places - len(chosen) - sum(symbol not in period.ranked for symbol in held)
        if free > 0:
            for symbol in order:
                if symbol in eligible and symbol not in chosen:
                    chosen.append(symbol)
                    free -= 1
                    if not free:
                        break
        equity = idle + math.fsum(held.values())
        for symbol in [s for s in held if s in period.ranked and s not in chosen]:
            idle += held.pop(symbol) * self._sell[symbol]
        if not chosen:
            return idle
        shares = [1.0] * len(chosen) if self._equal else [period.share[s] for s in chosen]
        if not all(shares):
            shares = [1.0] * len(chosen)
        unit = equity * (1 - self._buffer) * len(chosen) / places / math.fsum(shares)
        wanted: list[tuple[int, float]] = []
        for symbol, share in zip(chosen, shares, strict=True):
            target = unit * share
            change = target - held.get(symbol, 0.0)
            if abs(change) < self._tolerance * target:
                continue
            if change < 0:
                held[symbol] += change
                idle -= change * self._sell[symbol]
            elif may_buy:
                wanted.append((symbol, change))
        spendable = idle - self._buffer * equity
        for symbol, change in wanted:
            spent = min(change, max(0.0, spendable))
            spendable -= spent
            idle -= spent
            if spent:
                held[symbol] = held.get(symbol, 0.0) + spent * self._buy
        return idle


def _ahead_of_market(
    symbols: Sequence[Symbol],
    bars: Mapping[Symbol, Sequence[OHLCVBar]],
    days: Sequence[date],
    market: Symbol,
) -> tuple[int, int]:
    """Members that returned more than the market over their common days, and members compared."""

    def closes(symbol: Symbol) -> dict[date, float]:
        found = {exchange_trading_date(symbol.exchange, b.timestamp_utc): float(b.close) for b in bars[symbol]}
        return {day: found[day] for day in days if day in found}

    base = closes(market)
    ahead = compared = 0
    for symbol in symbols:
        own = closes(symbol)
        common = [day for day in days if day in own and day in base]
        if symbol == market or len(common) < _COMPARED_SESSIONS:
            continue
        first, last = common[0], common[-1]
        compared += 1
        ahead += own[last] / own[first] > base[last] / base[first]
    return ahead, compared


def _tail(ahead: int, compared: int) -> float:
    """Chance that so many members beat the market if each did so with a chance of one half."""
    return sum(math.comb(compared, k) for k in range(ahead, compared + 1)) / float(2**compared)
