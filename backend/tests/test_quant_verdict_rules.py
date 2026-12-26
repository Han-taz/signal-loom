"""The verdict table of the validation screen, and the benchmarks it is read against."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest

from app.backtest.models import BacktestConfig
from app.domain.models import Currency, Symbol
from app.engine.market_hours import session_close_utc
from app.quant.cutoffs import MAX_WEAK_CHECKS
from app.quant.models import DatedValue, EquityPoint, PerformanceStats, Reason, Sample, StatValue
from app.quant.planning import JobPlan
from app.quant.results import (
    REQUIRED_CHECKS,
    CheckName,
    CheckStatus,
    Overall,
    decide,
    holding_check,
    luck_check,
    make_check,
    sample_check,
    unseen_check,
)
from app.quant.runs import at_exposure, buy_and_hold, costlier
from app.quant.stats import performance
from app.workflow.models import OHLCVBar, WorkflowGraph

D = Decimal
GOOD = Sample(closed_trades=100, first_day=date(2020, 1, 1), last_day=date(2024, 12, 31))
THIN = Sample(closed_trades=5, first_day=date(2020, 1, 1), last_day=date(2024, 12, 31))


def verdict(**status: str) -> Overall:
    found = {name: CheckStatus.PASS for name in REQUIRED_CHECKS}
    found |= {CheckName.SENSITIVITY: CheckStatus.NOT_RUN, CheckName.ATTEMPTS: CheckStatus.NOT_APPLICABLE}
    found |= {CheckName(name): CheckStatus(value) for name, value in status.items()}
    return decide([make_check(name, value) for name, value in found.items()])


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        ({}, Overall.PAPER_READY),
        # Only fixed weights have no luck to test, and they are never ready, whatever else passed.
        ({"luck": "not_applicable"}, Overall.HOLDING_PLAN),
        ({"luck": "not_applicable", "sample": "fail", "costs": "fail"}, Overall.HOLDING_PLAN),
        ({"luck": "not_applicable", "unseen": "running"}, Overall.CHECKING),
        # Weak luck alone stops it; two other weak checks do not.
        ({"luck": "weak"}, Overall.REVIEW),
        ({"luck": "weak", "sample": "fail"}, Overall.NOT_ENOUGH_EVIDENCE),
        # So does a profit that hangs on one trade.
        ({"concentration": "weak"}, Overall.REVIEW),
        ({"concentration": "fail"}, Overall.REVIEW),
        ({"concentration": "not_enough_data"}, Overall.NOT_ENOUGH_EVIDENCE),
        ({"concentration": "not_run"}, Overall.NOT_ENOUGH_EVIDENCE),
        ({"sample": "weak", "costs": "weak"}, Overall.PAPER_READY),
        ({"sample": "weak", "unseen": "weak", "costs": "weak"}, Overall.REVIEW),
        ({"costs": "fail"}, Overall.REVIEW),
        ({"holding": "fail"}, Overall.REVIEW),
        ({"holding": "weak"}, Overall.PAPER_READY),
        ({"sensitivity": "fail"}, Overall.REVIEW),
        ({"attempts": "fail"}, Overall.REVIEW),
        ({"sensitivity": "running"}, Overall.PAPER_READY),
        ({"sample": "fail", "costs": "fail"}, Overall.NOT_ENOUGH_EVIDENCE),
        ({"luck": "not_enough_data"}, Overall.NOT_ENOUGH_EVIDENCE),
        ({"luck": "not_enough_data", "costs": "fail"}, Overall.REVIEW),
        ({"reshuffle": "running", "sample": "fail"}, Overall.CHECKING),
    ],
)
def test_the_overall_verdict_follows_the_table(status: dict[str, str], expected: Overall) -> None:
    assert MAX_WEAK_CHECKS == 2
    assert verdict(**status) is expected


def test_a_missing_required_check_is_never_ready() -> None:
    checks = [make_check(name, CheckStatus.PASS) for name in REQUIRED_CHECKS]
    assert decide(checks) is Overall.PAPER_READY
    for name in REQUIRED_CHECKS:
        assert decide([check for check in checks if check.name is not name]) is Overall.CHECKING


@pytest.mark.parametrize("name", ["luck", "concentration"])
def test_only_passed_luck_and_concentration_can_lead_to_paper_ready(name: str) -> None:
    for status in CheckStatus:
        ready = verdict(**{name: status.value}) is Overall.PAPER_READY
        assert ready is (status is CheckStatus.PASS)


def test_a_strategy_without_a_luck_test_says_so() -> None:
    check = luck_check(None, fixed_weights=False)
    assert (check.status, check.reasons) == (CheckStatus.NOT_ENOUGH_DATA, (Reason.LUCK_UNTESTED,))
    assert luck_check(None, fixed_weights=True).status is CheckStatus.NOT_APPLICABLE


def value(raw: str | None) -> StatValue:
    if raw is None:
        return StatValue(value=None, sample=300, missing_reason=Reason.ZERO_VARIANCE)
    return StatValue(value=D(raw), sample=300)


@pytest.mark.parametrize(
    ("seen", "unseen", "status"),
    [
        ("1.0", "0.5", CheckStatus.PASS),
        ("1.0", "0.49", CheckStatus.WEAK),
        ("1.0", "0", CheckStatus.FAIL),
        ("1.0", "-0.1", CheckStatus.FAIL),
        ("-0.5", "0.1", CheckStatus.WEAK),
        ("1.0", None, CheckStatus.FAIL),
        (None, "0.1", CheckStatus.WEAK),
    ],
)
def test_the_unseen_period_must_keep_half_the_sharpe(
    seen: str, unseen: str | None, status: CheckStatus
) -> None:
    check = unseen_check(value(seen), value(unseen), GOOD)
    assert check.status is status
    assert check.code == f"unseen.{status.value}"
    assert unseen_check(value(seen), value(unseen), THIN).status is CheckStatus.NOT_ENOUGH_DATA


def test_sample_check_names_what_is_missing() -> None:
    check = sample_check(THIN)
    assert check.status is CheckStatus.FAIL
    assert check.reasons == (Reason.TOO_FEW_TRADES,)
    assert check.numbers == {"closed_trades": D(5), "days": D(1827)}


def period(cagr: str | None, sharpe: str | None = "0.5", drawdown: str = "0.10") -> PerformanceStats:
    """One period of a curve, with the three numbers that the comparison with holding reads."""
    flat = performance(
        [EquityPoint(day=date(2024, 1, 1) + timedelta(days=n), value=D(100), cash=D(0)) for n in range(90)],
        periods_per_year=252,
    )
    return flat.model_copy(
        update={"cagr": value(cagr), "sharpe": value(sharpe), "max_drawdown": value(drawdown)}
    )


HELD = period("0.05")
AHEAD = period("0.0501", sharpe="0.60", drawdown="0.125")


@pytest.mark.parametrize(
    ("own", "status"),
    [
        (AHEAD, CheckStatus.PASS),
        # Earning more is not enough: the first user test passed one with an equal Sharpe ratio and
        # a drawdown 2.5 times as deep.
        (period("0.06", sharpe="0.59", drawdown="0.10"), CheckStatus.WEAK),
        (period("0.06", sharpe="0.60", drawdown="0.126"), CheckStatus.WEAK),
        (period("0.06", sharpe="0.50", drawdown="0.25"), CheckStatus.WEAK),
        (period("0.06", sharpe=None), CheckStatus.WEAK),
        (period("0.05"), CheckStatus.FAIL),
        (period("0.04"), CheckStatus.FAIL),
        (period("0.04", sharpe="0.60"), CheckStatus.WEAK),
        (period("0.04", sharpe="0.59"), CheckStatus.FAIL),
        (period("0.04", drawdown="0.08"), CheckStatus.WEAK),
        (period("0.04", drawdown="0.081"), CheckStatus.FAIL),
        (period("0.04", sharpe=None), CheckStatus.FAIL),
        (period(None), CheckStatus.FAIL),
    ],
)
def test_a_pass_over_a_held_market_needs_more_return_for_no_more_risk(
    own: PerformanceStats, status: CheckStatus
) -> None:
    half = D("0.5")
    assert holding_check((own, HELD), (AHEAD, HELD), half, GOOD).status is status
    assert holding_check((AHEAD, HELD), (own, HELD), half, GOOD).status is status
    assert holding_check((own, HELD), (AHEAD, HELD), half, THIN).status is CheckStatus.NOT_ENOUGH_DATA


def test_a_loss_is_not_excused_by_a_market_that_lost_too() -> None:
    lost = period("-0.02", sharpe="-0.1")
    assert holding_check((lost, period("-0.01", sharpe="-0.5")), (AHEAD, HELD), D(1), GOOD).status is CheckStatus.FAIL
    # Without a drawdown on either side there is no smaller one.
    calm = period("0.01", drawdown="0")
    assert holding_check((calm, period("0.02", drawdown="0")), (AHEAD, HELD), D(1), GOOD).status is CheckStatus.FAIL


def test_the_holding_check_quotes_both_periods() -> None:
    check = holding_check((AHEAD, HELD), (period("0.04", drawdown="0.05"), HELD), D("0.23456"), GOOD)
    assert check.code == "holding.weak"
    assert check.numbers["exposure"] == D("0.2346")
    assert (check.numbers["cagr"], check.numbers["held_cagr"]) == (D("0.0501"), D("0.05"))
    assert (check.numbers["unseen_max_drawdown"], check.numbers["unseen_held_max_drawdown"]) == (D("0.05"), D("0.10"))


# --- Benchmarks -------------------------------------------------------------

ONE_SHARE = Symbol.parse("NASDAQ:AAPL")
LATER = Symbol.parse("NASDAQ:PLTR")
DAYS = [date(2024, 1, 2), date(2024, 1, 3), date(2024, 1, 4), date(2024, 1, 5)]


def bar(symbol: Symbol, day: date, open_: int, close: int) -> OHLCVBar:
    return OHLCVBar(
        symbol=symbol, timestamp_utc=session_close_utc(symbol.exchange, day),
        open=D(open_), high=D(max(open_, close)), low=D(min(open_, close)), close=D(close), volume=1,
    )


def plan(**weights: str) -> JobPlan:
    config = BacktestConfig(initial_cash_krw=D(0), initial_cash_usd=D(1000))
    free = config.us_fees.model_copy(update={"commission_rate": D(0), "slippage_rate": D(0)})
    graph = WorkflowGraph.model_validate(
        {"id": "g", "name": "g", "nodes": [
            {"id": "r", "type": "rebalance_allocator", "config": {"target_weights": {"NASDAQ:AAPL": "1"}}}]}
    )
    return JobPlan(
        kind="validation", workflow_id="g", revision=1, graph=graph, spec_hash="", setup_hash="", assumptions_id="",
        config=config.model_copy(update={"us_fees": free}), currency=Currency.USD,
        weights={name.replace("_", ":"): D(w) for name, w in weights.items()},
        risk_free_annual=D(0), seed=0, load_from=DAYS[0], evaluation_start=DAYS[0],
        last_day=DAYS[-1], symbols=(), warnings=(), tunable=False,
    )


def test_buy_and_hold_buys_at_the_next_open_and_waits_for_a_later_listing() -> None:
    bars = {
        ONE_SHARE: [bar(ONE_SHARE, d, o, c) for d, (o, c) in zip(DAYS, [(90, 100), (125, 150), (150, 200), (200, 100)], strict=True)],
        LATER: [bar(LATER, DAYS[2], 10, 20), bar(LATER, DAYS[3], 20, 30)],
    }
    whole = plan(NASDAQ_AAPL="1")
    held = buy_and_hold(whole, bars, DAYS, whole.config)
    # 1,000 buys 8 shares at the second open of 125.
    assert [level.value for level in held] == [D(1000), D(1200), D(1600), D(800)]
    half = plan(NASDAQ_AAPL="0.5", NASDAQ_PLTR="0.5")
    split = buy_and_hold(half, bars, DAYS, half.config)
    assert [level.value for level in split] == [D(1000), D(1100), D(1800), D(1900)]


def test_benchmark_pays_the_same_buying_costs() -> None:
    bars = {ONE_SHARE: [bar(ONE_SHARE, d, 100, 100) for d in DAYS]}
    whole = plan(NASDAQ_AAPL="1")
    costly = whole.config.model_copy(
        update={"us_fees": whole.config.us_fees.model_copy(update={"commission_rate": D("0.01")})}
    )
    end = buy_and_hold(whole, bars, DAYS, costlier(costly, D(2)))[-1].value
    assert end == pytest.approx(D(1000) / D("1.02"))
    # The sell fee is set by law and does not scale.
    assert costlier(costly, D(3)).us_fees.sell_tax_rate == costly.us_fees.sell_tax_rate


def test_matched_exposure_scales_every_daily_return() -> None:
    levels = [DatedValue(day=d, value=D(v)) for d, v in zip(DAYS, (100, 200, 100, 150), strict=True)]
    scaled = at_exposure(levels, D("0.5"))
    assert [level.value for level in scaled] == [D(100), D(150), D("112.5"), D("140.625")]
    assert at_exposure(levels, D(1)) == tuple(levels)


def test_timestamps_are_utc() -> None:
    assert session_close_utc(ONE_SHARE.exchange, DAYS[0]) == datetime(2024, 1, 2, 21, tzinfo=UTC)


def test_small_numbers_stay_plain_decimal_text_on_the_wire() -> None:
    small = StatValue(value=D("9.56176E-7"), low=D("-1E-9"), sample=300)
    assert '"value":"0.000000956176","low":"-0.000000001"' in small.model_dump_json()
    assert StatValue.model_validate_json(small.model_dump_json()) == small
