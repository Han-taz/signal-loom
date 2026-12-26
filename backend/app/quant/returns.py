"""The entrance from Decimal levels to float returns. Ratios are taken in Decimal first."""

from __future__ import annotations

from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from itertools import pairwise

from app.quant.models import DatedValue, EquityPoint, Reason


@dataclass(frozen=True)
class ReturnSeries:
    """Simple returns, each dated by the session it ends on. Every value is above -1."""

    days: tuple[date, ...]
    values: tuple[float, ...]


def require_ordered(levels: Sequence[DatedValue]) -> None:
    """Reject repeated or unsorted days: a merged KR and US curve would understate volatility."""
    if not levels:
        raise ValueError("at least one dated value is required")
    for before, after in pairwise(levels):
        if after.day <= before.day:
            raise ValueError(f"days must be strictly increasing, got {after.day} after {before.day}")


def on_sessions[LevelT: DatedValue](
    levels: Sequence[LevelT], sessions: Collection[date]
) -> tuple[LevelT, ...]:
    """Keep the points that fall on sessions of the market being measured."""
    wanted = frozenset(sessions)
    return tuple(level for level in levels if level.day in wanted)


def returns_of(levels: Sequence[DatedValue]) -> ReturnSeries | Reason:
    require_ordered(levels)
    if any(level.value <= 0 for level in levels):
        return Reason.NON_POSITIVE_VALUE
    return ReturnSeries(
        tuple(level.day for level in levels[1:]),
        tuple(_change(before.value, after.value) for before, after in pairwise(levels)),
    )


def common_returns(series: Sequence[Sequence[DatedValue]]) -> tuple[ReturnSeries, ...] | Reason:
    """Returns of each series between the days all of them have, so every row lines up."""
    for levels in series:
        require_ordered(levels)
    shared = frozenset.intersection(*(frozenset(p.day for p in levels) for levels in series))
    if not shared:
        return Reason.TOO_FEW_RETURNS
    out: list[ReturnSeries] = []
    for levels in series:
        returns = returns_of(on_sessions(levels, shared))
        if isinstance(returns, Reason):
            return returns
        out.append(returns)
    return tuple(out)


def underwater(levels: Sequence[DatedValue]) -> tuple[float, ...] | Reason:
    """Distance below the running peak, zero or negative."""
    require_ordered(levels)
    if levels[0].value <= 0:
        return Reason.NON_POSITIVE_VALUE
    peak = levels[0].value
    out: list[float] = []
    for level in levels:
        peak = max(peak, level.value)
        out.append(_change(peak, level.value))
    return tuple(out)


def exposures(points: Sequence[EquityPoint]) -> tuple[float, ...] | Reason:
    """Invested share of equity at each close."""
    if any(point.value <= 0 for point in points):
        return Reason.NON_POSITIVE_VALUE
    return tuple(float((point.value - point.cash) / point.value) for point in points)


def ratio_of(numerator: Decimal, denominator: Decimal) -> float | None:
    return None if denominator == 0 else float(numerator / denominator)


def _change(before: Decimal, after: Decimal) -> float:
    return float((after - before) / before)
