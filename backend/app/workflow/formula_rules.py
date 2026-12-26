"""Conditions that a sentence can state and only a formula can compute.

Each kind has one formula, so a sentence is read into it and the graph is read back out of it.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal
from functools import lru_cache

from pydantic import ValidationError

from app.workflow.formula import FormulaError, parse_formula
from app.workflow.strategy_spec import CompareOp, IndicatorConditionSpec, IndicatorKind

_SIGNS: dict[CompareOp, str] = {"gt": ">", "gte": ">=", "lt": "<", "lte": "<="}
_OPERATORS: dict[str, CompareOp] = {sign: name for name, sign in _SIGNS.items()}
_SIGN = r"(?P<sign>>=?|<=?)"
_NUMBER = r"\d+(?:\.\d+)?"
# A rule on the day before needs that one bar. The period of such a condition says nothing more.
DAY_BEFORE = 2


@dataclass(frozen=True)
class _Shape:
    """`write` gets the sign, the threshold and the period. `value` undoes what `write` did to a number."""

    write: Callable[[str, Decimal, int], str]
    pattern: re.Pattern[str]
    value: Callable[[Decimal], Decimal] = lambda number: number


def _plain(value: Decimal) -> str:
    return format(value.normalize(), "f")


def _times(ratio: Decimal, what: str) -> str:
    return what if ratio == 1 else f"{_plain(ratio)} * {what}"


def _factor(what: str) -> str:
    return rf"(?:(?P<n>{_NUMBER}) \* )?{what}"


_SHAPES: dict[IndicatorKind, _Shape] = {
    "volume_ratio": _Shape(
        lambda sign, n, p: f"volume {sign} {_plain(n)} * sma(volume, {p})[1]",
        re.compile(rf"volume {_SIGN} {_factor(r'sma\(volume, (?P<p>\d+)\)\[1\]')}"),
    ),
    "traded_value_ratio": _Shape(
        lambda sign, n, p: f"close * volume {sign} {_plain(n)} * sma(close * volume, {p})[1]",
        re.compile(rf"close \* volume {_SIGN} {_factor(r'sma\(close \* volume, (?P<p>\d+)\)\[1\]')}"),
    ),
    "traded_value": _Shape(
        lambda sign, n, p: f"close * volume {sign} {_plain(n)}",
        re.compile(rf"close \* volume {_SIGN} (?P<n>{_NUMBER})"),
    ),
    "price": _Shape(
        lambda sign, n, p: f"close {sign} {_plain(n)}", re.compile(rf"close {_SIGN} (?P<n>{_NUMBER})")
    ),
    "day_change_pct": _Shape(
        lambda sign, n, p: f"close {sign} {_times(1 + n, 'close[1]')}",
        re.compile(rf"close {_SIGN} {_factor(r'close\[1\]')}"),
        lambda number: number - 1,
    ),
    "gap_pct": _Shape(
        lambda sign, n, p: f"open {sign} {_times(1 + n, 'close[1]')}",
        re.compile(rf"open {_SIGN} {_factor(r'close\[1\]')}"),
        lambda number: number - 1,
    ),
}
MAX_STREAK = 10


def _streak(sign: str, days: int) -> str:
    def close(ago: int) -> str:
        return f"close[{ago}]" if ago else "close"

    return " and ".join(f"{close(i)} {sign} {close(i + 1)}" for i in range(days))


@lru_cache(maxsize=1)
def _streaks() -> dict[str, tuple[IndicatorKind, CompareOp, int]]:
    """The formula of every run of days, and of its opposite, in the parser's own spelling."""
    kinds: tuple[tuple[IndicatorKind, str], ...] = (("down_days", "<"), ("up_days", ">"))
    found: dict[str, tuple[IndicatorKind, CompareOp, int]] = {}
    for kind, sign in kinds:
        for days in range(2, MAX_STREAK + 1):
            text = _streak(sign, days)
            found[parse_formula(text).text] = (kind, "gte", days)
            found[parse_formula(f"not ({text})").text] = (kind, "lt", days)
    return found


def formula_of(condition: IndicatorConditionSpec) -> str | None:
    """The formula of a condition, or None for one that indicator blocks compute."""
    if condition.indicator in {"down_days", "up_days"}:
        text = _streak("<" if condition.indicator == "down_days" else ">", condition.period)
        return text if condition.operator == "gte" else f"not ({text})"
    shape = _SHAPES.get(condition.indicator)
    if shape is None:
        return None
    assert condition.threshold is not None
    return shape.write(_SIGNS[condition.operator], condition.threshold, condition.period)


def condition_of(expression: str) -> IndicatorConditionSpec | None:
    """The condition a formula states, or None when it is not one of these forms."""
    try:
        text = parse_formula(expression).text
    except FormulaError:
        return None
    if (streak := _streaks().get(text)) is not None:
        kind, operator, days = streak
        return IndicatorConditionSpec(
            kind="indicator_threshold", indicator=kind, period=days, operator=operator, threshold=Decimal(days)
        )
    for kind, shape in _SHAPES.items():
        match = shape.pattern.fullmatch(text)
        if match is None:
            continue
        try:
            return IndicatorConditionSpec(
                kind="indicator_threshold", indicator=kind, period=int(match.groupdict().get("p") or DAY_BEFORE),
                operator=_OPERATORS[match["sign"]], threshold=shape.value(Decimal(match["n"] or 1)),
            )  # fmt: skip
        except ValidationError:
            return None
    return None
