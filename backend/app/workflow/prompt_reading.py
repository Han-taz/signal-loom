"""Which words of a strategy sentence ended up in the strategy, and which did not (P.1).

The reading is checked against the strategy that was really built, whoever built it. A phrase
whose setting is not in that strategy is reported as not understood, and a setting no phrase asked
for is reported as an assumption.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Iterable
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.domain.models import Symbol
from app.market.symbols import lookup_catalog_meta
from app.workflow.condition_words import (
    COMPARE_KO,
    CROSS_KO,
    LEVEL_NAMES,
    LINE_NAMES,
    describe_condition_ko,
    number_text,
    percent_text,
    with_josa,
)
from app.workflow.sentence import Fact, Phrase, SentenceReading, facts_of, opposite, same_condition
from app.workflow.sentence_words import Token
from app.workflow.strategy_spec import (
    FORMULA_KINDS,
    CompareOp,
    IndicatorConditionSpec,
    RegimeFilterSpec,
    StrategySpec,
)

StrategySection = Literal["universe", "entry", "exit", "size", "run"]


class UnderstoodClause(BaseModel):
    """One phrase of the sentence and the setting it became."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    text: str
    start: int = Field(ge=0, description="Character offset in the prompt.")
    end: int = Field(ge=0)
    section: StrategySection
    meaning_ko: str


class StrategyAssumption(BaseModel):
    """A setting the sentence did not mention."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    section: StrategySection
    text_ko: str


class ClauseDifference(BaseModel):
    """A phrase that was understood but is built differently, or not at all."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    text: str
    asked_ko: str
    built_ko: str


class LeftOut(BaseModel):
    """A phrase that is not in the strategy, with the reason and a wording that works, when known."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    text: str
    reason_ko: str
    instead_ko: str = ""


class PromptUnderstanding(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    clauses: tuple[UnderstoodClause, ...] = ()
    not_understood: tuple[str, ...] = ()
    # Why, for the parts of `not_understood` whose reason is known.
    reasons: tuple[LeftOut, ...] = ()
    # The part of `not_understood` that was read but is not in the strategy as it was said.
    differences: tuple[ClauseDifference, ...] = ()
    assumptions: tuple[StrategyAssumption, ...] = ()
    # Sections without which no strategy can be built.
    missing: tuple[Literal["universe", "entry"], ...] = ()


_NUMBER = r"(?<![\w.])\d+(?:\.\d+)?"


_LINE_NAMES_EN = {
    "sma": "the {}-day average",
    "ema": "the {}-day exponential average",
    "donchian_high": "the {}-day high",
    "donchian_low": "the {}-day low",
    "bollinger_upper": "the upper Bollinger band ({})",
    "bollinger_lower": "the lower Bollinger band ({})",
}
_LEVEL_NAMES_EN = {
    "rsi": "RSI({})",
    "drawdown_pct": "the distance from the {}-day high",
    "disparity_pct": "the distance from the {}-day average",
    "momentum_pct": "{}-day momentum",
    "macd_hist": "the MACD histogram",
    "bollinger_pct_b": "Bollinger %B({})",
    "atr_pct": "ATR({}) ratio",
}
_COMPARE_EN = {
    "gt": "above", "gte": "at or above", "lt": "below", "lte": "at or below",
    "crosses_above": "crossing above", "crosses_below": "crossing below",
}  # fmt: skip


def indicator_name(indicator: str, period: int, *, ko: bool) -> str:
    names = LINE_NAMES | LEVEL_NAMES if ko else _LINE_NAMES_EN | _LEVEL_NAMES_EN
    return names.get(indicator, indicator.replace("_", " ") + "({})").format(period)


def compared(first: str, operator: CompareOp, second: str, *, ko: bool) -> str:
    if not ko:
        return f"{first} {_COMPARE_EN[operator]} {second}"
    if operator in CROSS_KO:
        return f"{with_josa(first, '이', '가')} {with_josa(second, '을', '를')} {CROSS_KO[operator]}"
    return f"{with_josa(first, '이', '가')} {second}{COMPARE_KO[operator]}"


def describe_condition_en(cond: IndicatorConditionSpec) -> str:
    how = _COMPARE_EN[cond.operator]
    if cond.indicator in FORMULA_KINDS and cond.threshold is not None:
        level = number_text(cond.threshold)
        streak = "" if cond.operator == "gte" else "not "
        return {
            "volume_ratio": f"volume is {how} {level} times its average of the {cond.period} days before",
            "traded_value_ratio": f"traded value is {how} {level} times its average of the {cond.period} days before",
            "traded_value": f"traded value is {how} {level}",
            "price": f"the price is {how} {level}",
            "day_change_pct": f"the change from the close before is {how} {percent_text(cond.threshold)}",
            "gap_pct": f"the opening gap from the close before is {how} {percent_text(cond.threshold)}",
            "down_days": f"the close has {streak}fallen {cond.period} days in a row",
            "up_days": f"the close has {streak}risen {cond.period} days in a row",
        }[cond.indicator]
    if cond.kind == "indicator_threshold":
        assert cond.threshold is not None
        name = _LEVEL_NAMES_EN.get(cond.indicator, cond.indicator + "({})").format(cond.period)
        shown = percent_text(cond.threshold) if cond.indicator.endswith("_pct") else number_text(cond.threshold)
        return f"{name} {how} {shown}"
    line = indicator_name(cond.indicator, cond.period, ko=False)
    if cond.kind == "price_vs_indicator":
        return f"price {how} {line}"
    assert cond.secondary_period is not None
    other = indicator_name(str(cond.secondary_indicator), cond.secondary_period, ko=False)
    return f"{line} {how} {other}"


def describe_exit_ko(spec: StrategySpec) -> str | None:
    """Say the rule-based exit, without stop loss and take profit; None when there is none."""
    if spec.exit is None:
        return None
    rules = [spec.exit.signal_exit] if spec.exit.signal_exit is not None else []
    if not spec.exit.exit_on_entry_false:
        return " 또는 ".join(describe_condition_ko(c) for c in rules) or None
    ends = [opposite(c) or c for c in spec.entry.conditions]
    joiner = " 또는 " if spec.entry.logic == "all" else ", 그리고 "
    texts = [joiner.join(describe_condition_ko(c) for c in ends), *map(describe_condition_ko, rules)]
    return " 또는 ".join(texts)


_GUARD_NAMES = {
    "stop_loss_pct": ("산 가격보다 {} 내리면 모두 팔아요", "손절"),
    "take_profit_pct": ("산 가격보다 {} 오르면 모두 팔아요", "익절"),
    "trailing_stop_pct": ("산 뒤 가장 높았던 가격보다 {} 내리면 모두 팔아요", "트레일링 스탑"),
}


def _describe_regime(regime: RegimeFilterSpec) -> str:
    action = "새로 사지 않아요" if regime.on_fail == "pause_buys" else "모두 팔고, 새로 사지도 않아요"
    line = "지수이동평균선" if regime.indicator == "ema" else "일선"
    return f"{with_josa(lookup_catalog_meta(regime.benchmark_symbol).name_ko, '이', '가')} {regime.period}{line} 아래면 {action}"


def describe_fact(fact: Fact, spec: StrategySpec | None) -> tuple[StrategySection, str] | None:
    """Say one setting, or return None when it needs no words of its own."""
    value = fact.value
    if fact.slot == "symbol" and isinstance(value, Symbol):
        return "universe", f"{lookup_catalog_meta(value).name_ko} ({value.ticker})"
    if fact.slot == "entry":
        return "entry", describe_condition_ko(value)
    if fact.slot == "signal_exit":
        return "exit", describe_condition_ko(value) if value is not None else "신호로는 팔지 않아요"
    if fact.slot == "exit_on_entry_false" and value:
        ends = describe_exit_ko(spec) if spec is not None else None
        return "exit", f"조건이 깨지면 모두 팔아요: {ends}" if ends else "조건이 깨지면 모두 팔아요"
    if fact.slot == "regime":
        return "entry", _describe_regime(value)
    if fact.slot in _GUARD_NAMES:
        rule, name = _GUARD_NAMES[fact.slot]
        return "exit", rule.format(percent_text(value)) if value is not None else f"{name} 없음"
    if fact.slot == "reentry_cooldown_bars":
        if value == 0:
            return "exit", "판 뒤에도 신호가 나면 다시 살 수 있어요(손절·익절로 판 날에는 사지 않아요)"
        return "exit", f"모두 판 뒤 {value}거래일 동안 다시 사지 않아요"
    if fact.slot == "equity_fraction":
        return "size", f"자산의 {percent_text(value)}까지 사요"
    if fact.slot == "tranche_fraction":
        return "size", f"한 번에 자산의 {percent_text(value)}씩 나눠 사요"
    if fact.slot == "max_equity_fraction":
        return "size", f"최대 자산의 {percent_text(value)}까지 담아요"
    if fact.slot == "min_drop_between_tranches_pct":
        return "size", f"평균 단가보다 {percent_text(value)} 더 내려야 다음 번을 사요"
    if fact.slot == "splits" and value:
        return "size", "여러 번에 나눠 사요"
    if fact.slot == "fixed_quantity":
        return "size", f"{number_text(value)}주까지 사요"
    if fact.slot == "order_kind":
        return "run", ORDER_KIND_KO[str(value)].removesuffix(".")
    if fact.slot == "ai_guard":
        return "run", "AI가 한 번 더 검토해요"
    return None


# What an order kind means for the user. Sales never depend on it.
ORDER_KIND_KO = {
    "market": "사고팔 때 바로 체결되게 주문해요(시장가, 미국은 현재가 근처 지정가).",
    "limit": "살 때는 신호가 난 가격의 지정가라 못 살 수도 있고, 팔 때는 바로 체결되게 주문해요.",
}

# Whose shares a strategy sells, by `own_shares_only`.
OWN_SHARES_TEXT = {
    True: ("이 전략이 산 주식만 팔아요.", "sells only shares that this strategy bought"),
    False: ("직접 산 주식도 함께 팔 수 있어요.", "may also sell shares you bought yourself"),
}

_FACTS_EN: dict[str, str] = {
    "stop_loss_pct": "stop loss {}",
    "take_profit_pct": "take profit {}",
    "trailing_stop_pct": "trailing stop {}",
    "equity_fraction": "buy up to {} of equity",
    "tranche_fraction": "buy {} of equity at a time",
    "max_equity_fraction": "hold at most {} of equity",
    "min_drop_between_tranches_pct": "next purchase after a fall of {}",
}


def describe_fact_en(fact: Fact) -> str:
    value = fact.value
    if fact.slot in _FACTS_EN:
        name = _FACTS_EN[fact.slot]
        return name.format(percent_text(value)) if value is not None else f"no {name.format('').strip()}"
    if isinstance(value, IndicatorConditionSpec):
        return f"{'sell' if fact.slot == 'signal_exit' else 'buy'} when {describe_condition_en(value)}"
    if isinstance(value, RegimeFilterSpec):
        action = "buy nothing" if value.on_fail == "pause_buys" else "sell everything and buy nothing"
        return f"{action} while {value.benchmark_symbol.canonical} is below its {value.period}-day {value.indicator.upper()}"
    if isinstance(value, Symbol):
        return value.canonical
    if fact.slot == "signal_exit":
        return "no sale on a signal"
    if fact.slot == "exit_on_entry_false":
        return "sell when the buy condition ends" if value else "no sale when the buy condition ends"
    if fact.slot == "entry_logic":
        return "every buy condition is needed" if value == "all" else "any buy condition is enough"
    if fact.slot == "fixed_quantity":
        return f"buy up to {number_text(value)} shares"
    if fact.slot == "reentry_cooldown_bars":
        return f"no purchase for {value} trading days after everything was sold"
    if fact.slot == "splits":
        return "buy in several steps" if value else "buy in one step"
    if fact.slot == "ai_guard":
        return "with an AI review" if value else "without an AI review"
    return f"{value} orders" if fact.slot == "order_kind" else f"{fact.slot} {value}"


def _same(fact: Fact) -> Fact:
    value = fact.value
    return Fact(fact.slot, same_condition(value)) if isinstance(value, IndicatorConditionSpec) else fact


def describe_fact_ko(fact: Fact) -> str:
    """Say any setting in Korean, also those that need no words in `describe_fact`."""
    if fact.slot in {"entry", "signal_exit"} and fact.value is not None:
        return f"{describe_condition_ko(fact.value)} {'사요' if fact.slot == 'entry' else '팔아요'}"
    if fact.slot == "entry_logic":
        return "사는 조건이 모두 맞아야 해요" if fact.value == "all" else "사는 조건 중 하나만 맞아도 돼요"
    if fact.slot == "exit_on_entry_false" and not fact.value:
        return "사는 조건이 끝나도 팔지 않아요"
    if fact.slot == "splits" and not fact.value:
        return "한 번에 사요"
    if fact.slot == "ai_guard" and not fact.value:
        return "AI 검토 없음"
    described = describe_fact(fact, None)
    return described[1] if described is not None else f"{fact.slot} {fact.value}"


def built_instead(fact: Fact, built: Iterable[Fact], *, ko: bool) -> str:
    """What a strategy has in the place of a setting it should have."""
    found = [f for f in built if f.slot == fact.slot and f != fact]
    if isinstance(fact.value, IndicatorConditionSpec):
        # Another rule on the same indicator is the likely mix-up; an unrelated one is not.
        same = [f for f in found if getattr(f.value, "indicator", None) == fact.value.indicator]
        found = same or ([f for f in found if f.value is None] if fact.slot == "signal_exit" else [])
    if not found:
        return "이 규칙이 없어요" if ko else "no such rule"
    return ", ".join(sorted(describe_fact_ko(f) if ko else describe_fact_en(f) for f in found))


def _sells(facts: Iterable[Fact]) -> bool:
    return any(
        f.value is not None and f.value is not False
        for f in facts
        if f.slot in {"signal_exit", "exit_on_entry_false", *_GUARD_NAMES}
    ) or any(isinstance(f.value, RegimeFilterSpec) and f.value.on_fail == "exit_all" for f in facts)


def assumptions_of(
    phrases: Iterable[Phrase], facts: Collection[Fact], spec: StrategySpec | None = None
) -> list[StrategyAssumption]:
    """What the strategy does although no phrase asked for it."""
    phrases = list(phrases)
    said = {_same(fact) for phrase in phrases for fact in phrase.facts}
    # "Sell when the buy condition ends" and "sell on its opposite" are one rule in two wordings.
    ends = {
        Fact("signal_exit", same_condition(o))
        for f in facts
        if f.slot == "entry" and (o := opposite(f.value)) is not None
    }
    if Fact("exit_on_entry_false", True) in said:
        said |= ends
    elif said & ends:
        said.add(Fact("exit_on_entry_false", True))
    unsaid = [f for f in facts if f.value is not None and f.value is not False and _same(f) not in said]
    found: list[StrategyAssumption] = []

    def add(section: StrategySection, text: str) -> None:
        found.append(StrategyAssumption(section=section, text_ko=text))

    if not _sells(facts):
        add("exit", "파는 조건이 없어 사고 나면 팔지 않아요.")
    weight = next((f for f in unsaid if f.slot == "equity_fraction"), None)
    if weight is not None:
        add("size", f"크기를 말하지 않아 자산의 {percent_text(weight.value)}까지 사도록 두었어요.")
    notes: dict[str, StrategySection] = {}
    for phrase in phrases:
        if phrase.token.note_ko:
            sold = any(f.slot in {"signal_exit", *_GUARD_NAMES} for f in phrase.facts)
            notes.setdefault(phrase.token.note_ko, "exit" if sold else "entry")
    for note, section in notes.items():
        add(section, note)
    for fact in sorted(unsaid, key=lambda f: f.slot):
        described = describe_fact(fact, spec)
        if described is not None and fact.slot not in {"equity_fraction", "order_kind"}:
            add(described[0], f"말하지 않은 설정이에요: {describe_fact_ko(fact)}.")
    order = next((f for f in unsaid if f.slot == "order_kind"), None)
    if order is not None:
        add("run", f"{ORDER_KIND_KO[order.value]} 주문은 내가 승인해야 나가요.")
    if spec is not None and _sells(facts):
        add("exit", OWN_SHARES_TEXT[spec.own_shares_only][0])
    return found


# Data that no node of the engine reads, so a rule about it can only be a substitute.
_MISSING_DATA = re.compile(
    r"외국인|외인|기관|연기금|수급|뉴스|공시|실적|\bPER\b|\bPBR\b|\bROE\b|배당\s*률"
    r"|\bnews\b|\bearnings\b|\bforeign",
    re.IGNORECASE,
)


def names_missing_data(phrase: str) -> bool:
    return _MISSING_DATA.search(phrase) is not None


# A reason may say that the app cannot do something only when no block and no formula can. What the
# sentence reader has no words for is offered as a formula, and a test parses each of these.
_FORMULA_KO = "이 말은 읽지 못했어요. 규칙 화면에서 '직접 쓴 수식이 맞으면 사기'나 '직접 쓴 수식이 맞으면 팔기'에 {} 같은 수식을 쓸 수 있어요."
_FORMULA_EN = "Not read from a sentence. Write a formula such as {} under \"Buy when my formula is true\" or \"Sell when my formula is true\" in the rule."


def formula_example(phrase: str) -> str | None:
    """A formula for a condition that the reader has no words for."""
    known = explain_unread(phrase)
    found = re.search(r"`([^`]+)`", known[1]) if known is not None else None
    return found.group(1) if found is not None else None


def _as_formula(example: str) -> tuple[str, str]:
    return _FORMULA_KO.format(f"`{example}`"), _FORMULA_EN.format(f"`{example}`")


_WHY_UNREAD: tuple[tuple[re.Pattern[str], str, str], ...] = (
    (
        re.compile(r"(?<![가-힣])(?:절반|반(?![가-힣])|반(?:만|은|을|씩|정도|쯤)|일부|조금|나머지)\S*\s.{0,20}(?:팔|매도|정리|들고|보유|남)|\bhalf\b", re.IGNORECASE),
        "일부만 파는 규칙은 없어요. 전략은 팔 때 산 주식을 모두 팔아요.",
        "There is no rule that sells only a part. A strategy sells all the shares it bought.",
    ),
    (
        _MISSING_DATA,
        "수급, 뉴스, 실적은 전략 조건으로 쓸 수 없어요. 가격과 거래량으로 계산한 조건만 돼요.",
        "Investor flows, news, and earnings cannot be conditions. Only rules made from prices and "
        "volume can.",
    ),
    (
        re.compile(r"매일|매주|매달|매월|\d+\s*시(?:에|마다)|아침마다|(?:월|화|수|목|금)요일|\bevery\s+(?:day|week|month|morning)\b", re.IGNORECASE),
        "날짜나 시각을 정해 사고파는 규칙은 없어요. 전략은 장중에 정해진 간격으로 조건을 확인하고, 조건이 맞을 때만 주문해요. '20일 고점보다 5% 내리면 조금씩 매수'처럼 조건으로 말해 주세요.",
        "There is no rule for a date or a time of day. A strategy checks its conditions at an interval while "
        "the market is open. Say a condition, such as \"buy in steps 5% below the 20-day high\".",
    ),
    (
        re.compile(r"적당히|적당한|알아서|좀\s*오르|조금\s*오르|많이\s*오르|좋을\s*때|좋으면|분위기", re.IGNORECASE),
        "얼마인지 말하지 않아 넣지 않았어요. '10% 오르면 팔아'처럼 숫자로 말해 주세요.",
        "No amount was named. Give a number, such as \"sell when it rises 10%\".",
    ),
    (
        re.compile(r"전날|전일|어제|하루\s*(?:만에|에)|the\s+day\s+before|yesterday", re.IGNORECASE),
        *_as_formula("close > 1.03 * close[1]"),
    ),
    (
        re.compile(r"거래\s*대금|traded\s+value", re.IGNORECASE),
        *_as_formula("close * volume > 2 * sma(close * volume, 20)[1]"),
    ),
    (
        re.compile(r"종가\s*(?:에|로|에서)(?![가-힣])|\bat\s+(?:the\s+)?clos(?:e|ing)\b", re.IGNORECASE),
        "종가에 맞춘 주문은 없어요. 전략은 장중에 정해진 간격으로 돌고, 그때의 현재가로 판단해 주문해요.",
        "There is no order at the close. A strategy runs at a set interval while the market is open "
        "and uses the price at that time.",
    ),
    (
        re.compile(r"^(?!.*\d\s*일?\s*선).*(?:주가|현재가|가격|시세|\bprice\b)", re.IGNORECASE),
        *_as_formula("close < 70000"),
    ),
    (
        re.compile(rf"^(?!.*(?:rsi|macd|atr|볼린저|평균|일\s*선|거래량|모멘텀|고점|저점|최고|최저|종가|수익|%|퍼)).*{_NUMBER}\s*(?:이하|이상|미만|초과|아래|위|넘|under|over|below|above)", re.IGNORECASE),
        "이 부분에서는 어떤 지표의 숫자인지 알 수 없었어요. RSI라면 'RSI 30 이하'처럼 말해 주세요.",
        "It does not say which indicator the number belongs to. For RSI, write \"RSI below 30\".",
    ),
    (
        re.compile(r"거래량|\bvolume\b", re.IGNORECASE),
        *_as_formula("volume[1] < 0.5 * sma(volume, 20)[1]"),
    ),
    (
        re.compile(r"(?:\d+|며칠|몇\s*일|일주일|한\s*달|보름)\s*(?:거래일|일|주|달|개월|년)?\s*(?:동안\s*|간\s*|만\s*|정도\s*)*(?:보유|홀딩|들고)"),
        "며칠 보유한 뒤 파는 규칙은 없어요.",
        "There is no rule that sells after a number of days.",
    ),
)


@dataclass(frozen=True)
class Impossible:
    """A wish that no rule can ever fulfil: why, and a sentence that works, in two languages."""

    reason_ko: str
    reason_en: str
    instead_ko: str
    instead_en: str


_RSI_LEVEL = re.compile(
    r"rsi\s*(?:\(\s*\d+\s*\)|\d+일)?\s*(?:지표|지수|값)?(?:가|이|은|는|를|을)?\s*(?:[<>]=?\s*)?(?P<n>-?\d+(?:\.\d+)?)(?![\d일])(?P<rest>.*)",
    re.IGNORECASE,
)
_UPWARDS = re.compile(r"이상|초과|넘|위|높|돌파|over|above|>", re.IGNORECASE)
_SALE = re.compile(r"팔|매도|청산|정리|sell|exit", re.IGNORECASE)
_STOP_LEVEL = re.compile(r"(?:손절|stop[\s_-]*loss)\D{0,6}(?P<n>\d+(?:\.\d+)?)\s*(?:%|퍼센트|프로)", re.IGNORECASE)
_SHARE = re.compile(r"(?:비중|자산의|allocation|position\s*size)\D{0,8}(?P<n>\d+(?:\.\d+)?)\s*(?:%|퍼센트|프로|percent)", re.IGNORECASE)


def why_impossible(phrase: str) -> Impossible | None:
    """The reason when a number lies outside what its measure can ever be. Checked before any model."""
    rsi = _RSI_LEVEL.search(phrase)
    if rsi is not None:
        level, up = Decimal(rsi["n"]), _UPWARDS.search(rsi.group()) is not None
        if level > 100 or level < 0 or (up and level == 100) or (not up and level == 0):
            sale = _SALE.search(phrase) is not None
            return Impossible(
                f"RSI는 0에서 100 사이의 값이라 {number_text(level)}{'을 넘는' if up else ' 아래인'} 날이 없어요. 그래서 이 조건은 한 번도 맞지 않아요.",
                f"RSI runs from 0 to 100, so it is never {'above' if up else 'below'} {number_text(level)}.",
                "RSI가 70을 넘으면 팔게 해줘" if sale else "RSI가 30 이하일 때만 사게 해줘",
                "Sell when RSI is above 70" if sale else "Buy only when RSI <= 30",
            )
    share = _SHARE.search(phrase)
    if share is not None and not 0 < Decimal(share["n"]) <= 100:
        return Impossible(
            f"비중은 0%보다 크고 100% 이하여야 해요. 빌려서 사는 주문은 없어서 {share['n']}%는 만들 수 없어요.",
            f"The share must be above 0% and at most 100%, so {share['n']}% cannot be built.",
            "비중을 20%로 바꿔줘", "Set allocation to 20%",
        )  # fmt: skip
    stop = _STOP_LEVEL.search(phrase)
    if stop is not None and not 1 <= Decimal(stop["n"]) <= 50:
        return Impossible(
            f"손절은 1%에서 50% 사이로 정할 수 있어요. {stop['n']}%는 만들지 않았어요.",
            f"A stop loss is between 1% and 50%, so {stop['n']}% was not built.",
            "손절 7%로 해줘", "Set the stop loss to 7%",
        )  # fmt: skip
    return None


def explain_unread(phrase: str) -> tuple[str, str] | None:
    """Why the reader has no rule for a phrase, in Korean and English, when the reason is known."""
    if (never := why_impossible(phrase)) is not None:
        return never.reason_ko, never.reason_en
    return next(((ko, en) for pattern, ko, en in _WHY_UNREAD if pattern.search(phrase)), None)


def unread_phrases(prompt: str, unread: list[Token]) -> list[str]:
    """The unread stretches of the sentence, as the user wrote them."""
    spans: list[tuple[int, int]] = []
    for token in unread:
        if spans and not prompt[spans[-1][1] : token.start].strip():
            spans[-1] = (spans[-1][0], token.end)
        else:
            spans.append((token.start, token.end))
    phrases = [prompt[start:end].strip(" \t,;.\n/+·") for start, end in spans]
    return [phrase for phrase in phrases if re.search(r"\w", phrase)]


def understand(prompt: str, reading: SentenceReading, spec: StrategySpec | None) -> PromptUnderstanding:
    """Compare what the sentence says with `spec`; None means that no strategy could be built."""
    built = {_same(f) for f in facts_of(spec)} if spec is not None else None
    kept: list[Phrase] = []
    unread = list(reading.unread)
    differences: list[ClauseDifference] = []
    for phrase in reading.phrases:
        wrong = [fact for fact in phrase.facts if built is not None and _same(fact) not in built]
        if built is None or not wrong:
            kept.append(phrase)
            continue
        unread.append(phrase.token)
        differences.append(
            ClauseDifference(
                text=prompt[phrase.token.start : phrase.token.end].strip(),
                asked_ko=", ".join(map(describe_fact_ko, wrong)),
                built_ko=", ".join(dict.fromkeys(built_instead(_same(f), built, ko=True) for f in wrong)),
            )
        )
    clauses: list[UnderstoodClause] = []
    for phrase in kept:
        said = [d for fact in phrase.facts if (d := describe_fact(fact, spec)) is not None]
        if not said and phrase.token.kind == "action" and phrase.token.value == "hold":
            said = [("exit", "팔지 않고 들고 있어요")]
        if not said:
            continue
        text = prompt[phrase.token.start : phrase.token.end].rstrip()
        clauses.append(
            UnderstoodClause(
                text=text,
                start=phrase.token.start,
                end=phrase.token.start + len(text),
                section=said[0][0],
                meaning_ko=", ".join(dict.fromkeys(text for _, text in said)),
            )
        )
    left_out = unread_phrases(prompt, sorted(unread, key=lambda t: t.start))
    reasons = [
        LeftOut(text=phrase, reason_ko=why[0], instead_ko=never.instead_ko if (never := why_impossible(phrase)) else "")
        for phrase in left_out
        if (why := explain_unread(phrase)) is not None
    ]
    missing: list[Literal["universe", "entry"]] = []
    if spec is None and "symbol" not in reading.values:
        missing.append("universe")
    if spec is None and not reading.entry:
        missing.append("entry")
    return PromptUnderstanding(
        clauses=tuple(clauses),
        not_understood=tuple(left_out),
        reasons=tuple(reasons),
        differences=tuple(differences),
        assumptions=tuple(assumptions_of(kept, facts_of(spec), spec)) if spec is not None else (),
        missing=tuple(missing),
    )
