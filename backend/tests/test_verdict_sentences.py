"""Real checks at both sides of every cut-off, for the screen that turns them into sentences.

`verdict-checks.json` is what the check functions return. The frontend test `verdict-sentences.test.ts`
reads it and holds every claim of a sentence against the numbers beside it. So a cut-off that moves
here without its sentence fails one of the two tests. Rewrite the file after a change with

    UPDATE_VERDICT_CHECKS=1 uv --directory backend run pytest tests/test_verdict_sentences.py
"""

from __future__ import annotations

import json
import os
from datetime import date
from decimal import Decimal
from itertools import accumulate
from pathlib import Path

from app.quant import results
from app.quant.cutoffs import LOSING_SHARE, LUCK_P, Cutoff
from app.quant.models import (
    CostLevel,
    EquityPoint,
    PerformanceStats,
    PlaneCell,
    Reason,
    Sample,
    SharpeShape,
    StatValue,
    TradeProfit,
)
from app.quant.results import (
    Check,
    CheckName,
    CheckStatus,
    attempts_check,
    concentration_check,
    holding_check,
    luck_check,
    make_check,
    sample_check,
    unseen_check,
)
from app.quant.stats import performance
from app.quant.trust import (
    at_most,
    cost_stress,
    deflated_sharpe,
    parameter_plane,
    profit_concentration,
)
from tests.quant_samples import weekdays

D = Decimal
FILE = Path(__file__).parents[2] / "frontend" / "src" / "lib" / "fixtures" / "verdict-checks.json"
GOOD = Sample(closed_trades=40, first_day=date(2018, 1, 1), last_day=date(2024, 12, 31))


def stat(raw: str | None) -> StatValue:
    if raw is None:
        return StatValue(value=None, sample=300, missing_reason=Reason.ZERO_VARIANCE)
    return StatValue(value=D(raw), sample=300)


def sample_cases() -> list[Check]:
    def record(trades: int, years: int) -> Check:
        return sample_check(
            Sample(closed_trades=trades, first_day=date(2010, 1, 1), last_day=date(2010 + years, 1, 1))
        )

    return [record(100, 5), record(150, 3), record(99, 9), record(10, 8), record(29, 4), record(5, 1)]


def at_cutoff(name: CheckName, value: str, field: str, cutoff: Cutoff, **more: str) -> Check:
    status = CheckStatus(at_most(float(value), cutoff).value)
    return make_check(name, status, (), {field: D(value)} | {k: D(v) for k, v in more.items()})


def luck_cases() -> list[Check]:
    def judged(p: str, **universe: str) -> Check:
        return at_cutoff(CheckName.LUCK, p, "p_value", LUCK_P, draws="2000", **universe)

    hindsight = make_check(
        CheckName.LUCK, CheckStatus.FAIL, (Reason.HINDSIGHT_UNIVERSE,),
        {"p_value": D("0.01"), "draws": D(2000), "members": D(10), "members_ahead": D(9)},
    )  # fmt: skip
    return [
        *map(judged, ("0.0005", "0.05", "0.0501", "0.2", "0.2001", "0.913")),
        *(judged(p, members="16", members_ahead="7") for p in ("0.03", "0.1", "0.6")),
        hindsight,
        luck_check(None, fixed_weights=True),
        luck_check(None, fixed_weights=False),
    ]


def concentration_cases() -> list[Check]:
    def judged(*profits: str, fixed_weights: bool = False) -> Check:
        days = weekdays(len(profits) + 1)
        trades = [
            TradeProfit(symbol="X", opened=before, closed=after, pnl=D(p))
            for before, after, p in zip(days, days[1:], profits, strict=False)
        ]
        values = accumulate(map(D, profits), initial=D(1000))
        points = [EquityPoint(day=d, value=v, cash=v) for d, v in zip(days, values, strict=True)]
        return concentration_check(profit_concentration(points, trades, GOOD), fixed_weights=fixed_weights)

    return [
        judged("50", "50"), judged("51", "49"), judged("88", "20", "-8"), judged("100", "10", "-10"),
        judged("120", "-20"), judged("120", "-120"), judged("10", "-20"),
        judged("10", "9", "8", "7", "6", "5"), judged("5", fixed_weights=True),
    ]  # fmt: skip


def holding_cases() -> list[Check]:
    days = weekdays(90)
    flat = performance([EquityPoint(day=d, value=D(100), cash=D(0)) for d in days], periods_per_year=245)

    def period(cagr: str, sharpe: str | None, drawdown: str) -> PerformanceStats:
        update = {"cagr": stat(cagr), "sharpe": stat(sharpe), "max_drawdown": stat(drawdown)}
        return flat.model_copy(update=update)

    held = period("0.05", "0.5", "0.10")
    clear = period("0.08", "0.8", "0.10")
    others = [
        clear,
        period("0.0501", "0.6", "0.125"),
        period("0.0501", "0.6", "0.1251"),
        period("0.08", "0.59", "0.10"),
        period("0.04", "0.6", "0.10"),
        period("0.04", "0.5", "0.08"),
        period("0.04", "0.59", "0.081"),
        period("-0.01", "-0.1", "0.30"),
        period("0.06", None, "0.10"),
    ]
    # The first user test: more return, an equal Sharpe ratio, 2.5 times the drawdown, and a worse
    # Sharpe ratio in the unseen period.
    first = (period("0.0417", "0.58", "0.206"), period("0.0219", "0.58", "0.082"))
    later = (period("0.1", "0.8", "0.2"), period("0.08", "0.96", "0.1"))
    return [
        *(holding_check((own, held), (clear, held), D("0.43"), GOOD) for own in others),
        *(holding_check((clear, held), (own, held), D("0.43"), GOOD) for own in others),
        holding_check((others[4], held), (others[6], held), D("0.43"), GOOD),
        holding_check(first, later, D("0.43"), GOOD),
    ]


def unseen_cases() -> list[Check]:
    pairs = [("1", "0.5"), ("1", "0.49"), ("1", "0"), ("1", "-0.1"), ("-0.5", "0.1"), ("1", None), (None, "0.1")]
    return [unseen_check(stat(seen), stat(unseen), GOOD) for seen, unseen in pairs]


def cost_cases() -> list[Check]:
    def judged(*returns: str) -> Check:
        levels = [
            CostLevel(multiple=D(n), strategy_return=D(r), benchmark_return=D(0))
            for n, r in enumerate(returns, start=1)
        ]
        test = cost_stress(levels, GOOD)
        return results.tested(
            CheckName.COSTS, test, return_1x=test.returns[0], return_2x=test.returns[1],
            break_even_multiple=test.break_even_multiple,
        )  # fmt: skip

    return [judged("0.3", "0.2", "0.1"), judged("0.3", "0.1", "-0.1"), judged("0.1", "0", "-0.1"),
            judged("0", "-0.1", "-0.2"), judged("0.2", "0.2", "0.2")]  # fmt: skip


def reshuffle_cases() -> list[Check]:
    return [
        at_cutoff(CheckName.RESHUFFLE, share, "losing_share", LOSING_SHARE, draws="2000")
        for share in ("0", "0.2", "0.2005", "0.4", "0.41", "0.9")
    ]


def sensitivity_cases() -> list[Check]:
    def judged(own: str, near: str) -> Check:
        cells = [PlaneCell(row=0, column=c, sharpe=D(own if c == 1 else near)) for c in range(3)]
        test = parameter_plane(cells, (0, 1), GOOD)
        return results.tested(
            CheckName.SENSITIVITY, test, neighbour_ratio=test.neighbour_ratio,
            neighbours=test.neighbour_median.sample,
        )  # fmt: skip

    asked = [make_check(CheckName.SENSITIVITY, s) for s in (CheckStatus.NOT_RUN, CheckStatus.NOT_APPLICABLE)]
    return [judged("1", "0.7"), judged("1", "0.69"), judged("1", "0.39"), judged("-1", "1"), *asked]


def attempt_cases() -> list[Check]:
    def judged(tried: int, spread: str, previewed: int, own: str = "0.05") -> Check:
        shape = SharpeShape(sharpe=stat(own), skewness=stat("0"), kurtosis=stat("3"))
        sharpes = [D(own), D(own) - D(spread)]
        return attempts_check(deflated_sharpe(shape, sharpes, GOOD, tried=tried), previewed)

    return [judged(1, "0", 0), judged(1, "0", 2), judged(9, "0.01", 0), judged(12, "0.01", 3, own="0.12"),
            judged(12, "0.001", 1), judged(40, "0.05", 0)]  # fmt: skip


def cases() -> list[Check]:
    return [
        *sample_cases(), *luck_cases(), *concentration_cases(), *holding_cases(), *unseen_cases(),
        *cost_cases(), *reshuffle_cases(), *sensitivity_cases(), *attempt_cases(),
    ]  # fmt: skip


def test_the_screen_reads_the_checks_that_the_server_makes() -> None:
    made = [check.model_dump(mode="json") for check in cases()]
    if os.environ.get("UPDATE_VERDICT_CHECKS"):
        FILE.write_text(json.dumps(made, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    assert json.loads(FILE.read_text(encoding="utf-8")) == made


def test_the_cases_reach_every_answer_a_check_can_give() -> None:
    reached = {(check.name, check.status) for check in cases()}
    graded = {CheckStatus.PASS, CheckStatus.WEAK, CheckStatus.FAIL}
    for name in CheckName:
        assert {s for n, s in reached if n is name} >= graded, name


def test_the_case_of_the_first_user_test_no_longer_passes() -> None:
    assert holding_cases()[-1].status is CheckStatus.WEAK
    assert concentration_cases()[2].numbers["best_trade_share"] == D("0.88")
    assert concentration_cases()[2].status is CheckStatus.WEAK
