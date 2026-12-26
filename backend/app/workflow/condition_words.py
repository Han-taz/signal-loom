"""One Korean wording for every condition, and the way back from the words to the condition (P.1).

Whatever the app says about a condition, a person may type back. `read_condition` accepts exactly
the sentences of `describe_condition_ko`, because it describes what it read and compares.
"""

from __future__ import annotations

import re
from decimal import Decimal
from functools import lru_cache
from typing import Any

from pydantic import ValidationError

from app.workflow.strategy_spec import FORMULA_KINDS, IndicatorConditionSpec


def number_text(value: Decimal) -> str:
    return format(value.normalize(), "f")


def percent_text(value: Decimal) -> str:
    return f"{number_text(value * 100)}%"


LINE_NAMES = {
    "sma": "{}일 이동평균선",
    "ema": "{}일 지수이동평균선",
    "donchian_high": "최근 {}일 최고가",
    "donchian_low": "최근 {}일 최저가",
    "bollinger_upper": "볼린저밴드({}일) 상단",
    "bollinger_lower": "볼린저밴드({}일) 하단",
}
LEVEL_NAMES = {
    "rsi": "RSI({})",
    "drawdown_pct": "{}일 고점 대비 등락률",
    "disparity_pct": "{}일 이격도",
    "momentum_pct": "{}일 모멘텀",
    "macd_hist": "MACD 히스토그램",
    "bollinger_pct_b": "볼린저 %B({})",
    "atr_pct": "ATR({}) 비율",
}
COMPARE_KO = {
    "gt": "보다 높을 때", "gte": " 이상일 때", "lt": "보다 낮을 때", "lte": " 이하일 때",
    "crosses_above": " 위로 올라설 때", "crosses_below": " 아래로 내려갈 때",
}  # fmt: skip
CROSS_KO = {"crosses_above": "위로 뚫을 때", "crosses_below": "아래로 뚫을 때"}
# Digits and Latin letters whose Korean name ends in a consonant.
_CLOSED_SOUND = frozenset("013678LMNRlmnr")


def with_josa(word: str, after_consonant: str, after_vowel: str) -> str:
    """The word with the particle that fits its last sound: "RSI(14)가", "이동평균선이"."""
    last = next((ch for ch in reversed(word) if ch.isalnum()), "")
    closed = (ord(last) - ord("가")) % 28 != 0 if "가" <= last <= "힣" else last in _CLOSED_SOUND
    return word + (after_consonant if closed else after_vowel)


def money_ko(value: Decimal) -> str:
    """An amount the way Korean groups it: 100억, 7만 5,000."""
    if value != value.to_integral_value():
        return f"{value.normalize():,f}"
    rest, parts = int(value), []
    for size, unit in ((10**12, "조"), (10**8, "억"), (10**4, "만")):
        count, rest = divmod(rest, size)
        parts += [f"{count:,}{unit}"] if count else []
    return " ".join([*parts, *([f"{rest:,}"] if rest or not parts else [])])


def _more_ko(operator: str) -> str:
    return {"gt": "보다 많을 때", "lt": "보다 적을 때"}.get(operator, COMPARE_KO[operator])


def _describe_formula_ko(cond: IndicatorConditionSpec) -> str:
    """The conditions of `formula_rules.py`."""
    assert cond.threshold is not None
    level, operator = cond.threshold, cond.operator
    if cond.indicator in {"volume_ratio", "traded_value_ratio"}:
        name = "거래량" if cond.indicator == "volume_ratio" else "거래대금"
        times = "" if level == 1 else f"의 {number_text(level)}배"
        return f"{with_josa(name, '이', '가')} 직전 {cond.period}일 평균{times}{_more_ko(operator)}"
    if cond.indicator == "traded_value":
        return f"거래대금이 {money_ko(level)}{_more_ko(operator)}"
    if cond.indicator == "price":
        shown = f"{level.normalize():,f}"
        return f"가격이 {shown}{COMPARE_KO[operator]}"
    if cond.indicator in {"down_days", "up_days"}:
        did, did_not = ("떨어졌을", "떨어지지 않았을") if cond.indicator == "down_days" else ("올랐을", "오르지 않았을")
        return f"종가가 {cond.period}거래일 연속 {did if operator == 'gte' else did_not} 때"
    gap = cond.indicator == "gap_pct"
    what = "시가가 전날 종가보다" if gap else "종가가 전날보다"
    up, down = (("높을", "높지 않을"), ("낮을", "낮지 않을")) if gap else (("올랐을", "오르지 않았을"), ("내렸을", "내리지 않았을"))
    rises = level > 0 or (level == 0 and operator in {"gt", "lte"})
    did, did_not = up if rises else down
    beyond = (operator in {"gt", "gte"}) == rises
    if level == 0:
        return f"{what} {did if beyond else did_not} 때"
    amount = f"{percent_text(abs(level))} {'이상' if beyond and operator in {'gte', 'lte'} else '넘게'}"
    return f"{what} {amount} {did if beyond else did_not} 때"


def describe_condition_ko(cond: IndicatorConditionSpec) -> str:
    """Say one condition as a Korean phrase."""
    operator = cond.operator
    if cond.indicator in FORMULA_KINDS and cond.threshold is not None:
        return _describe_formula_ko(cond)
    if cond.kind == "indicator_threshold":
        name = LEVEL_NAMES.get(cond.indicator, cond.indicator + "({})").format(cond.period)
        assert cond.threshold is not None
        shown = percent_text(cond.threshold) if cond.indicator.endswith("_pct") else number_text(cond.threshold)
        return f"{with_josa(name, '이', '가')} {shown}{COMPARE_KO[operator]}"
    names = LINE_NAMES | {"atr_pct": "{}일 평균 변동폭", "rsi": "RSI({})", "momentum_pct": "{}일 수익률"}
    line = names.get(cond.indicator, cond.indicator + "({})").format(cond.period)
    if cond.kind == "price_vs_indicator":
        if operator in CROSS_KO:
            return f"종가가 {with_josa(line, '을', '를')} {CROSS_KO[operator]}"
        return f"종가가 {line}{COMPARE_KO[operator]}"
    other = names.get(str(cond.secondary_indicator), "{}").format(cond.secondary_period)
    if operator in CROSS_KO:
        return f"{with_josa(line, '이', '가')} {with_josa(other, '을', '를')} {CROSS_KO[operator]}"
    return f"{with_josa(line, '이', '가')} {other}{COMPARE_KO[operator]}"

# -- from the words to the condition ---------------------------------------------------------------

_N = r"\d+(?:\.\d+)?"
_OPERATORS = {words: k for k, words in COMPARE_KO.items()} | {f" {words}": k for k, words in CROSS_KO.items()}
_MORE = {"보다 많을 때": "gt", "보다 적을 때": "lt"}
_CMP = "|".join(re.escape(words) for words in sorted({**_OPERATORS, **_MORE}, key=len, reverse=True))


def _named(names: dict[str, str]) -> str:
    """Every name of a table with its number as a group, such as `sma__(\\d+)일 이동평균선`."""
    return "|".join(re.escape(text).replace(r"\{\}", r"\d{1,3}") for text in names.values())


_LINE = _named({**LINE_NAMES, "ma": "{}일 이동평균선"})
_SHAPE = re.compile(
    rf"(?:종가가 (?P<line>{_LINE})(?:을|를)?|(?P<first>{_LINE})[이가] (?P<second>{_LINE})(?:을|를)?"
    rf"|(?P<level>{_named(LEVEL_NAMES)})[이가] (?P<value>-?{_N})(?P<percent>%)?"
    rf"|(?P<ratio>거래량|거래대금)[이가] 직전 (?P<days>\d{{1,3}})일 평균(?:의 (?P<times>{_N})배)?"
    rf"|거래대금이 (?P<money>[\d,]+(?:조|억|만)?(?: [\d,]+(?:억|만)?)*)|가격이 (?P<price>[\d,]+(?:\.\d+)?))(?P<cmp>{_CMP})"
    rf"|종가가 (?P<run>\d{{1,2}})거래일 연속 (?P<runs>떨어졌을|떨어지지 않았을|올랐을|오르지 않았을) 때"
    rf"|(?P<gap>시가가 전날 종가보다|종가가 전날보다) (?:(?P<size>{_N})% (?P<beyond>이상|넘게) )?(?P<moved>높을|높지 않을|낮을|낮지 않을|올랐을|오르지 않았을|내렸을|내리지 않았을) 때"
)
_UNITS = {"조": 10**12, "억": 10**8, "만": 10**4, "": 1}


def _kind_of(words: str, names: dict[str, str]) -> tuple[str, int]:
    """The indicator and the period behind "20일 이동평균선"."""
    for kind, text in names.items():
        match = re.fullmatch(re.escape(text).replace(r"\{\}", r"(\d{1,3})"), words)
        if match is not None:
            return kind, int(match.group(1)) if match.groups() else 12
    raise AssertionError(words)


def _fields(found: re.Match[str]) -> list[dict[str, Any]]:
    """The conditions that the words may stand for. The caller keeps the one that says the same."""
    said = found.groupdict()
    operator = {**_OPERATORS, **_MORE}.get(said["cmp"] or "", "")
    if said["line"]:
        kind, period = _kind_of(said["line"], LINE_NAMES)
        return [{"kind": "price_vs_indicator", "indicator": kind, "period": period, "operator": operator}]
    if said["first"]:
        (kind, period), (second, length) = (_kind_of(said[k], LINE_NAMES) for k in ("first", "second"))
        lines = {"secondary_indicator": second, "secondary_period": length}
        return [{"kind": "indicator_cross", "indicator": kind, "period": period, "operator": operator, **lines}]
    level: dict[str, Any] = {"kind": "indicator_threshold", "period": 2, "operator": operator}
    if said["level"]:
        kind, period = _kind_of(said["level"], LEVEL_NAMES)
        value = Decimal(said["value"]) / (100 if said["percent"] else 1)
        return [{**level, "indicator": kind, "period": period, "threshold": value}]
    if said["ratio"]:
        kind = "volume_ratio" if said["ratio"] == "거래량" else "traded_value_ratio"
        return [{**level, "indicator": kind, "period": int(said["days"]), "threshold": Decimal(said["times"] or 1)}]
    if said["price"]:
        return [{**level, "indicator": "price", "threshold": Decimal(said["price"].replace(",", ""))}]
    if said["money"]:
        parts = re.findall(r"([\d,]+)([조억만]?)", said["money"])
        return [{**level, "indicator": "traded_value", "threshold": Decimal(sum(int(n.replace(",", "")) * _UNITS[u] for n, u in parts))}]
    if said["run"]:
        days = int(said["run"])
        kind = "down_days" if said["runs"].startswith("떨어") else "up_days"
        return [{**level, "indicator": kind, "period": days, "threshold": days, "operator": "lt" if "않" in said["runs"] else "gte"}]
    kind = "gap_pct" if said["gap"].startswith("시가") else "day_change_pct"
    size = Decimal(said["size"] or 0) / 100
    return [
        {**level, "indicator": kind, "threshold": threshold, "operator": sign}
        for threshold in dict.fromkeys((size, -size))
        for sign in ("gt", "gte", "lt", "lte")
    ]


@lru_cache(maxsize=4096)
def _condition_for(text: str) -> IndicatorConditionSpec | None:
    found = _SHAPE.fullmatch(text)
    for fields in _fields(found) if found is not None else ():
        try:
            condition = IndicatorConditionSpec.model_validate(fields)
        except ValidationError:
            continue
        if describe_condition_ko(condition) == text:
            return condition
    return None


def read_condition(text: str, at: int) -> tuple[IndicatorConditionSpec, int] | None:
    """The condition that starts at `at` in the app's own words, and where it ends."""
    found = _SHAPE.match(text, at)
    condition = _condition_for(found.group()) if found is not None else None
    return (condition, found.end()) if found is not None and condition is not None else None
