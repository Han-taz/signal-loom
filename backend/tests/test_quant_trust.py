"""Known answers, brute-force checks and refusal cases for app.quant.trust."""

from __future__ import annotations

import math
import random
from datetime import date, timedelta
from decimal import Decimal
from itertools import accumulate, pairwise, product
from statistics import NormalDist, fmean, pstdev, variance

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from pydantic import ValidationError

from app.domain.models import OrderSide
from app.quant.models import (
    ConcentrationResult,
    CostLevel,
    DatedValue,
    DeflatedSharpeResult,
    EquityPoint,
    PlaneCell,
    RandomEntryResult,
    Reason,
    Sample,
    SessionPrices,
    TradeFill,
    TradeProfit,
    Verdict,
)
from app.quant.stats import moments, resample, sharpe, trade_profits
from app.quant.trust import (
    block_bootstrap,
    choose_cells,
    cost_stress,
    deflated_sharpe,
    expected_max_sharpe,
    parameter_plane,
    probabilistic_sharpe,
    profit_concentration,
    random_entry,
    sharpe_shape,
    walk_forward,
    walk_forward_folds,
)
from tests.quant_samples import walk, weekdays

D = Decimal
ENOUGH = Sample(closed_trades=30, first_day=date(2020, 1, 1), last_day=date(2021, 12, 31))


def rounded(reference: float) -> Decimal:
    return D(f"{reference:.6g}")


def levels(values: list[Decimal], start: date = date(2020, 1, 1)) -> list[DatedValue]:
    days = weekdays(len(values), start)
    return [DatedValue(day=d, value=v) for d, v in zip(days, values, strict=True)]


def compound(returns: list[Decimal]) -> list[Decimal]:
    out = [D(100)]
    for r in returns:
        out.append(out[-1] * (1 + r))
    return out


# --- Evidence ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("trades", "last_day", "reasons"),
    [
        (30, date(2021, 12, 31), ()),
        (29, date(2021, 12, 31), (Reason.TOO_FEW_TRADES,)),
        (30, date(2021, 12, 30), (Reason.SHORT_HISTORY,)),
        (0, date(2020, 6, 1), (Reason.TOO_FEW_TRADES, Reason.SHORT_HISTORY)),
        (10, date(2027, 12, 31), ()),
        (9, date(2027, 12, 31), (Reason.TOO_FEW_TRADES,)),
        (10, date(2027, 12, 30), (Reason.TOO_FEW_TRADES,)),
    ],
)
def test_a_pass_needs_thirty_trades_in_two_years_or_ten_in_eight(
    trades: int, last_day: date, reasons: tuple[Reason, ...]
) -> None:
    sample = Sample(closed_trades=trades, first_day=date(2020, 1, 1), last_day=last_day)
    strong = [
        CostLevel(multiple=D(m), strategy_return=D(9 - m), benchmark_return=D(1)) for m in (1, 2, 3)
    ]
    result = cost_stress(strong, sample)
    assert result.reasons == reasons
    assert result.verdict is (Verdict.NOT_ENOUGH_DATA if reasons else Verdict.PASS)
    if reasons:
        with pytest.raises(ValidationError):
            type(result).model_validate(
                {**result.model_dump(), "verdict": Verdict.PASS, "reasons": ()}
            )


@pytest.mark.parametrize(
    ("trades", "last_day", "grade"),
    [
        (100, date(2024, 12, 31), Verdict.PASS),
        (99, date(2024, 12, 31), Verdict.WEAK),
        (100, date(2024, 12, 30), Verdict.WEAK),
        (10, date(2027, 12, 31), Verdict.WEAK),
        (29, date(2024, 12, 31), Verdict.FAIL),
    ],
)
def test_sample_grade_follows_the_product_cut_offs(
    trades: int, last_day: date, grade: Verdict
) -> None:
    sample = Sample(closed_trades=trades, first_day=date(2020, 1, 1), last_day=last_day)
    assert sample.grade() is grade


# --- Random entry -----------------------------------------------------------

Trade = tuple[int, int]


def market(values: list[Decimal]) -> list[SessionPrices]:
    """Sessions that open at the last close, so that a trade from open to open earns whole days."""
    return [
        SessionPrices(day=day, open=before, close=after)
        for day, before, after in zip(weekdays(len(values) - 1), values, values[1:], strict=False)
    ]


def fills(
    sessions: list[SessionPrices], trades: list[Trade], *, part: str = "1", cost: str = "0"
) -> list[TradeFill]:
    """Buys `part` of the cash at the open of one session and sells at the open of a later one."""
    cash, found = D(1000), []
    for start, end in trades:
        bought, sold = sessions[start], sessions[end] if end < len(sessions) else None
        rate, spent = D(cost), cash * D(part)
        quantity = spent / (1 + rate) / bought.open
        cash -= spent
        found.append(
            TradeFill(
                day=bought.day, symbol="X", side=OrderSide.BUY, quantity=quantity,
                price=bought.open, costs=quantity * bought.open * rate,
            )
        )
        if sold is not None:
            amount = quantity * sold.open
            cash += amount * (1 - rate)
            found.append(
                TradeFill(
                    day=sold.day, symbol="X", side=OrderSide.SELL, quantity=quantity,
                    price=sold.open, costs=amount * rate,
                )
            )
    return found


def lucky(
    sessions: list[SessionPrices], trades: list[TradeFill], *, draws: int = 2000, seed: int = 0,
    cash: int = 1000,
) -> RandomEntryResult:
    return random_entry(
        sessions, trades, cash=D(cash), first=1, at_open=True, slippage=D(0), closed_trades=40,
        draws=draws, seed=seed,
    )


def test_random_entry_known_answer_is_one_in_four() -> None:
    sessions = market(compound([D(0), D(0), D(0), D("0.1"), D(0), D(0)]))
    result = lucky(sessions, fills(sessions, [(3, 4)], cost="0.003"))
    assert result.exhaustive and result.draws == 4
    assert result.p_value.value == D("0.25")
    assert result.strategy_return.value == rounded(1.1 / 1.003 * 0.997 - 1)
    assert result.random_median.value == rounded(1 / 1.003 * 0.997 - 1)
    assert Reason.TOO_FEW_PLACEMENTS in result.reasons


def test_the_judged_return_is_the_return_of_the_account() -> None:
    """Scaling in, a part sold, a limit fill under the open and a position that is still open."""
    sessions = [
        SessionPrices(day=day, open=before * D("1.004"), close=after)
        for day, before, after in zip(weekdays(600), walk(600, seed=7), walk(601, seed=7)[1:], strict=True)
    ]
    cash, held, found = D(100_000), D(0), []

    def trade(day: int, side: OrderSide, quantity: str, price: Decimal) -> None:
        nonlocal cash, held
        size, costs = D(quantity), D(quantity) * price * D("0.002")
        cash += (-size * price if side is OrderSide.BUY else size * price) - costs
        held += size if side is OrderSide.BUY else -size
        found.append(
            TradeFill(day=sessions[day].day, symbol="X", side=side, quantity=size, price=price, costs=costs)
        )

    trade(20, OrderSide.BUY, "3", sessions[20].open)
    trade(25, OrderSide.BUY, "2", sessions[25].open * D("0.97"))
    trade(40, OrderSide.SELL, "4", sessions[40].open)
    trade(44, OrderSide.SELL, "1", sessions[44].open)
    trade(300, OrderSide.BUY, "5", sessions[300].open)
    final = cash + held * sessions[-1].close
    assert lucky(sessions, found, cash=100_000).strategy_return.value == rounded(float(final / 100_000 - 1))


def test_constant_returns_give_p_one_and_no_verdict() -> None:
    sessions = market([D(100) * D("1.001") ** i for i in range(601)])
    result = lucky(sessions, fills(sessions, [(9, 40), (90, 99)]))
    assert result.p_value.value == D("1")
    assert result.verdict is Verdict.NOT_ENOUGH_DATA
    assert result.reasons == (Reason.DEGENERATE_BASELINE,)


def test_an_all_zero_baseline_is_not_a_pass() -> None:
    """A prototype claimed "better than 99% of random" when every random path returned zero."""
    sessions = market([D(100)] * 601)
    result = lucky(sessions, fills(sessions, [(9, 40)], cost="0.001"))
    assert result.random_low.value == result.random_high.value
    assert result.verdict is Verdict.NOT_ENOUGH_DATA
    assert Reason.DEGENERATE_BASELINE in result.reasons


def test_always_invested_and_never_invested_have_nothing_to_compare() -> None:
    sessions = market(walk(601, seed=5))
    always = lucky(sessions, fills(sessions, [(1, 600)]))
    assert always.verdict is Verdict.NOT_ENOUGH_DATA
    assert Reason.DEGENERATE_BASELINE in always.reasons
    never = lucky(sessions, [])
    assert never.reasons == (Reason.NO_HOLDING_RUNS,)
    assert never.p_value.value is None


def brute_force_p(returns: list[int], trades: list[Trade], parts: list[int]) -> float:
    """Exact p from a different angle: label every session, keep labelings that spell the trades."""
    n = len(returns)
    lengths = [end - start + 1 for start, end in trades]

    def value(starts: tuple[int, ...]) -> float:
        total = 1.0
        for start, length, part in zip(starts, lengths, parts, strict=True):
            grown = 1.0
            # Sold at the open of its last session, so that session earns nothing.
            for bar in range(start, start + length - 1):
                grown *= 1 + returns[bar] / 1000
            total *= 1 + part / 100 * (grown * 0.998 / 1.002 - 1)
        return total

    actual = value(tuple(start for start, _ in trades))
    seen = beaten = 0
    for starts in product(range(1, n), repeat=len(trades)):
        bars = [b for s, length in zip(starts, lengths, strict=True) for b in range(s, s + length)]
        if len(set(bars)) == len(bars) and max(bars) < n:
            seen += 1
            beaten += value(starts) >= actual - 1e-11
    return beaten / seen


@settings(max_examples=60, deadline=None)
@given(
    st.lists(st.integers(-90, 90), min_size=9, max_size=12),
    st.integers(1, 2),
    st.integers(1, 2),
    st.integers(1, 100),
)
def test_exhaustive_p_matches_brute_force(
    returns: list[int], first: int, second: int, part: int
) -> None:
    sessions = market(compound([D(r) / 1000 for r in returns]))
    trades = [(1, 1 + first), (5, 5 + second)]
    result = lucky(
        sessions, fills(sessions, trades, part=str(D(part) / 100), cost="0.002")
    )
    assert result.exhaustive
    assert result.p_value.value == rounded(brute_force_p(returns, trades, [part, part]))


def test_sampled_p_converges_to_the_exact_p() -> None:
    sessions = market(walk(31, seed=9))
    trades = fills(sessions, [(3, 6), (9, 11), (20, 24)])
    exact = lucky(sessions, trades, draws=100_000)
    assert exact.exhaustive
    sampled = lucky(sessions, trades, draws=5_000)
    assert not sampled.exhaustive
    assert exact.p_value.value is not None and sampled.p_value.value is not None
    p = float(exact.p_value.value)
    error = 4 * math.sqrt(p * (1 - p) / 5_000)
    assert float(sampled.p_value.value) == pytest.approx(p, abs=error)


def test_random_entry_rarely_passes_strategies_without_skill() -> None:
    """Calibration: with random timing, p <= 0.05 should happen about one time in twenty."""
    rng = random.Random(4)
    sessions = market(walk(541, seed=31))
    passes = 0
    for trial in range(200):
        points = sorted(rng.sample(range(1, len(sessions)), 20))
        trades = list(zip(points[::2], points[1::2], strict=True))
        result = lucky(sessions, fills(sessions, trades), draws=199, seed=trial)
        passes += result.verdict is Verdict.PASS
    assert 2 <= passes <= 20


def test_perfect_timing_passes_and_the_seed_fixes_the_answer() -> None:
    returns = [D("0.01") if i % 9 < 3 else D("-0.004") for i in range(540)]
    sessions = market(compound(returns))
    trades = fills(sessions, [(i, i + 3) for i in range(9, 540, 9)], cost="0.0005")
    first, again = (lucky(sessions, trades, seed=3) for _ in range(2))
    assert first == again
    assert first.verdict is Verdict.PASS
    assert first.p_value.value == rounded(1 / 2001)


def test_the_drawn_distribution_shows_the_same_share_as_p() -> None:
    sessions = market(walk(901, seed=11))
    result = lucky(sessions, fills(sessions, [(40, 60), (200, 230)], cost="0.001"))
    bins, own = result.distribution, result.strategy_return.value
    assert own is not None and result.p_value.value is not None
    assert sum(item.count for item in bins) == result.draws
    assert all(before.high == after.low for before, after in pairwise(bins))
    as_good = sum(item.count for item in bins if item.low >= own)
    assert rounded((1 + as_good) / (result.draws + 1)) == result.p_value.value

    shuffled = block_bootstrap(levels(walk(900, seed=12)), periods_per_year=252, closed_trades=40)
    losing = sum(item.count for item in shuffled.distribution if item.high <= 0)
    assert rounded(losing / shuffled.draws) == shuffled.losing_share.value


def test_a_baseline_without_spread_draws_nothing() -> None:
    sessions = market([D(100)] * 601)
    assert lucky(sessions, fills(sessions, [(9, 40)], cost="0.001")).distribution == ()


def test_random_entry_rejects_a_fill_on_an_unknown_day() -> None:
    sessions = market(walk(50, seed=5))
    weekend = TradeFill(day=date(2020, 1, 4), symbol="X", side=OrderSide.BUY, quantity=D(1), price=D(1))
    with pytest.raises(ValueError, match="not on the given sessions"):
        lucky(sessions, [weekend])


# --- Concentration ----------------------------------------------------------


def concentrated(*profits: str, open_profit: str | None = None, evidence: Sample = ENOUGH) -> ConcentrationResult:
    """An account of 1,000 whose trades end on consecutive days with these profits."""
    days = weekdays(len(profits) + 2)
    trades = [
        TradeProfit(symbol="X", opened=day, closed=after, pnl=D(p))
        for day, after, p in zip(days, days[1:], profits, strict=False)
    ]
    if open_profit is not None:
        trades.append(TradeProfit(symbol="X", opened=days[-2], closed=None, pnl=D(open_profit)))
    values = [D(1000), *accumulate((trade.pnl for trade in trades), initial=D(1000))]
    points = [
        EquityPoint(day=day, value=value, cash=value)
        for day, value in zip(weekdays(len(values)), values, strict=True)
    ]
    return profit_concentration(points, trades, evidence)


@pytest.mark.parametrize(
    ("profits", "verdict", "share", "without", "behind"),
    [
        (("50", "50"), Verdict.PASS, "0.5", "0.05", 2),
        (("51", "49"), Verdict.WEAK, "0.51", "0.049", 2),
        # The case of the first user test: 88% from one trade, and the best two exceed all of it.
        (("88", "20", "-8"), Verdict.WEAK, "0.88", "0.012", 2),
        (("100", "10", "-10"), Verdict.FAIL, "1", "0", 1),
        (("120", "-20"), Verdict.FAIL, "1.2", "-0.02", 1),
        (("120", "-120"), Verdict.FAIL, None, "-0.12", 0),
        (("10", "-20"), Verdict.FAIL, None, "-0.02", 0),
    ],
)
def test_one_trade_may_not_carry_the_whole_profit(
    profits: tuple[str, ...], verdict: Verdict, share: str | None, without: str, behind: int
) -> None:
    result = concentrated(*profits)
    assert result.verdict is verdict
    assert result.best_trade_share.value == (D(share) if share else None)
    assert result.return_without_best_trade.value == D(without)
    assert result.trades_behind_profit == behind
    assert (result.reasons == (Reason.NO_PROFIT,)) is (share is None)


def test_an_open_position_counts_as_a_trade() -> None:
    result = concentrated("5", "5", open_profit="90")
    assert (result.verdict, result.trades) == (Verdict.WEAK, 3)
    assert result.best_trade is not None and result.best_trade.closed is None


def test_a_short_record_can_fail_concentration_but_not_pass_it() -> None:
    short = Sample(closed_trades=3, first_day=date(2020, 1, 1), last_day=date(2020, 6, 1))
    assert concentrated("1", "1", "1", evidence=short).verdict is Verdict.NOT_ENOUGH_DATA
    assert concentrated("9", "-1", evidence=short).verdict is Verdict.FAIL
    assert concentrated(evidence=short).reasons[0] is Reason.NO_FILLS


def test_the_best_days_are_reported_beside_the_best_trade() -> None:
    result = concentrated("10", "10", "10", "10", "10", "10", "40")
    assert result.best_days == 5
    assert result.best_days_share.value == D("0.8")
    assert result.return_without_best_days.value == D("0.02")


def test_trade_profits_add_up_to_the_account() -> None:
    day = weekdays(5)
    found = trade_profits(
        [
            TradeFill(day=day[0], symbol="A", side=OrderSide.BUY, quantity=D(2), price=D(10), costs=D(1)),
            TradeFill(day=day[1], symbol="B", side=OrderSide.BUY, quantity=D(4), price=D(5), costs=D(1)),
            TradeFill(day=day[2], symbol="A", side=OrderSide.SELL, quantity=D(2), price=D(13), costs=D(1)),
            TradeFill(day=day[3], symbol="B", side=OrderSide.SELL, quantity=D(1), price=D(8), costs=D(1)),
        ],
        {"B": D(9)},
    )
    assert [(t.symbol, t.closed, t.pnl) for t in found] == [("A", day[2], D(4)), ("B", None, D(13))]


# --- Bootstrap --------------------------------------------------------------


def test_bootstrap_interval_collapses_when_order_cannot_matter() -> None:
    steady = levels([D(100) * D("1.001") ** i for i in range(600)])
    constant = block_bootstrap(steady, periods_per_year=252, closed_trades=40, draws=50)
    whole = block_bootstrap(
        levels(walk(600, seed=5)), periods_per_year=252, closed_trades=40, draws=50, block=599
    )
    for result in (constant, whole):
        assert result.cagr.low == result.cagr.value == result.cagr.high
        assert result.reasons == (Reason.DEGENERATE_BASELINE,)
    assert constant.max_drawdown.high == D("0")
    # Rotating the path keeps its return but moves its drawdown.
    assert whole.max_drawdown.low != whole.max_drawdown.high


def test_single_day_blocks_match_the_normal_approximation() -> None:
    curve = levels(walk(600, seed=5))
    logs = [
        math.log(float(b.value / a.value)) for a, b in pairwise(curve)
    ]
    result = block_bootstrap(curve, periods_per_year=252, closed_trades=40, block=1, draws=4000)
    spread = pstdev(logs) * math.sqrt(len(logs))
    for found, z in ((result.cagr.low, -1.645), (result.cagr.value, 0), (result.cagr.high, 1.645)):
        assert found is not None
        growth = math.log1p(float(found)) * len(logs) / 252
        assert growth == pytest.approx(sum(logs) + z * spread, abs=0.08 * spread)
    chance_of_loss = NormalDist(sum(logs), spread).cdf(0)
    assert result.losing_share.value is not None
    assert float(result.losing_share.value) == pytest.approx(chance_of_loss, abs=0.03)


def test_resampled_paths_are_whole_circular_blocks() -> None:
    values = [float(i) for i in range(10)]
    for path in resample(values, 4, 20, seed=1):
        assert len(path) == 10
        for start in (0, 4, 8):
            block = path[start : start + 4]
            assert all((b - a) % 10 == 1 for a, b in pairwise(block))


def test_bootstrap_is_seeded_and_grades_by_the_share_of_losing_paths() -> None:
    def graded(drift: int) -> Verdict:
        curve = levels(walk(700, seed=5, drift=drift))
        first = block_bootstrap(curve, periods_per_year=252, closed_trades=40, draws=300, seed=2)
        assert first == block_bootstrap(
            curve, periods_per_year=252, closed_trades=40, draws=300, seed=2
        )
        return first.verdict

    assert graded(12) is Verdict.PASS
    assert graded(-12) is Verdict.FAIL
    few = block_bootstrap(levels(walk(40, seed=5)), periods_per_year=252, closed_trades=40)
    assert few.verdict is Verdict.NOT_ENOUGH_DATA and few.cagr.value is None


# --- Walk-forward -----------------------------------------------------------


def test_folds_step_by_the_test_period_and_drop_a_short_tail() -> None:
    folds = walk_forward_folds(date(2016, 1, 1), date(2025, 12, 31))
    assert len(folds) == 7
    assert folds[0].test_start == date(2019, 1, 1) and folds[-1].test_end == date(2026, 1, 1)
    assert all(a.test_end == b.test_start for a, b in pairwise(folds))
    assert len(walk_forward_folds(date(2016, 1, 1), date(2025, 12, 30))) == 6
    leap = walk_forward_folds(date(2016, 2, 29), date(2022, 3, 1))
    assert all(a.test_end == b.test_start for a, b in pairwise(leap))


def grid(count: int = 1500) -> dict[str, list[DatedValue]]:
    return {f"c{i}": levels(walk(count, seed=100 + i)) for i in range(5)}


def test_future_bars_never_change_an_earlier_choice() -> None:
    cells = grid()
    folds = walk_forward_folds(cells["c0"][0].day, cells["c0"][-1].day)
    assert len(folds) == 2
    before = choose_cells(cells, folds, periods_per_year=252)
    for i, fold in enumerate(folds):
        changed = {
            name: [
                p if p.day < fold.test_start else p.model_copy(update={"value": p.value * (n + 2)})
                for p in curve
            ]
            for n, (name, curve) in enumerate(cells.items())
        }
        after = choose_cells(changed, folds, periods_per_year=252)
        assert after[: i + 1] == before[: i + 1]
        if i + 1 < len(folds):
            assert after[i + 1 :] != before[i + 1 :]


def test_choice_is_the_best_training_sharpe_whatever_the_order() -> None:
    cells = grid()
    folds = walk_forward_folds(cells["c0"][0].day, cells["c0"][-1].day)
    chosen = choose_cells(cells, folds, periods_per_year=252)
    assert chosen == choose_cells(dict(reversed(cells.items())), folds, periods_per_year=252)
    for choice in chosen:
        ratios: dict[str, float] = {}
        for name, curve in cells.items():
            inside = [
                float(p.value) for p in curve if choice.fold.train_start <= p.day < choice.fold.test_start
            ]
            r = [b / a - 1 for a, b in pairwise(inside)]
            ratios[name] = fmean(r) / math.sqrt(variance(r)) * math.sqrt(252)
        winner = max(ratios, key=ratios.__getitem__)
        assert (choice.cell_id, choice.train_sharpe.value) == (winner, rounded(ratios[winner]))
    tied = choose_cells({"z": cells["c1"], "a": cells["c1"]}, folds, periods_per_year=252)
    assert {choice.cell_id for choice in tied} == {"a"}


def test_walk_forward_joins_test_windows_and_compares_sharpe() -> None:
    cells = {"only": levels(walk(1500, seed=5, drift=8))}
    folds = walk_forward_folds(cells["only"][0].day, cells["only"][-1].day)
    chosen = choose_cells(cells, folds, periods_per_year=252)
    curves = [
        [p for p in cells["only"] if f.test_start - timedelta(days=4) < p.day < f.test_end]
        for f in folds
    ]
    curves = [
        [p for i, p in enumerate(c) if i + 1 >= len(c) or c[i + 1].day >= f.test_start]
        for c, f in zip(curves, folds, strict=True)
    ]
    result = walk_forward(chosen, curves, periods_per_year=252, closed_trades=40)
    assert result.verdict is Verdict.PASS
    whole = [p for p in cells["only"] if p.day < folds[-1].test_end]
    base = [p for p in whole if p.day < folds[0].test_start][-1]
    assert result.test_curve[-1].value == rounded(float(whole[-1].value / base.value) - 1)
    train = fmean(float(c.train_sharpe.value or 0) for c in chosen)
    assert result.test_sharpe.value is not None
    assert result.efficiency.value is not None
    assert float(result.efficiency.value) == pytest.approx(
        float(result.test_sharpe.value) / train, rel=1e-5
    )
    outside = [curves[1], curves[0]]
    with pytest.raises(ValueError, match="leaves its test window"):
        walk_forward(chosen, outside, periods_per_year=252, closed_trades=40)


def test_walk_forward_without_an_eligible_cell_is_not_enough_data() -> None:
    cells = {"flat": levels([D(100)] * 1500)}
    folds = walk_forward_folds(cells["flat"][0].day, cells["flat"][-1].day)
    chosen = choose_cells(cells, folds, periods_per_year=252)
    assert chosen[0].cell_id is None
    result = walk_forward(chosen, [[], []], periods_per_year=252, closed_trades=40)
    assert result.reasons == (Reason.NO_ELIGIBLE_CELL,)
    with pytest.raises(ValueError):
        walk_forward([], [], periods_per_year=252, closed_trades=40)


# --- Parameter plane --------------------------------------------------------


def plane(rows: list[list[str]]) -> list[PlaneCell]:
    return [
        PlaneCell(row=r, column=c, sharpe=None if s == "-" else D(s))
        for r, row in enumerate(rows)
        for c, s in enumerate(row)
    ]


@pytest.mark.parametrize(
    ("rows", "ratio", "verdict"),
    [
        ([["1", "1.1", "0.9"], ["1", "1.2", "1"], ["0.8", "1", "1"]], "0.833333", Verdict.PASS),
        ([["0.6", "0.7", "0.7"], ["-", "1.2", "0.8"], ["0.7", "0.7", "0.7"]], "0.583333", Verdict.WEAK),
        ([["0.8", "0.8", "0.8"], ["0.8", "1", "0.8"], ["0.6", "0.6", "0.6"]], "0.8", Verdict.PASS),
        ([["0.7", "0.7", "0.7"], ["0.7", "1", "0.7"], ["0.7", "0.7", "0.7"]], "0.7", Verdict.PASS),
        ([["0.4", "0.4", "0.4"], ["0.4", "1", "0.4"], ["0.4", "0.4", "0.3"]], "0.4", Verdict.WEAK),
        ([["0", "0.1", "0"], ["0.1", "2", "0.1"], ["0", "0.1", "0"]], "0.025", Verdict.FAIL),
        ([["-1", "-1", "-1"], ["-1", "-0.1", "-1"], ["-1", "-1", "-1"]], None, Verdict.FAIL),
    ],
)
def test_parameter_plane_separates_plateaus_from_peaks(
    rows: list[list[str]], ratio: str | None, verdict: Verdict
) -> None:
    result = parameter_plane(plane(rows), (1, 1), ENOUGH)
    assert result.neighbour_ratio.value == (None if ratio is None else D(ratio))
    assert result.verdict is verdict
    assert not result.chosen_on_edge


def test_parameter_plane_refuses_dead_parameters_and_lonely_cells() -> None:
    dead = parameter_plane(plane([["1.5"] * 3] * 3), (1, 1), ENOUGH)
    assert dead.reasons == (Reason.DEGENERATE_BASELINE,)
    lonely = parameter_plane(plane([["1", "1.2", "1.1"]]), (0, 0), ENOUGH)
    assert lonely.verdict is Verdict.PASS
    lonely = parameter_plane(plane([["1", "1.2"]]), (0, 1), ENOUGH)
    assert lonely.reasons == (Reason.TOO_FEW_NEIGHBOURS,) and lonely.chosen_on_edge
    with pytest.raises(ValueError):
        parameter_plane(plane([["1"]]), (3, 3), ENOUGH)
    with pytest.raises(ValueError):
        parameter_plane(plane([["1"]]) * 2, (0, 0), ENOUGH)


def test_one_parameter_uses_the_nearest_four_cells_of_its_line() -> None:
    row = [["0.1", "0.8", "0.6", "1", "0.7", "0.9", "0.1"]]
    across = parameter_plane(plane(row), (0, 3), ENOUGH)
    down = parameter_plane(plane([[cell] for cell in row[0]]), (3, 0), ENOUGH)
    for result in (across, down):
        assert result.neighbour_ratio.value == D("0.75")
        assert result.neighbour_ratio.sample == 4
        assert result.verdict is Verdict.PASS and not result.chosen_on_edge
    assert parameter_plane(plane(row), (0, 0), ENOUGH).chosen_on_edge


# --- Cost stress ------------------------------------------------------------


@pytest.mark.parametrize(
    ("returns", "break_even", "reason", "verdict"),
    [
        (("0.09", "0.03", "-0.03"), "2.5", None, Verdict.PASS),
        (("0.03", "-0.01", "-0.05"), "1.75", None, Verdict.WEAK),
        (("0.09", "0.08", "0.07"), None, Reason.ABOVE_TESTED_RANGE, Verdict.PASS),
        (("-0.01", "-0.02", "-0.03"), None, Reason.BELOW_TESTED_RANGE, Verdict.FAIL),
    ],
)
def test_cost_stress_finds_the_break_even_multiple(
    returns: tuple[str, ...], break_even: str | None, reason: Reason | None, verdict: Verdict
) -> None:
    stressed = [
        CostLevel(multiple=D(m), strategy_return=D(r), benchmark_return=D("0.05"))
        for m, r in enumerate(returns, start=1)
    ]
    result = cost_stress(list(reversed(stressed)), ENOUGH)
    assert result.break_even_multiple.value == (None if break_even is None else D(break_even))
    assert result.break_even_multiple.missing_reason is reason
    assert result.verdict is verdict


def test_cost_grade_uses_the_return_and_the_benchmark_lead_is_reported_beside_it() -> None:
    levels_ = [
        CostLevel(multiple=D(m), strategy_return=D(r), benchmark_return=D("0.05"))
        for m, r in ((1, "0.07"), (2, "0.03"), (3, "0.01"))
    ]
    result = cost_stress(levels_, ENOUGH)
    assert result.verdict is Verdict.PASS
    assert result.benchmark_break_even_multiple.value == D("1.5")
    assert [r.value for r in result.returns] == [D("0.07"), D("0.03"), D("0.01")]
    with pytest.raises(ValueError, match="2x costs"):
        cost_stress([levels_[0], levels_[2]], ENOUGH)


def test_cost_stress_refuses_a_strategy_costs_do_not_touch() -> None:
    idle = [
        CostLevel(multiple=D(m), strategy_return=D("0.1"), benchmark_return=D(0)) for m in (1, 2, 3)
    ]
    assert cost_stress(idle, ENOUGH).reasons == (Reason.DEGENERATE_BASELINE,)
    with pytest.raises(ValueError):
        cost_stress(idle[1:], ENOUGH)
    with pytest.raises(ValueError):
        cost_stress(idle[:1], ENOUGH)


# --- Deflated Sharpe --------------------------------------------------------


# Bailey and Lopez de Prado (2014), "A Numerical Example", pages 9 and 10 of
# https://www.davidhbailey.com/dhbpapers/deflated-sharpe.pdf: annual Sharpe 2.5, V 1/2, 250 days a
# year, T 1250. The paper prints SR0 0.1132 and DSR 0.9004, 0.9505 and 0.9505. More digits: scipy.
@pytest.mark.parametrize(
    ("trials", "skewness", "kurtosis", "printed", "reference"),
    [
        (100, -3, 10, "0.9004", 0.9003968344),
        (46, -3, 10, "0.9505", 0.9505017069),
        (88, 0, 3, "0.9505", 0.9504908167),
    ],
)
def test_deflated_sharpe_reproduces_the_published_example(
    trials: int, skewness: float, kurtosis: float, printed: str, reference: float
) -> None:
    threshold = expected_max_sharpe(0.5 / 250, trials)
    if trials == 100:
        assert f"{threshold:.4f}" == "0.1132"
    found = probabilistic_sharpe(2.5 / math.sqrt(250), threshold, 1250, skewness, kurtosis)
    assert found is not None
    assert f"{found:.4f}" == printed
    assert found == pytest.approx(reference, abs=1e-9)


TRIALS = [D(str((-1) ** i * (i % 7 + 1) / 1000 + 0.0004)) for i in range(12)]


def judged(curve: list[DatedValue], trials: list[Decimal]) -> DeflatedSharpeResult:
    sample = Sample(closed_trades=40, first_day=curve[0].day, last_day=curve[-1].day)
    return deflated_sharpe(sharpe_shape(curve), trials, sample)


def test_deflated_sharpe_on_a_curve_matches_scipy() -> None:
    result = judged(levels(walk(300, seed=7)), TRIALS)
    assert result.sharpe.value == rounded(0.06505228424)
    assert result.probabilistic.value == rounded(0.8690921321)
    assert result.threshold.value == rounded(0.007007985317)
    assert result.deflated.value == rounded(0.8416413737)
    assert result.reasons == (Reason.SHORT_HISTORY,)


def test_few_trials_hide_the_deflated_value_and_cap_the_verdict() -> None:
    curve = levels(walk(600, seed=5, drift=12))
    alone = judged(curve, TRIALS[:1])
    assert alone.verdict is Verdict.PASS and alone.deflated.value is None
    several = judged(curve, TRIALS[:9])
    assert several.deflated.missing_reason is Reason.TOO_FEW_TRIALS
    assert several.verdict is Verdict.WEAK and several.reasons == (Reason.TOO_FEW_TRIALS,)
    assert judged(curve, TRIALS[:10]).deflated.value is not None
    same = judged(curve, [D("0.05")] * 12)
    assert same.verdict is Verdict.NOT_ENOUGH_DATA
    assert same.reasons == (Reason.DEGENERATE_BASELINE,)
    flat = judged(levels([D(1)] * 600), TRIALS)
    assert flat.reasons == (Reason.ZERO_VARIANCE,)


def test_deflation_stops_the_best_of_many_lucky_strategies() -> None:
    """Calibration: pick the best of 20 skill-free records and count confident verdicts."""
    rng = random.Random(8)
    plain = deflated = 0
    for _ in range(200):
        records = [[rng.gauss(0, 0.01) for _ in range(120)] for _ in range(20)]
        ratios = [sharpe(r) or 0.0 for r in records]
        best = max(ratios)
        shape = moments(records[ratios.index(best)])
        assert shape is not None
        threshold = expected_max_sharpe(variance(ratios), len(ratios))
        plain += (probabilistic_sharpe(best, 0, 120, *shape) or 0) >= 0.95
        deflated += (probabilistic_sharpe(best, threshold, 120, *shape) or 0) >= 0.95
    assert plain > 100
    assert deflated < 20
