"""Known answers, independent references and properties for app.quant.stats and portfolio."""

from __future__ import annotations

import math
from datetime import date, timedelta
from decimal import Decimal
from itertools import permutations

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from pydantic import ValidationError

from app.domain.models import Currency, OrderSide
from app.quant.models import (
    DatedValue,
    EquityPoint,
    PerformanceStats,
    Reason,
    SeriesPoint,
    Sleeve,
    StatValue,
    TradeFill,
)
from app.quant.portfolio import analyze_portfolio
from app.quant.returns import common_returns, on_sessions, returns_of, underwater
from app.quant.stats import (
    annual_growth,
    beta_alpha,
    drawdown_report,
    growth,
    monthly_returns,
    performance,
    rolling_beta,
    rolling_sharpe,
    sharpe,
    sortino,
    to_stat,
    trade_distribution,
)
from tests.quant_samples import walk, weekdays

D = Decimal
SAMPLE = (0.01, 0.02, -0.01, 0.0)


def levels(values: list[Decimal]) -> list[DatedValue]:
    return [
        DatedValue(day=d, value=v) for d, v in zip(weekdays(len(values)), values, strict=True)
    ]


def equity(values: list[Decimal], cash: Decimal = Decimal(0)) -> list[EquityPoint]:
    days = weekdays(len(values))
    return [EquityPoint(day=d, value=v, cash=cash) for d, v in zip(days, values, strict=True)]


def rounded(reference: float) -> Decimal:
    return D(f"{reference:.6g}")


# --- Exit -------------------------------------------------------------------


@pytest.mark.parametrize("bad", [math.nan, math.inf, -math.inf])
def test_to_stat_rejects_values_json_cannot_carry(bad: float) -> None:
    assert to_stat(bad) is None


def test_to_stat_rounds_to_six_significant_digits_in_plain_notation() -> None:
    cases = [(0.1 + 0.2, "0.3"), (1234567.0, "1234570"), (-0.0, "0"), (0.000012345678, "0.0000123457")]
    assert [str(to_stat(x)) for x, _ in cases] == [text for _, text in cases]


def test_models_refuse_floats_and_unexplained_gaps() -> None:
    with pytest.raises(ValidationError):
        StatValue(value=0.1, sample=1)  # a float on purpose
    with pytest.raises(ValidationError):
        StatValue(value=None, sample=1)
    with pytest.raises(ValidationError):
        SeriesPoint(day=date(2020, 1, 1), value=D("1"), missing_reason=Reason.NOT_FINITE)
    with pytest.raises(ValidationError):
        StatValue(value=D("NaN"), sample=1)


def test_statistics_survive_a_json_round_trip_as_strings() -> None:
    report = performance(equity(walk(80, seed=7)), periods_per_year=252)
    text = report.model_dump_json()
    assert PerformanceStats.model_validate_json(text) == report
    assert f'"value":"{report.sharpe.value}"' in text


# --- Known answers ----------------------------------------------------------


def test_sharpe_and_sortino_known_answers() -> None:
    daily = sharpe(SAMPLE)
    downside = sortino(SAMPLE)
    assert daily is not None and downside is not None
    assert daily == pytest.approx(0.387298, abs=1e-6)
    assert daily * math.sqrt(252) == pytest.approx(6.14817, abs=1e-5)
    assert downside * math.sqrt(252) == pytest.approx(15.8745, abs=1e-4)


def test_beta_is_two_and_alpha_zero_when_the_market_moves_half_as_much() -> None:
    fitted = beta_alpha(SAMPLE, [r / 2 for r in SAMPLE])
    assert fitted == pytest.approx((2.0, 0.0), abs=1e-12)


def test_drawdown_and_calmar_known_answers() -> None:
    curve = levels([D(100), D(120), D(90), D(110)])
    outcome = returns_of(curve)
    assert not isinstance(outcome, Reason)
    cagr = annual_growth(growth(outcome.values), 3, 3)
    assert cagr == pytest.approx(0.1)
    report = drawdown_report(curve)
    assert report.max_drawdown.value == D("0.25")
    assert cagr is not None and cagr / 0.25 == pytest.approx(0.4)
    days = [point.day for point in curve]
    assert (report.peak_day, report.trough_day, report.recovered_day) == (days[1], days[2], None)
    assert report.longest_underwater_sessions == 2
    assert [str(p.value) for p in report.curve] == ["0", "0", "-0.25", "-0.0833333"]


def test_exposure_is_half_with_half_cash_and_one_round_trip_a_year_is_turnover_one() -> None:
    points = equity([D(100)] * 253, cash=D(50))
    trip = [
        TradeFill(day=points[5].day, symbol="A", side=OrderSide.BUY, quantity=D(1), price=D(100)),
        TradeFill(day=points[9].day, symbol="A", side=OrderSide.SELL, quantity=D(1), price=D(100)),
    ]
    report = performance(points, periods_per_year=252, fills=trip)
    assert report.exposure.value == D("0.5")
    assert report.turnover.value == D("1")
    # Building a position is not turnover: only the smaller side counts.
    building = [trip[0].model_copy(update={"quantity": D(3)}), trip[1]]
    assert performance(points, periods_per_year=252, fills=building).turnover.value == D("1")
    outside = [f.model_copy(update={"day": date(2030, 1, 1)}) for f in trip]
    assert performance(points, periods_per_year=252, fills=outside).turnover.value == D("0")


# Computed with numpy 2.5.5, scipy 1.18.1 and pandas 3.1.2 on the same integer-built paths.
def test_performance_matches_numpy_and_scipy() -> None:
    report = performance(
        equity(walk(300, seed=7)),
        periods_per_year=252,
        risk_free_annual=D("0.02"),
        benchmark=levels(walk(300, seed=11, drift=1)),
    )
    expected = {
        "total_return": 0.140344,
        "cagr": 0.1170442447,
        "volatility": 0.1134121202,
        "sharpe": 0.8563250031,
        "sortino": 1.269717834,
        "max_drawdown": 0.06085090861,
        "calmar": 1.923459278,
        "beta": 0.02588739475,
        "alpha": 0.09950228049,
        "skewness": -0.01004418609,
        "kurtosis": 1.843088306,
    }
    for name, reference in expected.items():
        assert getattr(report, name).value == rounded(reference), name
    assert report.sharpe.low is not None and report.sharpe.high is not None
    assert report.sharpe.value is not None
    assert report.sharpe.low < report.sharpe.value < report.sharpe.high
    # Lo (2002): the standard error of an annual Sharpe near 1 over 299 days is about 0.92.
    assert float(report.sharpe.high - report.sharpe.low) == pytest.approx(2 * 1.96 * 0.92, rel=0.2)


def test_rolling_statistics_match_pandas() -> None:
    own, market = levels(walk(300, seed=7)), levels(walk(300, seed=11, drift=1))
    ratios = rolling_sharpe(own, window=60, periods_per_year=252)
    assert len(ratios) == 240
    assert ratios[0].day == own[60].day and ratios[-1].day == own[-1].day
    assert ratios[0].value == rounded(0.2487184962)
    assert ratios[-1].value == rounded(0.2961038567)
    assert rolling_beta(own, market, window=60)[-1].value == rounded(0.2046767812)
    with pytest.raises(ValueError):
        rolling_sharpe(own, window=59, periods_per_year=252)


# --- Undefined statistics ---------------------------------------------------


def test_short_and_flat_curves_give_reasons_instead_of_numbers() -> None:
    short = performance(equity(walk(60, seed=7)), periods_per_year=252)
    assert short.sharpe.missing_reason is Reason.TOO_FEW_RETURNS
    assert short.cagr.value is None
    assert short.max_drawdown.value is not None

    enough = performance(equity(walk(61, seed=7)), periods_per_year=252)
    assert enough.sharpe.value is not None
    assert enough.beta.missing_reason is Reason.NO_BENCHMARK
    assert enough.turnover.missing_reason is Reason.NO_FILLS

    flat = performance(
        equity([D(100)] * 100), periods_per_year=252, benchmark=levels([D(5)] * 100)
    )
    assert flat.sharpe.missing_reason is Reason.ZERO_VARIANCE
    assert flat.sortino.missing_reason is Reason.NO_DOWNSIDE
    assert flat.calmar.missing_reason is Reason.NO_DRAWDOWN
    assert flat.beta.missing_reason is Reason.ZERO_VARIANCE
    assert flat.volatility.value == flat.max_drawdown.value == D("0")


def test_steady_growth_has_no_sharpe_despite_rounding_noise() -> None:
    steady = [D("100") * D("1.0003") ** i for i in range(200)]
    report = performance(equity(steady), periods_per_year=252)
    assert report.sharpe.missing_reason is Reason.ZERO_VARIANCE


def test_wiped_out_equity_is_undefined_but_its_drawdown_is_total() -> None:
    report = performance(equity([D(100)] * 70 + [D(0)]), periods_per_year=252)
    assert report.sharpe.missing_reason is Reason.NON_POSITIVE_VALUE
    assert report.total_return.missing_reason is Reason.NON_POSITIVE_VALUE
    assert report.exposure.missing_reason is Reason.NON_POSITIVE_VALUE
    assert report.max_drawdown.value == D("1")


def test_repeated_or_unsorted_days_are_rejected_and_sessions_can_be_filtered() -> None:
    points = levels(walk(5, seed=1))
    with pytest.raises(ValueError, match="strictly increasing"):
        returns_of([points[0], points[0]])
    with pytest.raises(ValueError, match="strictly increasing"):
        returns_of([points[1], points[0]])
    kept = on_sessions(points, {points[0].day, points[3].day})
    assert [p.day for p in kept] == [points[0].day, points[3].day]


def test_common_returns_span_the_days_missing_from_one_series() -> None:
    a, b = levels([D(100), D(110), D(121)]), levels([D(10), D(20), D(30)])
    pair = common_returns((a, [b[0], b[2]]))
    assert not isinstance(pair, Reason)
    assert pair[0].values == pytest.approx((0.21,))
    assert pair[1].values == pytest.approx((2.0,))


# --- Properties -------------------------------------------------------------

LEVELS = st.lists(st.integers(1_000, 1_000_000), min_size=61, max_size=90)


@settings(max_examples=40, deadline=None)
@given(LEVELS, st.integers(1, 10**6))
def test_scaling_equity_changes_no_ratio(cents: list[int], scale: int) -> None:
    base = performance(equity([D(c) for c in cents]), periods_per_year=252)
    scaled = performance(equity([D(c) * scale / 7 for c in cents]), periods_per_year=252)
    for name in ("sharpe", "sortino", "cagr", "volatility", "max_drawdown", "calmar"):
        a, b = getattr(base, name).value, getattr(scaled, name).value
        assert (a is None) == (b is None)
        if a is not None:
            assert float(a) == pytest.approx(float(b), rel=2e-5, abs=1e-9)


@settings(max_examples=60, deadline=None)
@given(st.lists(st.integers(1, 10**6), min_size=2, max_size=120))
def test_underwater_matches_a_quadratic_definition(cents: list[int]) -> None:
    depths = underwater(levels([D(c) for c in cents]))
    assert not isinstance(depths, Reason)
    naive = [c / max(cents[: i + 1]) - 1 for i, c in enumerate(cents)]
    assert list(depths) == pytest.approx(naive, abs=1e-12)


def test_monthly_returns_compound_to_the_total() -> None:
    curve = levels(walk(300, seed=7))
    months = monthly_returns(curve)
    assert [(m.year, m.month) for m in months][:2] == [(2020, 1), (2020, 2)]
    january = [p.value for p in curve if p.day < date(2020, 2, 1)]
    assert months[0].value == to_stat(float(january[-1] / january[0]) - 1)
    total = math.prod(1 + float(m.value) for m in months if m.value is not None) - 1
    assert total == pytest.approx(float(curve[-1].value / curve[0].value) - 1, abs=1e-5)


# --- Trades -----------------------------------------------------------------


def fill(offset: int, side: OrderSide, quantity: str, price: str, symbol: str = "A") -> TradeFill:
    return TradeFill(
        day=date(2024, 1, 1) + timedelta(days=offset),
        symbol=symbol,
        side=side,
        quantity=D(quantity),
        price=D(price),
        costs=D("1"),
    )


def test_trades_run_from_flat_to_flat_and_keep_money_exact() -> None:
    buy, sell = OrderSide.BUY, OrderSide.SELL
    report = trade_distribution(
        [
            fill(0, buy, "10", "10"),
            fill(1, buy, "5", "20", "B"),
            fill(2, buy, "10", "20"),
            fill(3, sell, "5", "30"),
            fill(4, sell, "5", "10", "B"),
            fill(6, sell, "15", "20"),
            fill(7, buy, "1", "10"),
        ]
    )
    assert [(t.symbol, t.pnl) for t in report.trades] == [("B", D("-52")), ("A", D("146"))]
    assert report.open_trades == 1
    assert report.win_rate.value == D("0.5")
    assert report.average_win.value == D("146") and report.average_loss.value == D("52")
    assert report.payoff_ratio.value == report.profit_factor.value == rounded(146 / 52)
    assert report.average_holding_days.value == D("4.5")
    # numpy.percentile([-0.52, 146 / 300], 25)
    assert report.percentile_25.value == rounded(-0.52 + 0.25 * (146 / 300 + 0.52))


def test_trade_statistics_without_losses_or_trades_have_reasons() -> None:
    empty = trade_distribution([])
    assert empty.win_rate.missing_reason is Reason.NO_CLOSED_TRADES
    assert empty.profit_factor.missing_reason is Reason.NO_CLOSED_TRADES
    winner = trade_distribution([fill(0, OrderSide.BUY, "1", "10"), fill(1, OrderSide.SELL, "1", "20")])
    assert winner.profit_factor.missing_reason is Reason.NO_LOSING_TRADES
    assert winner.payoff_ratio.missing_reason is Reason.NO_LOSING_TRADES


def test_overselling_and_unsorted_fills_are_rejected() -> None:
    with pytest.raises(ValueError, match="more than it held"):
        trade_distribution([fill(0, OrderSide.SELL, "1", "10")])
    with pytest.raises(ValueError, match="time order"):
        trade_distribution([fill(1, OrderSide.BUY, "1", "10"), fill(0, OrderSide.SELL, "1", "10")])


# --- Portfolio --------------------------------------------------------------


def sleeve(name: str, weight: str, values: list[Decimal]) -> Sleeve:
    return Sleeve(name=name, currency=Currency.USD, weight=D(weight), values=tuple(levels(values)))


SLEEVES = [
    sleeve("A", "0.5", walk(300, seed=7)),
    sleeve("B", "0.3", walk(300, seed=11, drift=1)),
    sleeve("C", "0.2", walk(300, seed=23, drift=0)),
]


def test_portfolio_matches_numpy() -> None:
    report = analyze_portfolio(SLEEVES, periods_per_year=252)
    correlations = [c.correlation.value for c in report.correlations]
    assert correlations == [
        rounded(x) for x in (1, 0.0251889485, -0.03062458081, 1, -0.003527423224, 1)
    ]
    assert [r.share.value for r in report.risk_shares] == [
        rounded(x) for x in (0.6640879642, 0.2350270492, 0.1008849866)
    ]
    assert report.volatility.value == rounded(0.06966323015)
    assert report.total_return.value == rounded(0.09365165855)
    assert report.curve[-1].value == report.total_return.value
    assert report.sharpe.value == rounded(1.117932937)
    assert report.basis == "before_rebalancing_costs"


def test_risk_share_known_answer_for_twenty_and_ten_percent_volatility() -> None:
    # Repeating (+,+) (+,-) (-,+) (-,-) makes the two return columns exactly uncorrelated.
    first, second = [D(1)], [D(1)]
    for i in range(240):
        first.append(first[-1] * (1 + D("0.002") * (1 if i % 4 < 2 else -1)))
        second.append(second[-1] * (1 + D("0.001") * (1 if i % 2 == 0 else -1)))
    report = analyze_portfolio(
        [sleeve("x", "0.5", first), sleeve("y", "0.5", second)], periods_per_year=252
    )
    assert [r.share.value for r in report.risk_shares] == [D("0.8"), D("0.2")]
    assert report.correlations[1].correlation.value is not None
    assert abs(report.correlations[1].correlation.value) < D("1e-9")


def test_portfolio_ignores_sleeve_order() -> None:
    reports = {
        analyze_portfolio(order, periods_per_year=252).model_dump_json()
        for order in permutations(SLEEVES)
    }
    assert len(reports) == 1


@settings(max_examples=30, deadline=None)
@given(
    st.lists(st.integers(1, 100), min_size=2, max_size=5), st.integers(0, 10**6)
)
def test_risk_shares_sum_to_one_and_correlations_stay_in_range(raw: list[int], seed: int) -> None:
    total = sum(raw) + 1
    members = [
        sleeve(f"s{i}", str(D(w) / total), walk(70, seed=seed + i)) for i, w in enumerate(raw)
    ]
    report = analyze_portfolio(members, periods_per_year=245)
    shares = [r.share.value for r in report.risk_shares]
    assert sum(float(s) for s in shares if s is not None) == pytest.approx(1, abs=1e-5)
    assert all(
        c.correlation.value is not None and abs(c.correlation.value) <= 1
        for c in report.correlations
    )


def test_portfolio_reports_flat_and_short_sleeves() -> None:
    flat = analyze_portfolio(
        [SLEEVES[0], sleeve("Z", "0.5", [D(9)] * 300)], periods_per_year=252
    )
    assert flat.correlations[1].correlation.missing_reason is Reason.ZERO_VARIANCE
    assert [r.share.value for r in flat.risk_shares] == [D("1"), D("0")]
    short = analyze_portfolio(
        [SLEEVES[0], sleeve("Z", "0.5", walk(60, seed=3))], periods_per_year=252
    )
    assert short.sample == 59
    assert short.sharpe.missing_reason is Reason.TOO_FEW_RETURNS


def test_portfolio_rejects_mixed_currencies_leverage_and_duplicates() -> None:
    won = SLEEVES[1].model_copy(update={"currency": Currency.KRW})
    heavy = sleeve("H", "0.6", walk(300, seed=5))
    for bad in ([SLEEVES[0], won], [SLEEVES[0], heavy], [SLEEVES[0], SLEEVES[0]], []):
        with pytest.raises(ValueError):
            analyze_portfolio(bad, periods_per_year=252)
