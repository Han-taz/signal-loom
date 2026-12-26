"""Everyday Korean about an open strategy, said again in sentences that the app's reader knows (P.1).

It works with the words of `glossary.py` and with the rules that the strategy has. It builds nothing:
what comes out is read by `rule_edits.py` like any other message. A message with one word that is not
in the glossary, or that could mean two things, comes back as `None` and nothing of it is used.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field, replace
from decimal import Decimal
from typing import Any, Literal

from pydantic import ValidationError

from app.copilot.changes import plain_facts, read_or_none, selling_rules
from app.copilot.glossary import BY_KEY, scanner
from app.copilot.signal_rewrite import Signals, signals_of
from app.domain.models import Symbol
from app.market.symbols import catalog_names, lookup_catalog_meta
from app.workflow.condition_words import describe_condition_ko, number_text, read_condition
from app.workflow.dna_parser import stocks_named, without_own_name
from app.workflow.models import WorkflowGraph
from app.workflow.sentence import same_condition
from app.workflow.sentence_words import plain_characters
from app.workflow.spoken import in_plain_spelling
from app.workflow.strategy_spec import IndicatorConditionSpec

Side = Literal["buy", "sell"]
_STOPS = {"stop": "stop_loss_pct", "target": "take_profit_pct", "trail": "trailing_stop_pct"}
_STOP_NAMES = {"stop_loss_pct": "손절", "take_profit_pct": "익절", "trailing_stop_pct": "추적 손절"}
_SIGNALS = frozenset(
    ["rsi", "upper", "lower", "middle", "line", "lines", "some_line", "low", "high", "dip", "macd", "dead_cross", "golden_cross", "volume", "fell"]
)
_COMPARES = frozenset(["at_least", "above", "at_most", "below", "cross_up", "cross_down", "negative", "positive"])
_UP = frozenset(["at_least", "above", "cross_up", "positive"])
_ENDS = frozenset(["remove", "keep", "stay", "nosell", "nobuy", "only_left", "sell", "buy", "set", "half", "double", "swap"])
# Words without a meaning for the rule. Everything else that the glossary does not know stops the reading.
_FILLER = re.compile(
    r"->|→|(?:하는|파는)\s*(?:거|것|건|걸|조건|규칙|방식)(?:는|은|을|를|도|로|으로)?(?=[\s,.]|$)|(?:과열(?:되면|됐을\s*땐?)|조금|넓게|좁게|빨리|늦게|일찍|확실하게)(?=\s)|(?:그|그거는?|그건|그것만?|이거|이건|이것|근데|혹시|이제|아예|그냥|바로|다시|좀|더|꼭|살짝|각각|일단|제발|절대|오히려|새로|전략|기존|이익|사기만\s*하게|한\s*번에?|주고|주문|걸린|걸어논|걸어둔|바짝|팍|고마|넘|너무|살짝만|끝까지|것도|ㄱㄱ|체결되게|체결|딱|이놈은|함께|타이트하게|빡빡하게|느슨하게|넉넉하게|널널하게|화끈하게|ㄱ|필터:|한방에|확|해라|해도|하고|것|노리는|터진|오직|거기에|지금|이미|자동으로|따로|기능|방식|목표|그때(?:도)?|기준|있는|정도|요즘|저는|제가|또|때마다)(?:은|는|이|을|도)?(?=[\s,.]|$)"
    r"|(?:그\s+(?=[가-힣])|종가|가격|주가|현재가|값|숫자|신호|종목|주식|규칙|조건|필터|하나)(?:이|가|을|를|은|는|도|만|으로|로|에)?(?=[\s,.]|$)"
    r"|(?:둘|셋)\s*다|(?:전부|모두|싹|다)(?=\s)|(?:할|일|될|있을|나올|나온)?\s*때(?:만|는|도|마다)?|(?:나오|나|날|뜨|되|이)(?:면|거나|\s*때도?)|(?:나와도|떠도|나도)"
    r"|(?:이랑|랑|하고|과|와|은|는|이|가|을|를|도|만|의|에서만|에서|에|까지|으로는|으로|로는|로|면|일|라|야|요|인|게|거|건|돼|된|줘|해|퍼|쪽|씩|싶어|서만|서)(?=[\s,.]|$|\d)"
    r"|(?<=[가-힣A-Za-z\d%])(?:이랑|랑|은|는|이|가|을|를|도|만|의|에서만|에서|에|까지|으로|로|면|일|씩)(?=[\s,.\d]|$)"
)
# Words that say the opposite of the one inside them.
_FIRST = re.compile(r"그대로\s*두지\s*말고")
_DIGIT = {"일": 1, "이": 2, "삼": 3, "사": 4, "오": 5, "육": 6, "칠": 7, "팔": 8, "구": 9}
# Spoken numbers, as voice typing writes them: "오 프로", "칠십오 이상". Only where a number has to stand.
_SPOKEN = re.compile(
    r"(?<![가-힣])(?:(?P<tens>[이삼사오육칠팔구])?(?P<ten>십)\s*(?P<ones>[일이삼사오육칠팔구])?|(?P<one>[일이삼사오육칠팔구]))"
    r"(?=\s*(?:프로|퍼센트|퍼(?![가-힣]*져))|\s*일\s*(?:선|저점|최저가|신고가|최고가|평균)|\s+(?:이상|이하|초과|미만|말고|넘))"
)


def in_digits(text: str) -> str:
    def value(m: re.Match[str]) -> str:
        if m["one"]:
            return str(_DIGIT[m["one"]])
        return str(10 * _DIGIT.get(m["tens"] or "일", 1) + _DIGIT.get(m["ones"] or "", 0))

    return _SPOKEN.sub(value, text)


# Polite forms and reasons. "빼주시고", "바꿔주실 수 있을까요?" ask like "빼고" and "바꿔줘".
_POLITE: tuple[tuple[re.Pattern[str], str], ...] = tuple(
    (re.compile(words), plain)
    for words, plain in (
        (r"\s*(?:ㅠ+|ㅜ+|ㅋ+|ㅎ+|;;+|\.{3,}|\^\^|~+)", " "),
        (r"(?:해\s*)?주시(?:고요?|구요?)", "고"),
        (r"주(?:시면\s*(?:정말\s*)?(?:감사하겠습니다|감사하겠습니당|고맙겠습니다|좋겠습니다|좋겠어요|돼요|됩니다)|시겠어요|시겠습니까|실\s*수\s*있(?:을까요|나요|어요|으세요)|실래요|셨으면\s*(?:좋겠어요|좋겠습니다|해요)|세요|십시오)\s*\?*", "줘"),
        (r"(?:부탁\s*(?:드려요|드립니다|드릴게요|해요|합니다)|바랍니다)", "해줘"),
        (r"(?:두|두시)(?:면\s*(?:돼요|됩니다)|고요|구요|시고요|시구요|시면\s*돼요|세요)", "두고"),
        (r"(?:둘게요|두겠습니다|그대로요)", "그대로"),
        (r"(?<=[가-힣])(?:고|구)\s*싶(?:어요|습니다|은데요|네요)", "줘"),
        (r"(?<=팔)(?:리)?도록|팔리게|팔려(?=\s|$)", "게"),
        (r"(?<=사)도록", "게"),
        (r"\s욕심\s*내지\s*않고(?=\s)", ""),
        (r"팔리(?=는|던)", "파"),
        (r"손절\s*(?:치|하)게|손절되게", "팔게"),
        (r"(?:제가\s*)?산\s*(?:가격|값)\s*기준(?:으로)?\s*(?=\d)", ""),
        (r"(?<=[가-힣])든(?:지)?(?=\s)", ""),
        (r"(?:하)?려(?:고|구)\s*(?:요|합니다|해요)", "줘"),
        (r"(?<=[가-힣])(?:지\s*말아)\s*줘", "지 마"),
        (r"(?:줭|주십시오|주십쇼)", "줘"),
        (r"(?<=익절)하(?:도록|게)", ""),
        (r"(?:셔도|아도|어도)\s*(?:돼요|됩니다|되고요)", "고"),
        (r"(?<=[가-힣])(?:고|구)요(?=[\s,.]|$)", "고"),
    )
)
# A clause that ends like this gives a reason. It is left out when a wish follows, and the answer names it.
_REASON = re.compile(
    r"(?:같아서|같아요|같네요|같은데|라서|이라|더라구요|더라고요|거든요|잖아요|는데요?|은데요?|인데요?|네요|싶어서|해서|돼서|져서|워서|려서|아파서|느낌이에요|느낌이라서|생각이라|편이라|모르겠어서|니까|이죠|죠|하더라|못하네요|봐서|들어가니까|갈라니까|않아서|하려는데|때문에|그런데)(?:요)?\s*(?=[,.!?]|$)|(?:같아서|더라구요|더라고요|거든요|라서|싶어서|아서|어서|해서|려서|니까|는데|은데|아니라서|때문에|그런데)(?:요)?(?=\s)"
)
_ASKS = re.compile(r"줘|빼고|없애고|바꿔|바꾸고|삭제|제거|추가|해제|놔두고|냅두고|그대로|올려|낮춰|줄여|늘려|팔아(?=\s*$)|팔게|사게|남겨")


def _asked(message: str) -> tuple[str, list[str]]:
    """The wish without polite forms, and the reasons that came before it."""
    text = message
    for words, plain in _POLITE:
        text = words.sub(plain, text)
    kept: list[str] = []
    reasons: list[str] = []
    rest = text
    while (found := _REASON.search(rest)) is not None:
        said, after = rest[: found.end()], rest[found.end() :]
        # Only the last sentence before the ending is the reason.
        cut = max(said.rfind(mark, 0, found.start()) for mark in ",.!?") + 1
        before, reason = said[:cut], said[cut:]
        if _ASKS.search(reason) is not None or not (after.strip(" ,.!?") or _ASKS.search(" ".join([*kept, before]))):
            kept.append(said)
        else:
            kept.append(before)
            reasons.append(reason.strip(" ,.!?"))
        rest = after.lstrip(" ,.!?") if not kept[-1].strip() else after
    return " ".join([*kept, rest]).strip(" ,"), reasons


def wish_in(message: str) -> str:
    """The part of a message that asks for something, without the reasons."""
    return _asked(message)[0]


# How a wish may end: "빼뿌라", "늘리도", "해라", "바꿔주이소".
_ENDING = re.compile(r"(?:뿌|삐|버리|버려|부)?(?:(?:해|하)?(?:라|래이|이소|주이소|소|이|세요|주세요|줘요|요|ㄱㄱ|됨|음|다)|(?:해)?도(?=\s*(?:$|[,.]|[가-힣]+(?:은|는)\s)))(?=[\s,.!~]|$)")
# The strategy, called by what it does: "삼전 rsi꺼", "이평전략에", "눌림목 엔비".
_CALLED = re.compile(r"(?:rsi|macd|이평|볼밴|볼린저|돌파|눌림목?|눌림|추세)\s*(?:전략|꺼|거|껀)(?:에다가|에|은|는|을|이)?(?=\s)|눌림목?(?=\s)|(?<=삼전\s)이평(?=\s)|(?<=삼성전자\s)이평(?=\s)", re.IGNORECASE)
_FROM_TO = re.compile(r"(?<=\d)(\s*(?:%|퍼센트|퍼|프로)?\s*(?:이상|이하|초과|미만)?|\s*일?\s*선\s*(?:위|아래))(?:에서|인\s*걸|인데)\s*(?=\d)")
_NUMBER = re.compile(r"(?P<n>\d+(?:\.\d+)?)\s*(?P<unit>%|퍼센트|퍼|프로|푸로|거래일|일|주)?")
_ALSO = re.compile(r"그리고|이고|하고|면서|인데|,|\.|!|~|;")
_QUESTION = re.compile(r"\?|(?:거지|맞지|맞아|이지|나요|까요|잖아|거야|건가|았나|었나|진짜야)\s*[.!~]*$|왜|언제|어떻게|얼마")


@dataclass(frozen=True)
class Plain:
    """The message in the reader's words. `stays` are selling rules that must still be there afterwards."""

    sentence: str
    stays: tuple[str, ...] = ()
    # Sentences without a word of a rule. They were left out, and the answer says so.
    remarks: tuple[str, ...] = ()


@dataclass(frozen=True)
class CannotDo:
    """Every word was understood, and the app has no such rule. The reason is true for this strategy."""

    ko: str
    en: str
    answers: tuple[str, ...] = ()


class _Unsure(Exception):
    """A word or a combination without one clear meaning."""


class _Cannot(Exception):
    def __init__(self, ko: str, en: str, *answers: str) -> None:
        self.found = CannotDo(ko, en, answers)


@dataclass(frozen=True)
class _Token:
    key: str
    text: str
    values: dict[str, str]
    start: int
    condition: IndicatorConditionSpec | None = None


@dataclass
class _Ref:
    """One thing of the rule that the message names, with the numbers and the comparison beside it."""

    key: str
    days: int | None = None
    slow: int | None = None
    numbers: list[Decimal] = field(default_factory=list)
    compares: list[str] = field(default_factory=list)
    condition: IndicatorConditionSpec | None = None  # Said in the app's own words.


def _tokens(text: str) -> list[_Token]:
    found: list[_Token] = []
    at = 0
    while at < len(text):
        if text[at].isspace():
            at += 1
            continue
        if (stop := _ALSO.match(text, at)) is not None:
            found.append(_Token("and" if stop.group() == "그리고" else "break", stop.group(), {}, at))
            at = stop.end()
            continue
        if (first := _FIRST.match(text, at)) is not None:
            at = first.end()
            continue
        if (whole := read_condition(text, at)) is not None:
            found.append(_Token("condition", text[at : whole[1]], {}, at, whole[0]))
            at = whole[1]
            continue
        for key, pattern in scanner():
            match = pattern.match(text, at)
            if match is not None and match.end() > at:
                found.append(_Token(key, match.group(), {k: v for k, v in match.groupdict().items() if v}, at))
                break
        else:
            match = _NUMBER.match(text, at)
            if match is not None:
                found.append(_Token("number", match.group(), {k: v for k, v in match.groupdict().items() if v}, at))
            else:
                match = _FILLER.match(text, at)
                if match is None or match.end() == at:
                    match = _WORD.match(text, at)
                    assert match is not None
                    found.append(_Token("unknown", match.group(), {}, at))
        at = match.end()
        if found and found[-1].start + len(found[-1].text) == at and found[-1].key in _ENDS and (ending := _ENDING.match(text, at)) is not None:
            at = ending.end()
    return found


_WORD = re.compile(r"[^\s,.!~;]+")
_SENTENCE_END = re.compile(r"(?:다|요|네|음|함|서|니까|는데|지만|거든|라서|해서|려고|싶어|자)$")
# A part with one of these can change what the wish means, whatever else stands in it.
_LOADED = re.compile(r"\d|않|안|못|아니|아이고|말|때|만|빼|없|면|또|혹|거나|제외|대신|이상|이하|신호|알림|주문|승인|규칙|조건|매수|매도|사고|사는|사게|팔|종목|주식|전략|가격|종가|평균|지표|자동|수동")


def _without_remarks(tokens: Sequence[_Token], text: str) -> tuple[list[_Token], list[str]]:
    """Leave out sentences that hold no word of a rule: "한방에 물리기 싫다", "추세 끝까지 묵는다".

    An unknown word beside known ones stops the reading, because it may change what they mean.
    """
    kept: list[_Token] = []
    remarks: list[str] = []
    run: list[_Token] = []

    def close(at_break: bool) -> None:
        if not run:
            return
        alone = not kept or kept[-1].key in _ENDS or kept[-1].key == "break"
        # With the words around it that have no token, such as "신호만" in "신호만 보내줘".
        since = kept[-1].start + len(kept[-1].text) if kept else 0
        said = text[since : run[-1].start + len(run[-1].text)].strip(" ,.!~;")
        if not alone or not (at_break or _SENTENCE_END.search(run[-1].text)) or _LOADED.search(said):
            raise _Unsure(run[0].text)
        remarks.append(said)
        run.clear()

    for token in tokens:
        if token.key == "unknown":
            run.append(token)
            continue
        close(token.key == "break")
        kept.append(token)
    close(True)
    return kept, remarks


def _phrases(tokens: Sequence[_Token]) -> list[list[_Token]]:
    """The message in parts of one wish each. A part ends with its verb, or at a comma after a number."""
    parts: list[list[_Token]] = []
    now: list[_Token] = []
    for token in tokens:
        if token.key == "break":
            # "손절, 익절 빼줘": names without a number wait for the verb.
            if any(t.key == "number" or t.key in {"half", "double", "gain", "loss", "limit", "market_order"} for t in now):
                parts.append(now)
                now = []
            continue
        if not now and token.key == "instead":
            continue  # "손절 없애지 마. 대신 ...": it only joins two sentences.
        if not now and parts and token.key in _ENDS and parts[-1][-1].key in _ENDS:
            # "팔게 바꿔줘", "빼는 게 아니라 그대로 둬": two verbs of one wish.
            parts[-1].append(token)
            continue
        now.append(token)
        if token.key in _ENDS:
            parts.append(now)
            now = []
    if now:
        parts.append(now)
    return parts


def _rising(condition: IndicatorConditionSpec) -> bool:
    return condition.operator in {"gt", "gte", "crosses_above"}


class _Reader:
    """Collects what the parts of one message change, against the rules that the strategy has."""

    def __init__(self, graph: WorkflowGraph, now: Signals, traded: Symbol, text: str) -> None:
        self.text = text
        self.words = ""  # The part that is read, with the particles that have no token.
        self.graph, self.now, self.traded = graph, now, traded
        reading = read_or_none(graph)
        self.value: dict[str, Any] = {f.slot: f.value for f in plain_facts(reading)} if reading is not None else {}
        self.stops: dict[str, Decimal | None] = {}
        self.sells_out: list[IndicatorConditionSpec] = []
        self.sells_in: list[IndicatorConditionSpec] = []
        self.buys: list[str] = []
        self.other: list[str] = []
        self.stays: list[str] = []
        self.only: set[str] | None = None  # The selling rules that stay alone.
        self.names_rest = False
        self.alone: set[str] = set()  # "상단에서만 팔아"
        self.last_old: _Ref | None = None

    # -- names ------------------------------------------------------------------------------------

    def _sales_now(self) -> str:
        return " / ".join(selling_rules(self.graph, ko=True) or ["없음"])

    def _known(self, ref: _Ref, side: Side) -> list[IndicatorConditionSpec]:
        """The rules of the strategy that the words can stand for."""
        rules = self.now.buys if side == "buy" else self.now.sells
        number = ref.numbers[0] if ref.numbers else None

        def is_meant(c: IndicatorConditionSpec) -> bool:
            if ref.condition is not None:
                same = (c.indicator, c.kind, c.period, c.secondary_period, c.threshold, _rising(c))
                return same == (ref.condition.indicator, ref.condition.kind, ref.condition.period, ref.condition.secondary_period, ref.condition.threshold, _rising(ref.condition))
            line = c.indicator in {"sma", "ema"}
            crosses = c.kind == "indicator_cross" and line
            if ref.key == "number":
                return number is not None and (
                    c.threshold == number or c.threshold == -number / 100 or c.period == number or c.secondary_period == number
                )
            if ref.key == "rsi":
                return c.indicator == "rsi" and (number is None or c.threshold == number)
            if ref.key == "macd":
                return c.indicator == "macd_hist"
            if ref.key in {"dead_cross", "golden_cross"}:
                return c.indicator == "macd_hist" or crosses
            if ref.key == "lines":
                return crosses and (c.period, c.secondary_period) == (ref.days, ref.slow)
            if ref.key == "line":
                return line and ref.days in {c.period, c.secondary_period}
            if ref.key == "middle":
                return line and not crosses and c.period == 20
            if ref.key == "some_line":
                return line
            if ref.key in {"upper", "lower"}:
                return c.indicator == f"bollinger_{ref.key}"
            if ref.key in {"low", "high"}:
                return c.indicator == f"donchian_{ref.key}" and ref.days in {None, c.period}
            return ref.key == "dip" and c.indicator == "drawdown_pct"

        return [c for c in rules if is_meant(c)]

    def _the_known(self, ref: _Ref, side: Side) -> IndicatorConditionSpec:
        found = self._known(ref, side)
        if len(found) == 1:
            return found[0]
        if found:
            raise _Unsure(ref.key)
        what = "사는" if side == "buy" else "파는"
        if side == "sell":
            raise _Cannot(
                f"이 전략에는 그 {what} 규칙이 없어요. 지금 파는 규칙: {self._sales_now()}.",
                f"This strategy has no such selling rule. It sells on: {' / '.join(selling_rules(self.graph, ko=False) or ['nothing'])}.",
            )
        raise _Unsure(ref.key)

    def _made(self, ref: _Ref, side: Side, like: IndicatorConditionSpec | None = None) -> IndicatorConditionSpec:
        """The condition that the words describe."""
        if ref.condition is not None:
            if ref.compares or ref.numbers:
                raise _Unsure("condition")
            return same_condition(ref.condition)
        compares = list(dict.fromkeys(ref.compares))
        if len(compares) > 1 and {"cross_down", "cross_up"} & set(compares):
            compares = [c for c in compares if c.startswith("cross")]
        if len(compares) > 1:
            raise _Unsure(ref.key)
        compare = compares[0] if compares else None
        number = ref.numbers[-1] if ref.numbers else None
        if len(ref.numbers) > 1:
            raise _Unsure(ref.key)
        up = compare in _UP if compare is not None else None
        crosses = {"cross_up": "crosses_above", "cross_down": "crosses_below"}
        operator: str
        made: dict[str, object]
        if ref.key == "number" and like is not None and number is not None:
            if like.kind != "indicator_threshold":
                raise _Unsure("number")
            if like.indicator == "rsi":
                return self._made(_Ref("rsi", numbers=[number], compares=compares), side, like)
            if like.indicator == "drawdown_pct":
                return same_condition(like.model_copy(update={"threshold": -number / 100}))
            raise _Unsure("number")
        if ref.key == "rsi":
            if number is None or compare in {"cross_up", "cross_down", "negative", "positive"}:
                raise _Unsure("rsi")
            default = "gte" if side == "sell" else "lte"
            operator = {"at_least": "gte", "above": "gt", "at_most": "lte", "below": "lt"}.get(compare or "", default)
            made = {"kind": "indicator_threshold", "indicator": "rsi", "period": 14, "operator": operator, "threshold": number}
        elif ref.key in {"line", "middle"}:
            days = ref.days if ref.key == "line" else 20
            if number is not None or days is None:
                raise _Unsure(ref.key)
            higher = up if up is not None else (ref.key == "middle") == (side == "sell")
            operator = crosses.get(compare or "", "gt" if higher else "lt")
            made = {"kind": "price_vs_indicator", "indicator": "sma", "period": days, "operator": operator}
        elif ref.key in {"upper", "lower"}:
            # "상단 닿으면" and "상단 넘으면" are one wish, and so are "하단 이하" and "하단 깨지면".
            if compare not in ({"cross_up", "cross_down", "at_least", "above", None} if ref.key == "upper" else {"cross_up", "cross_down", "at_most", "below", "at_least", None}):
                raise _Unsure(ref.key)
            operator = crosses.get(compare or "", "gt" if ref.key == "upper" else "lt")
            made = {"kind": "price_vs_indicator", "indicator": f"bollinger_{ref.key}", "period": 20, "operator": operator}
        elif ref.key in {"low", "high"}:
            if ref.days is None or number is not None or (up is not None and up != (ref.key == "high")):
                raise _Unsure(ref.key)
            made = {"kind": "price_vs_indicator", "indicator": f"donchian_{ref.key}", "period": ref.days, "operator": "gt" if ref.key == "high" else "lt"}
        elif ref.key == "volume":
            times = number if number is not None else Decimal(1)
            made = {"kind": "indicator_threshold", "indicator": "volume_ratio", "period": ref.days or 20, "operator": "gte" if number is not None else "gt", "threshold": times}
        elif ref.key == "dip":
            if ref.days is None or number is None:
                raise _Unsure("dip")
            made = {"kind": "indicator_threshold", "indicator": "drawdown_pct", "period": ref.days, "operator": "lte", "threshold": -number / 100}
        elif ref.key in {"macd", "dead_cross", "golden_cross", "lines"}:
            made = self._cross(ref, side, up)
        else:
            raise _Unsure(ref.key)
        try:
            return same_condition(IndicatorConditionSpec.model_validate(made))
        except ValidationError as exc:
            raise _Unsure(ref.key) from exc

    def _cross(self, ref: _Ref, side: Side, up: bool | None) -> dict[str, object]:
        higher = ref.key == "golden_cross" or (ref.key != "dead_cross" and (up if up is not None else side == "buy"))
        if ref.key == "lines":
            fast, slow = ref.days, ref.slow
        else:
            lines = {
                None if c.indicator == "macd_hist" else (c.period, c.secondary_period)
                for c in (*self.now.buys, *self.now.sells)
                if c.indicator == "macd_hist" or (c.kind == "indicator_cross" and c.indicator in {"sma", "ema"})
            }
            if ref.key == "macd" or lines == {None}:
                if ref.numbers and ref.numbers != [Decimal(0)]:
                    raise _Unsure("macd")
                return {"kind": "indicator_threshold", "indicator": "macd_hist", "period": 12, "operator": "gt" if higher else "lt", "threshold": 0}
            if len(lines) != 1 or None in lines:
                raise _Unsure(ref.key)
            fast, slow = next(line for line in lines if line is not None)
        return {
            "kind": "indicator_cross", "indicator": "sma", "period": fast, "secondary_indicator": "sma", "secondary_period": slow,
            "operator": "crosses_above" if higher else "crosses_below",
        }  # fmt: skip

    # -- one part ----------------------------------------------------------------------------------

    def read(self, part: Sequence[_Token]) -> None:
        self.words = self.text[part[0].start : part[-1].start + len(part[-1].text)]
        verbs = [t.key for t in part if t.key in _ENDS]
        body = [t for t in part if t.key not in _ENDS]
        for word in body:
            if word.key == "partial":
                raise _Cannot("일부만 파는 규칙은 없어요. 전략은 팔 때 산 주식을 모두 팔아요.", "No rule sells a part.")
            if word.key == "held_days":
                raise _Cannot("산 지 며칠이 지나면 파는 규칙은 없어요.", "No rule sells after a number of days.")
            if word.key == "amount":
                raise _Cannot("금액으로 사는 크기는 없어요. 자산의 비중(%)이나 주 수로 정해 주세요.", "The size is a share of the account or a number of shares.", "비중을 5%로 바꿔줘")
            if word.key == "other_market":
                raise _Cannot("코스닥과 다우 지수는 시장 조건으로 쓸 수 없어요. 코스피200, S&P500, 나스닥100은 돼요.", "Only KOSPI 200, S&P 500 and Nasdaq 100 can be the market.", "코스피200이 200일선 위일 때만 사게 해줘")
            if word.key == "trend":
                raise _Cannot("상승세나 하락장이 무엇인지 앱은 몰라요. 지수가 며칠선 위인지로 말해 주세요.", "Say it with an average of the index.", "코스피200이 200일선 위일 때만 사게 해줘")
        if any(t.key == "alerts" for t in body):
            if len(body) > 1:
                raise _Unsure("alerts")
            self.other.append("신호만 보내줘")
            return
        if any(t.key == "market" for t in body):
            self._market(body, verbs)
            return
        if (wait := next((t for t in body if t.key == "cooldown"), None)) is not None:
            if len(body) > 1:
                raise _Unsure("cooldown")
            self.other.append(f"쿨다운 {int(next(iter(wait.values.values())))}일로 바꿔줘")
            return
        old, new, side = self._refs(body)
        if self.saw_market and "nosell" in verbs and not (old or new):
            return  # "코스피가 120일선 아래면 사지 마, 팔지는 말고"
        if {t.key for t in body} == {"either"} and not (old or new):
            return  # "둘 중 하나만 걸려도 팔게" repeats how selling rules join anyway.
        if "buy" in verbs or "nobuy" in verbs:
            side = "buy"
        elif "sell" in verbs or "nosell" in verbs:
            if side == "buy":
                raise _Unsure("side")
            side = "sell"
        plain = set(verbs) - {"sell", "buy", "set"}
        if len(plain - {"keep", "stay"}) > 1 or (plain & {"remove", "nosell"} and plain & {"keep", "stay"}):
            raise _Unsure("two verbs")
        verb = next((v for v in verbs if v not in {"sell", "buy"}), verbs[0] if verbs else None)
        keys = {t.key for t in body}
        if verb in {"keep", "stay", "remove", "only_left"} and (moved := [r for r in (*old, *new) if r.key in _STOPS and len(r.numbers) > 1]):
            # "익절 15 -> 22 손절은 그대로": the level that moves belongs to no verb.
            self._change([], moved, "sell", None, set(), set(), body)
            old, new = [r for r in old if r not in moved], [r for r in new if r not in moved]
        if side == "buy" or verb in {"buy", "nobuy"}:
            self._dips([*old, *new])
        if "only_here" in keys:
            self._only_here([*old, *new], verb)
            return
        if verb == "nobuy":
            raise _Unsure("nobuy")
        if keys & {"size", "limit", "market_order"}:
            self._size_or_order(keys, old, new, body, verb)
        elif verb in {"keep", "stay"}:
            self._keep([*old, *new], side, keys)
        elif verb == "only_left":
            self._remove(old, "sell", set()) if old else None  # "데드크로스 말고 손절만으로"
            self._only(new, keys)
        elif verb == "nosell":
            self._remove([*old, *new] or ([self.last_old] if self.last_old else []), "sell", keys)
        elif verb == "remove":
            self._keep(old, side, set())  # "익절 말고 손절을 없애줘"
            self._remove(new, side, keys)
        else:
            self._change(old, new, side, verb, set(verbs), keys, body)

    def _refs(self, body: Sequence[_Token]) -> tuple[list[_Ref], list[_Ref], Side | None]:
        refs: list[_Ref] = []
        cut: int | None = None
        side: Side | None = None
        ahead: list[Decimal] = []  # "7% 손절은 없애고": the number stands before its name.
        for index, token in enumerate(body):
            last = refs[-1] if refs else None
            value = token.values
            if token.key == "number" and value.get("unit") not in {None, "일", "주", "거래일"} and index + 1 < len(body) and body[index + 1].key in _STOPS:
                ahead = [Decimal(value["n"])]
                continue
            if token.condition is not None:
                refs.append(_Ref("condition", condition=token.condition))
            elif token.key == "both_stops":
                refs += [_Ref("stop"), _Ref("target")]
            elif token.key in _STOPS:
                refs.append(_Ref(token.key, numbers=ahead))
                ahead = []
            elif token.key == "percent_stops":
                refs += [_Ref(name) for name, slot in _STOPS.items() if name != "trail" and slot in self.value and not any(r.key == name for r in refs)]
            elif token.key in {"gain", "loss", "from_peak", "loss_from_buy"}:
                number = Decimal(next(iter(value.values())))
                refs.append(_Ref({"gain": "target", "loss": "stop", "loss_from_buy": "stop", "from_peak": "trail"}[token.key], numbers=[number], compares=["said"]))
            elif token.key in _SIGNALS:
                if token.key in {"dead_cross", "golden_cross"} and last is not None and last.key in {"macd", "lines"}:
                    last.compares.append("cross_up" if token.key == "golden_cross" else "cross_down")
                    continue
                days = next((value[k] for k in ("days", "low", "high", "dipdays", "fast", "fast2", "voldays", "voldays2") if k in value), None)
                level = next((Decimal(value[k]) for k in ("dip", "times", "fell") if k in value), None)
                refs.append(_Ref(token.key, int(days) if days else None, int(slow) if (slow := value.get("slow") or value.get("slow2")) else None, [level] if level is not None else []))
            elif token.key == "number" and value.get("unit") in {"일", "거래일", "주"} and ((last is not None and last.key in _STOPS) or any(t.key == "size" for t in body)):
                raise _Unsure("unit")  # "손절 7일" is no percentage.
            elif token.key == "number":
                if last is None or (cut is not None and cut == len(refs)):
                    refs.append(_Ref("number", numbers=[Decimal(value["n"])]))
                else:
                    last.numbers.append(Decimal(value["n"]))
            elif token.key in _COMPARES:
                if last is None:
                    raise _Unsure(token.text)
                last.compares.append(token.key)
            elif token.key in {"instead", "as_well"}:
                if token.key == "instead" and (cut is not None or not refs):
                    if any(t.key in {"size", "limit", "market_order"} for t in body):
                        continue
                    raise _Unsure("instead")
                if token.key == "instead":
                    cut = len(refs)
            elif token.key in {"buy_side", "sell_side"}:
                found: Side = "buy" if token.key == "buy_side" else "sell"
                if side not in {None, found}:
                    raise _Unsure("side")
                side = found
        return (refs[:cut], refs[cut:], side) if cut is not None else ([], refs, side)

    def _dips(self, refs: Iterable[_Ref]) -> None:
        """"10% 빠졌을 때 사" on a strategy that buys a fall: the same high as before."""
        falls = [c for c in self.now.buys if c.indicator == "drawdown_pct"]
        for ref in refs:
            if ref.key == "fell" or (ref.key == "trail" and "said" in ref.compares):
                if len(falls) != 1:
                    raise _Unsure("fell")
                ref.key, ref.days, ref.compares = "dip", falls[0].period, []

    def _market(self, body: Sequence[_Token], verbs: Sequence[str]) -> None:
        """"코스피가 120일선 위일 때만 사게" and "아래면 사지 마" are one rule."""
        index = [t for t in body if t.key == "market"][-1].text.lower()
        lines = [t for t in body if t.key == "line"]
        sides = {t.key for t in body if t.key in _COMPARES}
        known = {"market", "line", "instead", "above", "below", "only_here"}
        if len(lines) != 1 or {t.key for t in body} - known or (sides, set(verbs) - {"set"}) not in [({"above"}, {"buy"}), ({"below"}, {"nobuy"})]:
            raise _Unsure("market")
        name = "S&P500" if "s&p" in index or "에스" in index else "나스닥100" if "나스닥" in index else "코스피200"
        self.other.append(f"{name}이 {lines[0].values['days']}일선 위일 때만 사게 해줘")
        self.saw_market = True

    def _only_here(self, refs: Sequence[_Ref], verb: str | None) -> None:
        """"상단에서만 팔아": the rules that are there stay, and the app asks before the others go."""
        if verb not in {"sell", None} or not refs:
            raise _Unsure("only_here")
        if any(ref.key not in _STOPS and not self._known(ref, "sell") for ref in refs):
            self._change([], list(refs), "sell", verb, {"sell"}, set(), ())  # A new rule, said with "때만".
            return
        for ref in refs:
            if ref.key not in _STOPS and ref.compares and _rising(self._made(ref, "sell")) != _rising(self._the_known(ref, "sell")):
                raise _Unsure(ref.key)
            if {"cross_up", "cross_down"} & set(ref.compares):
                raise _Unsure(ref.key)
        self.alone |= {text for ref in refs if (text := self._rule_text(ref, "sell")) is not None}

    def _ask_for_the_others(self) -> None:
        gone = {describe_condition_ko(c) for c in self.sells_out}
        gone |= {f"{_STOP_NAMES[s]} {number_text(self.value[s] * 100)}%" for s, level in self.stops.items() if level is None and s in self.value}
        others = [rule for rule in selling_rules(self.graph, ko=True) or [] if rule not in self.alone | gone]
        self.stays += sorted(self.alone)
        if not others:
            return
        drops = [f"{name}만 없애줘" for name in _STOP_NAMES.values() if any(o.startswith(f"{name} ") for o in others)]
        drops += [f"{describe_condition_ko(c)} 파는 조건 없애줘" for c in self.now.sells if describe_condition_ko(c) in others]
        raise _Cannot(
            f"그 규칙은 이미 있지만 이 전략은 다른 규칙으로도 팔아요: {self._sales_now()}. 다른 규칙을 없앨지 골라 주세요.",
            "That rule is there, but the strategy also sells on others. Choose what goes.",
            *dict.fromkeys((", ".join(drops), *drops)),
        )

    def _rule_text(self, ref: _Ref, side: Side | None) -> str | None:
        """The selling rule behind a name, as `selling_rules` writes it. None for a buying rule."""
        if ref.key in _STOPS:
            slot = _STOPS[ref.key]
            level = self.value.get(slot)
            if level is None:
                raise _Cannot(f"이 전략에는 {_STOP_NAMES[slot]}이 없어요. 지금 파는 규칙: {self._sales_now()}.", "This strategy has no such rule.")
            if ref.numbers and ref.numbers != [level * 100]:
                raise _Cannot(f"지금 {_STOP_NAMES[slot]}은 {number_text(level * 100)}%예요.", f"The level is {number_text(level * 100)}% now.")
            return f"{_STOP_NAMES[slot]} {number_text(level * 100)}%"
        if side == "buy":
            self._the_known(ref, "buy")
            return None
        return describe_condition_ko(self._the_known(ref, "sell"))

    def _keep(self, refs: Iterable[_Ref], side: Side | None, keys: set[str]) -> None:
        if "rest" in keys or "all_sales" in keys:
            return
        self.stays += [text for ref in refs if (text := self._rule_text(ref, side)) is not None]

    def _only(self, refs: Sequence[_Ref], keys: set[str]) -> None:
        if not refs or self.only is not None:
            raise _Unsure("only_left")
        self.only = {text for ref in refs if (text := self._rule_text(ref, "sell")) is not None}
        self.stays += sorted(self.only)

    def _remove(self, refs: Sequence[_Ref], side: Side | None, keys: set[str]) -> None:
        if "rest" in keys:
            if refs:
                raise _Unsure("rest")
            self.names_rest = True
            return
        if "all_sales" in keys and not refs:
            self.only = set()
            self.drops_all = True
            return
        if not refs and side == "sell" and self.last_old is not None:
            return  # "RSI 70 넘어도 들고 간다, 매도 조건에서 빼라" says it twice.
        if not refs or side == "buy":
            raise _Unsure("remove")
        for ref in refs:
            self._rule_text(ref, "sell")
            if ref.key in _STOPS:
                self.stops[_STOPS[ref.key]] = None
            else:
                self.sells_out.append(self._the_known(ref, "sell"))
                self.last_old = ref

    # -- new levels and new rules -------------------------------------------------------------------

    def _level(self, ref: _Ref, verbs: set[str]) -> Decimal:
        slot = _STOPS[ref.key]
        now = self.value.get(slot)
        shown = now * 100 if now is not None else None
        if verbs & {"half", "double"}:
            if shown is None:
                self._rule_text(ref, "sell")
            if ref.numbers or shown is None:
                raise _Unsure(ref.key)
            return Decimal(shown / 2 if "half" in verbs else shown * 2)
        if len(ref.numbers) == 2:
            if ref.numbers[0] != shown:
                self._rule_text(_Ref(ref.key, numbers=ref.numbers[:1]), "sell")
            return ref.numbers[1]
        if not ref.numbers and "set" in verbs and shown is not None and re.search(r"\d", self.text) is None:
            near = [shown * 6 / 10, shown * 15 / 10]
            raise _Cannot(
                f"{_STOP_NAMES[slot]}을 몇 %로 할지 말하지 않았어요. 지금은 {number_text(shown)}%예요.",
                f"It does not say which level. It is {number_text(shown)}% now.",
                *(f"{_STOP_NAMES[slot]} {number_text(n)}%로 바꿔줘" for n in near),
            )
        if len(ref.numbers) != 1:
            raise _Unsure(ref.key)
        return ref.numbers[0]

    def _by_or_to(self) -> None:
        """"5% 줄여줘" can mean by five or down to five. "5%로 줄여줘" cannot."""
        if _BY.search(self.words) is not None:
            raise _Unsure("by or to")

    def _change(
        self, old: list[_Ref], new: list[_Ref], side: Side | None, verb: str | None, verbs: set[str], keys: set[str], body: Sequence[_Token]
    ) -> None:
        if not new or keys & {"rest", "all_sales"}:
            raise _Unsure("change")
        self._by_or_to()
        if verb == "swap":
            if {r.key for r in new} != {"stop", "target"} or any(r.numbers for r in new):
                raise _Unsure("swap")
            self._rule_text(_Ref("stop"), "sell")
            self._rule_text(_Ref("target"), "sell")
            self.stops |= {"stop_loss_pct": self.value["take_profit_pct"] * 100, "take_profit_pct": self.value["stop_loss_pct"] * 100}
            return
        stops = [r for r in new if r.key in _STOPS]
        signals = [r for r in new if r.key not in _STOPS]
        # "손절 8 말고 5", "추적 손절 10 말고 6": one name, two numbers.
        if len(old) == 1 and old[0].key in _STOPS and len(new) == 1 and new[0].key == "number":
            stops, signals = [_Ref(old[0].key, numbers=[*old[0].numbers, *new[0].numbers])], []
            old = []
        for ref in stops:
            if "said" in ref.compares and "sell" not in verbs and "set" not in verbs:
                raise _Unsure(ref.key)
            slot, level = _STOPS[ref.key], self._level(ref, verbs)
            if self.stops.get(slot) not in {None, level}:
                raise _Unsure("two levels")
            self.stops[slot] = level
        if stops and old:
            for ref in old:
                self._remove([ref], "sell", set())
        if not signals:
            return
        if stops and old:
            raise _Unsure("change")
        if not old and len(signals) == 2 and _SWAPS.search(self.words) and signals[0].key == signals[1].key and signals[0].key != "line":
            old, signals = signals[:1], signals[1:]  # "10일 최저가를 5일 최저가로 바꿔"
        if side is None:
            side = self._side_of(old, signals)
        if side == "sell":
            self._new_sale(old, signals, verbs, keys, body)
        else:
            self._new_purchase(old, signals, keys, verbs, body)

    def _side_of(self, old: Sequence[_Ref], new: Sequence[_Ref]) -> Side:
        """"RSI 매도 기준 70 말고 80" names the side. Without it, the old value has to be on one side only."""
        named = old[0] if old else _Ref(new[0].key) if new[0].key in {"low", "high", "upper", "lower"} else None
        if named is None:
            raise _Unsure("side")
        both: tuple[Side, Side] = ("buy", "sell")
        sides = [s for s in both if self._known(named, s)]
        if len(sides) != 1:
            raise _Unsure("side")
        return sides[0]

    def _new_sale(self, old: list[_Ref], new: list[_Ref], verbs: set[str], keys: set[str], body: Sequence[_Token]) -> None:
        if len(new) > 1 and "either" not in keys:
            raise _Cannot(
                "파는 조건은 하나만 맞아도 모두 팔아요. 둘이 함께 맞아야 파는 규칙은 말로 만들 수 없어요.",
                "Each selling rule sells alone. A sale that needs two conditions at once cannot be made from words.",
            )
        gone = [self._the_known(ref, "sell") for ref in old]
        for ref in new:
            if ref.key == "fell":
                raise _Unsure("fell")
            if ref.key == "number" and not old:
                # "RSI 70 이상이어도 팔지 말고 80 이상이면 팔아", "70 넘어야만 팔아"
                meant = self._known(ref, "sell")
                if self.last_old is not None and self.last_old.key == "rsi":
                    ref.key = "rsi"
                elif len(meant) == 1:
                    gone.append(meant[0])
            same_side = self._known(_Ref(ref.key, None, ref.slow), "sell") if ref.key in {"rsi", "low", "high", "dip"} else []
            like = gone[0] if len(gone) == 1 else None
            if ref.key == "number" and like is None:
                raise _Unsure("number")
            made = self._made(ref, "sell", like)
            twins = [c for c in same_side if _rising(c) == _rising(made) and c != made]
            # "RSI 65만 넘어도 팔아" moves the level that is there. Another average is another rule.
            if not old and len(twins) == 1 and (ref.key == "rsi" or _SWAPS.search(self.words)):
                gone.append(twins[0])
            elif not old and _SWAPS.search(self.words) and not _ADDS.search(self.words):
                if len(self.now.sells) != 1:
                    raise _Unsure("set")
                gone.append(self.now.sells[0])
            self.sells_in.append(made)
        self.sells_out += gone

    def _new_purchase(self, old: list[_Ref], new: list[_Ref], keys: set[str], verbs: set[str], body: Sequence[_Token]) -> None:
        gone = [self._the_known(ref, "buy") for ref in old]
        if len(new) > 1 and keys & {"as_well", "either"}:
            # "MACD 말고도 50일선 위", "하단 이하 또는 RSI 30 이하": what is there already needs no change.
            there = [r for r in new if len(self._known(r, "buy")) == 1 and (not r.compares or self._made(r, "buy") in self.now.buys)]
            new = [r for r in new if r not in there]
        if len(new) != 1:
            raise _Unsure("buy")
        ref = new[0]
        like = gone[0] if len(gone) == 1 else None
        if ref.key == "number" and like is None:
            raise _Unsure("number")
        made = self._made(ref, "buy", like)
        said = describe_condition_ko(made)
        if gone:
            if len(self.now.buys) != 1:
                raise _Unsure("buy")
            self.buys.append(f"사는 조건을 {said}로 바꿔줘")
            return
        twins = [c for c in self.now.buys if c.indicator == made.indicator and c.kind == made.kind and _rising(c) == _rising(made)]
        either = "as_well" not in keys and ("either" in keys or _ALSO_BUYS.search(self.words) is not None)
        adds = _ADDS.search(self.words) is not None
        moves = made.indicator in {"rsi", "drawdown_pct"} or _SWAPS.search(self.words) is not None
        if twins and moves and len(self.now.buys) == 1 and not (either or adds or "as_well" in keys):
            self.buys.append(f"사는 조건을 {said}로 바꿔줘")
        elif either:
            self.buys.append(f"{said}도 사게 해줘")
        elif "as_well" in keys or _ONLY_THEN.search(self.words):
            self.buys.append(f"{said}만 사는 조건 추가해줘")
        else:
            raise _Unsure("buy")

    def _size_or_order(self, keys: set[str], old: list[_Ref], new: list[_Ref], body: Sequence[_Token], verb: str | None) -> None:
        if keys - {"size", "limit", "market_order", "instead", "number", "buy_side", "at_most", "at_least"} or verb not in {None, "set", "buy", "half", "double", "keep", "only_left"}:
            raise _Unsure("size")
        if verb == "keep":
            return
        orders = [t.key for t in body if t.key in {"limit", "market_order"}]
        if orders:
            if keys & {"number"}:
                raise _Unsure("order")
            self.other.append("지정가로 바꿔줘" if orders[-1] == "limit" else "시장가로 바꿔줘")
            return
        self._by_or_to()
        numbers = [n for r in (*old, *new) for n in r.numbers]
        now = self.value.get("equity_fraction")
        if verb in {"half", "double"} and not numbers and now is not None:
            numbers = [now * 100 / 2 if verb == "half" else now * 200]
        if len(numbers) == 2 and now is not None and numbers[0] == now * 100:
            numbers = numbers[1:]
        if len(numbers) != 1:
            raise _Unsure("size")
        self.other.append(f"비중을 {number_text(numbers[0])}%로 바꿔줘")

    # -- the result ----------------------------------------------------------------------------------

    saw_market = False
    drops_all = False

    def result(self) -> Plain:
        if self.drops_all and any(level is not None for level in self.stops.values()):
            raise _Unsure("all_sales")  # "손절 8%로 하고 파는 조건 다 빼줘"
        if self.names_rest:
            if self.only is None and not self.stays:
                raise _Unsure("rest")
            self.only = (self.only or set()) | set(self.stays)
        if self.only is not None:
            for slot, name in _STOP_NAMES.items():
                level = self.value.get(slot)
                if level is not None and slot not in self.stops and f"{name} {number_text(level * 100)}%" not in self.only:
                    self.stops[slot] = None
            self.sells_out += [c for c in self.now.sells if describe_condition_ko(c) not in self.only]
        if self.alone:
            self._ask_for_the_others()
        out = list(dict.fromkeys(c for c in self.sells_out if c not in self.sells_in))
        new = [c for c in dict.fromkeys(self.sells_in) if c not in self.now.sells]
        said = [f"{describe_condition_ko(c)} 파는 조건 없애줘" for c in out]
        said += [f"{describe_condition_ko(c)} 파는 조건 추가해줘" for c in new]
        for slot, level in self.stops.items():
            now = self.value.get(slot)
            if level is None:
                said += [f"{_STOP_NAMES[slot]}만 없애줘"] if now is not None else []
            elif now is None or now * 100 != level:
                said.append(f"{_STOP_NAMES[slot]} {number_text(level)}%{'로 바꿔줘' if now is not None else ' 추가해줘'}")
        # A rule that is to stay and to go at once was not understood.
        gone = {describe_condition_ko(c) for c in out} | {
            f"{_STOP_NAMES[s]} {number_text(self.value[s] * 100)}%" for s, level in self.stops.items() if s in self.value and level != self.value[s] * 100
        }
        if gone & set(self.stays):
            raise _Unsure("stays")
        if not (said or self.buys or self.other or self.stays or self.sells_in or self.stops):
            raise _Unsure("nothing")
        return Plain(", ".join([*self.other, *self.buys, *said]), tuple(dict.fromkeys(self.stays)))


_ADDS = re.compile(r"추가|넣어|붙여|달아|걸어|걸고|하나라도|또는|이?거나")
_ONLY_THEN = re.compile(r"(?:때|에서|이하|이상|위|아래)만(?!\s*(?:남|팔|파는|매도))|추가|필터|달아|붙여")
_SWAPS = re.compile(r"바꿔|바꾸|변경|교체|갈아타|기준")
_BY = re.compile(r"\d\s*(?:%|퍼센트|퍼|프로)?\s*(?:만큼|만|더)?\s*(?:줄여|줄이|늘려|늘리|올려|올리|낮춰|낮추|내려|높여|키워)")
_ALSO_BUYS = re.compile(r"(?:때|면|에|이하|이상|위|아래)도(?=\s|$)|도\s*(?:사|매수)")
_OTHER_STOCK = re.compile(r"말고|대신|바꿔|바꾸|갈아타|적용|써|쓰고")


def _other_stock(text: str, traded: Symbol) -> tuple[Symbol | None, str]:
    """"삼성전자 대신 네이버로 갈아타자": the new stock, and the message without the two names."""
    # "코스피 말고 나스닥 지수" is about the market. An index is never the stock of a strategy.
    others = stocks_named(re.sub(BY_KEY["market"].pattern, " ", text, flags=re.IGNORECASE)) - {traded}
    if not others:
        return None, text
    if len(others) != 1 or _OTHER_STOCK.search(text) is None:
        raise _Unsure("stock")
    stock = next(iter(others))
    rest = text
    for symbol in (stock, traded):
        for name in sorted({*_names(symbol)}, key=len, reverse=True):
            rest = re.sub(rf"{re.escape(name)}\s*(?:주식|종목)?\s*(?:에도|에서|으로|로|에|을|를|은|는)?", " ", rest, flags=re.IGNORECASE)
    rest = re.sub(r"(?:이\s*(?:전략|규칙)|전략|종목|(?<!파는\s)(?<!매도\s)(?:규칙|조건))(?:은|을|를|만|도)?(?=\s|$)|똑같(?:이|은)|그대로|갈아타\S*|적용\S*|써줘|쓰고\s*싶어", " ", rest)
    rest = re.sub(r"^\s*(?:말고|대신(?:에)?)\s*", " ", rest)
    rest = re.sub(r"^\s*(?:만\s*)?(?:바꿔\S*|바꾸고)\s*", " ", rest)
    return stock, rest.strip(" ,.")


_SYMBOLS: tuple[tuple[re.Pattern[str], str], ...] = tuple(
    (re.compile(words, re.IGNORECASE), plain)
    for words, plain in (
        # "RSI<=30 → RSI<25": the second one takes the place of the first.
        (r"(rsi\s*(?:<=|>=|<|>)\s*\d+)\s*(?:->|→|=>)\s*(?=rsi)", r"\1 말고 "),
        (r"(rsi)\s*>=\s*(\d+(?:\.\d+)?)", r"\1 \2 이상"), (r"(rsi)\s*<=\s*(\d+(?:\.\d+)?)", r"\1 \2 이하"),
        (r"(rsi)\s*>\s*(\d+(?:\.\d+)?)", r"\1 \2 초과"), (r"(rsi)\s*<\s*(\d+(?:\.\d+)?)", r"\1 \2 미만"),
        (r"\s>\s*(\d+\s*일\s*선)", r" \1 위"), (r"\s<\s*(\d+\s*일\s*선)", r" \1 아래"),
        (r"\s\+\s|\s&\s", ", "), (r"\(\s*(AND|OR)\s*\)", r" \1 "), (r"^매수에\s", "매수 조건에 "),
    )
)  # fmt: skip


def _in_symbols(text: str) -> str:
    for words, plain in _SYMBOLS:
        text = words.sub(plain, text)
    return text


def _without_names(text: str, symbol: Symbol) -> str:
    """The open strategy is about this stock, so its name says nothing. "카카오 20일선" is still a line."""
    for name in sorted(_names(symbol), key=len, reverse=True):
        text = re.sub(rf"(?<![가-힣A-Za-z\d]){re.escape(name)}(?:은|는|이|가|을|를|의|도|에)?(?=\s)", " ", text, flags=re.IGNORECASE)
    return text.strip()


def _names(symbol: Symbol) -> tuple[str, ...]:
    return (symbol.ticker, *catalog_names(symbol), *(("코덱스", "KODEX") if symbol.ticker == "069500" else ()))


def in_plain_words(message: str, graph: WorkflowGraph, *, on_unknown: Callable[[str], None] = lambda word: None) -> Plain | CannotDo | None:
    """The message in sentences of the reader, a true reason why it cannot be done, or None."""
    now = signals_of(graph)
    reading = read_or_none(graph)
    asked, reasons = _asked(in_digits(plain_characters(message)))
    text = in_plain_spelling(asked)
    if now is None or reading is None or _QUESTION.search(text) is not None:
        return None
    try:
        stock, text = _other_stock(text, reading.symbol)
        if stock is None:
            text = _without_names(without_own_name(text, reading.symbol), reading.symbol)
        text = _in_symbols(_FROM_TO.sub(r"\1 말고 ", _CALLED.sub(" ", text))).strip()
        reader = _Reader(graph, now, reading.symbol, text)
        if stock is not None:
            reader.other.append(f"{lookup_catalog_meta(stock).name_ko} 주식으로 바꿔줘")
        tokens, remarks = _without_remarks(_tokens(text), text)
        for part in _phrases(tokens):
            reader.read(part)
        return replace(reader.result(), remarks=(*reasons, *remarks))
    except _Cannot as exc:
        return exc.found
    except _Unsure as exc:
        on_unknown(str(exc))
        return None


