"""Names for strategies: the stock and the rule that buys it."""

from __future__ import annotations

from collections.abc import Collection, Sequence
from decimal import Decimal

from app.market.symbols import lookup_catalog_symbol
from app.workflow.condition_words import money_ko
from app.workflow.graph_reading import UnreadableGraph, read_graph
from app.workflow.models import WorkflowGraph
from app.workflow.strategy_spec import FORMULA_KINDS, IndicatorConditionSpec, StrategySpec

_LINES = {
    "sma": "{}일선", "ema": "{}일 지수선", "bollinger_upper": "볼린저 상단",
    "bollinger_lower": "볼린저 하단",
}  # fmt: skip
_SIDES = {
    "gt": "위", "gte": "위", "lt": "아래", "lte": "아래",
    "crosses_above": "상향 돌파", "crosses_below": "하향 이탈",
}  # fmt: skip
_LEVELS = {
    "rsi": "RSI", "bollinger_pct_b": "볼린저 %B", "macd_hist": "MACD", "atr_pct": "{}일 변동폭",
    "momentum_pct": "{}일 수익률", "disparity_pct": "{}일 이격도", "drawdown_pct": "고점 대비",
}  # fmt: skip
_BOUNDS = {
    "gt": "초과", "gte": "이상", "lt": "미만", "lte": "이하",
    "crosses_above": "상향 돌파", "crosses_below": "하향 이탈",
}  # fmt: skip
_LONGEST = 80


def _number(value: Decimal, *, percent: bool) -> str:
    return f"{format((value * 100 if percent else value).normalize(), 'f')}{'%' if percent else ''}"


def _short_formula(condition: IndicatorConditionSpec, *, up: bool) -> str:
    kind, level = condition.indicator, condition.threshold
    assert level is not None
    if kind in {"down_days", "up_days"}:
        return f"{condition.period}일 연속 {'하락' if kind == 'down_days' else '상승'}{'' if up else ' 아님'}"
    if kind in {"day_change_pct", "gap_pct"}:
        what = "갭" if kind == "gap_pct" else "전날 대비"
        size = f" {_number(abs(level), percent=True)}" if level else ""
        return f"{what}{size} {'상승' if level > 0 or (level == 0 and up) else '하락'}"
    if kind == "traded_value_ratio":
        return f"거래대금 {_number(level, percent=False)}배"
    if kind == "traded_value":
        return f"거래대금 {money_ko(level)} {_BOUNDS[condition.operator]}"
    return f"{level.normalize():,f} {_BOUNDS[condition.operator]}"


def _short(condition: IndicatorConditionSpec) -> str:
    kind, period, operator = condition.indicator, condition.period, condition.operator
    up = operator in {"gt", "gte", "crosses_above"}
    if kind == "volume_ratio" and condition.threshold is not None:
        if condition.threshold == 1:
            return "거래량 평균 초과"
        return f"거래량 {_number(condition.threshold, percent=False)}배"
    if kind in FORMULA_KINDS:
        return _short_formula(condition, up=up)
    if condition.kind == "indicator_threshold":
        assert condition.threshold is not None
        level = condition.threshold
        if kind == "macd_hist" and level == 0:
            return f"MACD {'양' if up else '음'}전환"
        if kind == "drawdown_pct" and not up and level < 0:
            return f"고점 대비 {_number(-level, percent=True)} 하락"
        shown = _number(level, percent=kind.endswith("_pct"))
        return f"{_LEVELS.get(kind, kind).format(period)} {shown} {_BOUNDS[operator]}"
    if condition.kind == "price_vs_indicator":
        if kind in {"donchian_high", "donchian_low"}:
            return f"{period}일 {'신고가 돌파' if kind == 'donchian_high' else '최저가 이탈'}"
        if (kind, up) in {("bollinger_upper", True), ("bollinger_lower", False)}:
            return _LINES[kind]
        return f"{_LINES.get(kind, kind).format(period)} {_SIDES[operator]}"
    fast, slow = period, condition.secondary_period
    if operator.startswith("crosses"):
        return f"{fast}·{slow}일선 {'골든크로스' if up else '데드크로스'}"
    return f"{fast}일선이 {slow}일선 {_SIDES[operator]}"


def _named(
    stock: str, conditions: Sequence[IndicatorConditionSpec], *, any_of: bool, holds: bool
) -> str:
    rule = (" 또는 " if any_of else " + ").join(_short(condition) for condition in conditions[:2])
    if len(conditions) > 2:
        rule += f" 외 {len(conditions) - 2}개"
    return f"{stock} {rule} {'보유' if holds else '매수'}"[:_LONGEST]


def name_after_rule(spec: StrategySpec, stock: str) -> str:
    """For example "KODEX 200 200일선 위 보유"."""
    holds = spec.exit is not None and spec.exit.exit_on_entry_false
    return _named(stock, spec.entry.conditions, any_of=spec.entry.logic == "any", holds=holds)


def name_after_graph(graph: WorkflowGraph) -> str | None:
    """The same name for a rule that was drawn or edited, or None when the rule has no short form."""
    try:
        reading = read_graph(graph)
    except (UnreadableGraph, ValueError):
        return None
    conditions = sorted(reading.values("entry"), key=lambda c: (c.indicator, c.period, c.operator))
    if not conditions or "entry" in reading.unclear or reading.other_rules:
        return None
    known = lookup_catalog_symbol(reading.symbol.exchange, reading.symbol.ticker)
    return _named(
        known.name_ko if known is not None else reading.symbol.ticker,
        conditions,
        any_of="any" in reading.values("entry_logic"),
        holds=bool(reading.values("exit_on_entry_false")),
    )


def free_name(wanted: str, taken: Collection[str]) -> str:
    """The name, or the first of "name 2", "name 3" that no other strategy has."""
    if wanted not in taken:
        return wanted
    return next(name for n in range(2, len(taken) + 3) if (name := f"{wanted} {n}") not in taken)


_OLD_SUFFIX = " Strategy DNA"


def clearer_names(saved: Sequence[WorkflowGraph]) -> dict[str, str]:
    """New names, by ID, for strategies with the retired generic name or with another one's name.

    `saved` is oldest first, so the older of two equal names keeps it.
    """
    taken = {graph.name for graph in saved if not graph.name.endswith(_OLD_SUFFIX)}
    seen: set[str] = set()
    changed: dict[str, str] = {}
    for graph in saved:
        name = graph.name
        if name.endswith(_OLD_SUFFIX):
            wanted = name_after_graph(graph) or name.removesuffix(_OLD_SUFFIX)
        elif name in seen:
            wanted = name
        else:
            seen.add(name)
            continue
        changed[graph.id] = free_name(wanted, taken | seen)
        seen.add(changed[graph.id])
    return changed
