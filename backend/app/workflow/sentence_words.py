"""The words of a strategy sentence: splits Korean or English prose into typed tokens (P.1).

Each character ends up in exactly one token. A word that no row of the table matches completely,
including its ending, becomes an `unknown` token. It is never skipped.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, replace
from decimal import Decimal
from typing import Literal

from pydantic import ValidationError

from app.domain.models import Symbol
from app.workflow.condition_words import read_condition
from app.workflow.strategy_spec import (
    CompareOp,
    IndicatorConditionSpec,
    IndicatorKind,
    PositionGuardSpec,
    RegimeFilterSpec,
    SizingSpec,
)

GuardField = Literal["stop_loss_pct", "take_profit_pct", "trailing_stop_pct"]
Action = Literal["buy", "sell", "hold", "pause", "keep"]
TokenKind = Literal[
    "symbol", "condition", "move", "regime", "market_pause", "guard", "no_guard", "guard_label", "action",
    "level", "money_level", "price", "split", "tranche", "max", "weight", "shares", "order", "ai", "cooldown", "budget",
    "band_side", "and", "or", "break", "else", "not", "part", "percent", "only", "filler", "unknown",
]  # fmt: skip


@dataclass(frozen=True)
class PriceMove:
    """A change in price. `down` and `up` are measured from the purchase or from a recent high."""

    direction: Literal["up", "down"]
    fraction: Decimal
    # "vague" for "많이 빠지면", which names no number. Only a purchase may fill one in.
    basis: Literal["unsaid", "purchase", "high", "vague"]
    period: int | None = None


@dataclass(frozen=True)
class Level:
    """A number and a comparison without an indicator, such as "70 이상이면"."""

    operator: CompareOp
    number: Decimal


Value = (
    Level | Symbol | IndicatorConditionSpec | PriceMove | RegimeFilterSpec | tuple[GuardField, Decimal] | Decimal | int | str | None
)


@dataclass(frozen=True)
class Token:
    kind: TokenKind
    start: int
    end: int
    value: Value = None
    # The ending of a condition: "때만", "거나", "까지".
    only: bool = False
    # "때도": this condition alone is enough as well.
    also: bool = False
    # The price moves over its line, as in "뚫고", "돌파", "올라서면". Being above it is a state.
    crossing: bool = False
    joins_or: bool = False
    joins_and: bool = False
    until: bool = False
    # The action is named before its conditions: "buy when ...", "매수는 ...".
    leads: bool = False
    endless: bool = False
    # What the reader filled in because the sentence left it open.
    note_ko: str = ""


def _verb(stem: str, will: str, did: str, past: str) -> str:
    """Endings of one verb. Before a negation the bare stem ends in 지."""
    return (
        rf"(?:{stem}(?:면서|면|고서|고|거나|며|는데|는|기만|기|지(?=\s*(?:않|못|마|말)))"
        rf"|{will}|{did}(?:다면|다)?|{past}(?:을|다면|으면|다가|고|거나))"
    )


_DO = _verb("하", "할", "한", "했") + r"|해서|해도|해"
_GO = _verb("가", "갈", "간", "갔") + r"|가서"
_COME = _verb("오", "올", "온", "왔") + r"|와서"
_FALL = _verb("지", "질", "진", "졌") + r"|져서"
_FULL = _verb("으", "을", "은", "었") + r"|(?:고|거나|는|기|지(?=\s*(?:않|못|마|말)))"
_BECOME = _verb("되", "될", "된", "됐") + r"|돼서"
_GET = _verb("나", "날", "난", "났") + r"|나서"
_RISE = _verb("르", "를", "른", "랐")
_STAND = _verb("서", "설", "선", "섰")
_LOWER = _verb("리", "릴", "린", "렸")

# What may follow a condition without changing it. `_marks` reads 만, 거나, and 까지 from it.
_ENDINGS = (
    r"(?:에서|에)?(?:는|만|도|의)|에선|엔|에서|에|(?:으로|로)(?:는|만)?"
    r"|이라면|라면|이면서|면서|이면|면|이고|고|이며|며|이거나|거나|이나|나|인데|인|일"
    r"|이랑|랑|와|과|까지(?:만)?|이|가|을|를|은|는|만|도|의|시"
    rf"|{_DO}|{_BECOME}|{_GET}|{_verb('뜨', '뜰', '뜬', '떴')}|{_verb('생기', '생길', '생긴', '생겼')}"
)
_AFTER = (
    r"\s*(?:때까지(?:만)?|때에만|때에는|때에|때만|때는|때|동안에만|동안에는|동안에|동안만|동안은|동안"
    r"|날에만|날에도|날에는|날만|날에|날|경우에만|경우에는|경우에|경우|시에만|시에는|시에|시|상태에서만|상태에서|상태일|상태이면|상태면|상태인|순간|한)"
    rf"|\s+있(?:을|는|으면|고|거나)|\s*(?:발생|도달|터치)(?:{_DO})?|\s*(?:신호|구간|영역)(?:가|이|에서|에)?(?:\s*(?:{_GET}|진입(?:\s*(?:{_DO}|시))))?"
)
_TAIL = rf"(?:{_ENDINGS}|{_AFTER}){{0,6}}"
_WORD_END = r"(?![가-힣A-Za-z0-9_])"

_PCT = r"\s*(?:%|퍼센트|퍼(?![가-힣])|퍼(?=로)|프로(?!그램)|푸로|percent\b)"
_N = r"\d+(?:\.\d+)?"
# A number inside a range such as 5~7% is not a level.
_NUM = rf"(?<![\d.~]){_N}"
_NOT_RANGE = r"(?!\s*~|-\d)"

_LINE = (
    r"(?:(?:{x}ema|지수\s*)?(?:{p}\d{{1,3}})\s*일\s*(?:{y}지수\s*(?=이)|ema\b)?\s*(?:단순\s*)?(?:이동\s*평균선?|이평선?|평균선?|선|sma\b|ma\b)?"
    r"|(?:sma|{z}ema|이동\s*평균선?|이평선?)\s*\(?\s*(?:{q}\d{{1,3}})\s*\)?\s*(?:일선|일|선)?)"
)


def _line(tag: str) -> str:
    """A moving average, with its period in group `<tag>1` or `<tag>2`."""
    return _LINE.format(x="", y="", z="", p=f"?P<{tag}1>", q=f"?P<{tag}2>").replace("(?:?P<", "(?P<")


_PRICE = r"(?:(?:종가|주가|현재가|가격|price|close)(?:가|이|는|은)?\s+(?:is\s+)?)?"
_ABOVE = rf"(?:뚫|넘)고\s*올라(?:{_GO}|{_COME}|{_STAND})|(?:위쪽|위로|위|이상|상회|상향\s*돌파|상향|돌파)(?:로)?(?:\s*(?:(?:올라)?(?:{_GO}|{_COME}|{_STAND})|돌파|넘어서|올라\s*있))?|(?:넘|뚫)(?:{_FULL}|어{_STAND}|어)?|높(?:{_FULL}|게)?|상회|올라(?:{_STAND})"
_BELOW = rf"(?:아래쪽|아래|밑|이하|하회|하향\s*(?:돌파|이탈)|하향|이탈|붕괴)(?:으로|로)?(?:\s*(?:(?:내려)?(?:{_GO}|{_COME})|떨어(?:{_FALL})|이탈|뚫(?:{_FULL})|빠(?:{_FALL})))?|깨(?:{_FALL}|면|고|거나)?|무너(?:{_FALL})|낮(?:{_FULL})?|내려(?:{_GO})|뚫고\s*내려(?:{_GO})"
_LINK = r"\s*(?:보다|을|를|의|에서|선)?\s*"
_FALLS = rf"(?:하락|조정|급락|손실)(?:\s*(?:{_DO}|{_GET}|{_BECOME}))?|떨어(?:{_FALL})|빠(?:{_FALL})|내(?:{_RISE.replace('르', '리').replace('를', '릴').replace('른', '린').replace('랐', '렸')})|내려(?:{_GO}|{_COME})|눌림|눌(?:{_LOWER})|dip\b|drops?\b|falls?\b"
_RISES = rf"(?:상승|수익|이익|급등)(?:\s*(?:{_DO}|{_GET}|{_BECOME}))?|오(?:{_RISE})|올라(?:{_GO})?|rises?\b|gains?\b"
# Money made or lost, which is always measured from the purchase.
_EARNED = rf"먹(?:{_FULL})|벌(?:면|고|거나|었을\s*때)?|남(?:{_FULL})|챙기(?:면|고)"
_LOST = rf"물(?:{_LOWER})|잃(?:{_FULL})|까먹(?:{_FULL})|손해(?:\s*(?:보면|나면|보고))?"
_BENCH_US = r"S&P\s*500|에스앤피\s*500|SPY|미국\s*시장|미장"
_BENCH_NASDAQ = r"(?:나스닥|nasdaq)(?:[\s-]*100)?(?!\s*일)|QQQ"
_BENCH_NAMES: tuple[tuple[str, str], ...] = (("NASDAQ:QQQ", _BENCH_NASDAQ), ("AMEX:SPY", _BENCH_US))
_BENCH_KR = r"(?:코스피|KODEX|코덱스)\s*200(?!\s*일)|코스피|069500|국장|국내\s*시장"
_STOP = r"(?:멈추|멈춰|중단|중지|금지|쉬|말|마라|마세요|마(?![가-힣])|않|안\s*(?:하|함|해))[가-힣]*"
_LABELS: tuple[tuple[GuardField, str], ...] = (
    ("trailing_stop_pct", r"(?:트레일링(?:\s*(?:스[탑톱](?:\s*로스)?|손절))?|추적\s*손절매?|trailing[\s_-]*stop(?:[\s_-]*loss)?)"),
    ("take_profit_pct", r"(?:익절|이익\s*실현|목표\s*수익|take[\s_-]*profit)"),
    ("stop_loss_pct", r"(?:손절매?|로스\s*컷|스[탑톱]\s*로스|stop[\s_-]*loss)"),
)  # fmt: skip
_ANY_LABEL = "|".join(label for _, label in _LABELS)
_LABEL_TAIL = r"(?:\s*(?:선|가격|가(?=\s|[:=\d-])|률|율|라인|폭|기준))?"
_BASIS = r"(?:(?:매수가|매입가|평단가?|평균\s*단가|진입가|산\s*가격|구매가)(?:격)?\s*(?:대비|보다|에서|기준(?:으로)?)?\s*)"
_DO_IT = rf"(?:{_DO}|한다|합니다|할게요?|할래요?|하자|해\s*줘요?|해\s*주세요|해요|하다가|하다|하되|하려고|되게|되도록|도록|을|를|은|는|도|만|시)"
_VERB_TAIL = rf"(?:\s*{_DO_IT}|\s*(?:뒤에?|후에?|다음에?)(?![가-힣])|\s*(?:줘요?|주세요|싶어요?|싶다)){{0,3}}"
_FOR = r"(?:\s*(?:동안|간|정도|이상|까지))*\s*만?\s*"
_HOLD = rf"(?:보유(?!\s*(?:종목|중|주식|기간|비중|수량|현금))|들고\s*(?:{_GO}|가|있(?:다가|다|는|기|고|어)?)|홀딩|가져(?:{_GO}|가))"
_COUNT = r"(?:\d+|한|두|세|네|다섯|여섯|열|몇|일|이|삼|육)"
_SPAN = rf"(?:{_COUNT}\s*(?:거래일|일|주일|주|달|개월|년|분기|시간|분|봉)|일주일|보름|하루|이틀|사흘|나흘|열흘|반년)"
_WANT = r"(?:래요?|게요?|거야|거예요|라|세요)(?![가-힣])"
# Volume jumps with verbs of its own.
_VOLUME_UP = rf"(?:터(?:{_FALL})|뛰(?:{_FULL})|늘(?:{_FULL}|어나(?:면|고|서)?)|증가(?:{_DO})?|급증(?:{_DO})?|커(?:{_FALL})|나오(?:면|고))"
_BUY = rf"(?:(?:사\s*)?모(?:으(?:는|고|기|면서|자|려고)|아(?:\s*(?:가(?:는|고|기|자)|줘|서)?))|(?<!과)매수|매입|진입|구매|(?:사|들어가|담)(?:고|서|면서|는|기|자|도록|게|줘요?|요|려고)|담아서?|담(?:는|기)|들어가|산다|사(?![가-힣])|사(?:라|세요)(?![가-힣])|살{_WANT}|산(?=\s*(?:뒤|후|다음)))"
_SELL = rf"(?:(?:전량|전부|모두|다|싹)\s*)?(?:(?<!과)매도|청산|정리|처분|팔{_WANT}|파세요|팔(?:아\s*버려|아\s*버리(?:고|자|게)|아서|아|고|기|자|면|도록|게)?|판다|파는)"
_POLITE = r"(?:\s*(?:줘요?|주세요|요))?"


def _at(sign: str) -> str:
    return rf"(?P<sign>[{re.escape(sign)}])?(?P<n>{_NUM}){_PCT}"


# After a level, one of these changes what the level means.
_CHANGES_LEVEL = rf"(?!\s*(?:이상|이하|초과|미만|이내|넘|~|{_FALLS}|{_RISES}|씩|비중))"

Build = Callable[[re.Match[str]], Token | None]


def _group(match: re.Match[str], *names: str) -> str | None:
    found = match.groupdict()
    return next((found[n] for n in names if found.get(n)), None)


def _token(kind: TokenKind, value: Value = None, **flags: bool | str) -> Build:
    return lambda m: replace(Token(kind, m.start(), m.end(), value), **flags)  # type: ignore[arg-type]  # names are Token fields


def _condition(
    match: re.Match[str],
    indicator: IndicatorKind,
    period: int,
    operator: CompareOp,
    threshold: Decimal | None = None,
    second: int | None = None,
    note_ko: str = "",
) -> Token | None:
    """Return None for a value the engine cannot use, so that it is reported instead of clamped."""
    try:
        condition = IndicatorConditionSpec(
            kind="indicator_cross" if second is not None
            else "indicator_threshold" if threshold is not None else "price_vs_indicator",
            indicator=indicator,
            period=period,
            secondary_indicator=indicator if second is not None else None,
            secondary_period=second,
            operator=operator,
            threshold=threshold,
        )  # fmt: skip
    except ValidationError:
        return None
    return Token("condition", match.start(), match.end(), condition, note_ko=note_ko)


def _days(match: re.Match[str], number: str, unit: str) -> int | None:
    """A period in trading days. A week is five of them."""
    raw = _group(match, number)
    if raw is None:
        return None
    return int(raw) * (5 if (_group(match, unit) or "일").startswith("주") else 1)


def _fraction(raw: str) -> Decimal:
    return Decimal(raw) / 100


def _average(match: re.Match[str]) -> IndicatorKind:
    return "ema" if re.search(r"ema|지수", match.group(), re.IGNORECASE) else "sma"


def _rsi(match: re.Match[str]) -> Token | None:
    period = int(_group(match, "p1", "p2") or 14)
    note = "" if _group(match, "p1", "p2") else f"RSI 기간은 {period}일로 두었어요."
    level, state = _group(match, "n", "n2"), _group(match, "state", "state2")
    word = (_group(match, "cmp", "cmp2") or "").lower()
    if level is None:
        assert state is not None
        low = state.startswith(("과매도", "oversold"))
        note += f" {'과매도' if low else '과매수'}는 RSI {30 if low else 70}{'이하' if low else '이상'}로 봤어요."
        return _condition(match, "rsi", period, "lte" if low else "gte", Decimal(30 if low else 70), note_ko=note.strip())
    if word:
        operator = _compare(word)
    elif state:
        operator = "lte" if state.startswith(("과매도", "oversold")) else "gte"
    else:  # "RSI 70까지"
        operator = "gte" if Decimal(level) >= 50 else "lte"
    if state and (operator in {"lt", "lte"}) != state.startswith(("과매도", "oversold")):
        return None
    return _condition(match, "rsi", period, operator, Decimal(level), note_ko=note)


def _level(match: re.Match[str]) -> Token | None:
    level = Level(_compare(match.group("cmp")), Decimal(match.group("n")))
    return Token("level", match.start(), match.end(), level)


def _compare(word: str) -> CompareOp:
    word = word.lower().strip()
    if word.startswith(("이하", "<=", "at most")):
        return "lte"
    if word.startswith(("이상", ">=", "at least")):
        return "gte"
    return "lt" if re.match(r"미만|아래|밑|낮|깨|내려|떨어|작|<|under|below", word) else "gt"


def _drop_from_high(match: re.Match[str]) -> Token | None:
    period = _days(match, "p", "unit") or (_days(match, "p2", "unit2") if "p2" in match.groupdict() else None)
    move = PriceMove("down", _fraction(match.group("n")), "high", period)
    return Token("move", match.start(), match.end(), move)


def _price_move(match: re.Match[str]) -> Token | None:
    up = _group(match, "up", "gain", "plus") is not None
    sign = _group(match, "sign", "sign2")
    if sign is not None and (sign == "+") != up:
        return None
    # "5% 하락" alone may mean a fall from a high; a profit or a loss is always one on the purchase.
    from_purchase = _group(match, "basis", "gain", "loss", "plus", "minus") is not None or (
        re.search(r"수익|이익|손실|손해|먹|벌|남|챙기|물리|물렸|잃", match.group()) is not None
    )
    raw = _group(match, "n", "n2", "n3")
    assert raw is not None
    move = PriceMove("up" if up else "down", _fraction(raw), "purchase" if from_purchase else "unsaid")
    return Token("move", match.start(), match.end(), move)


_LONGEST_PERIOD = 250


def _breakout(match: re.Match[str]) -> Token | None:
    period = _days(match, "p", "unit") or (_LONGEST_PERIOD if _group(match, "year") else None)
    low = re.search(r"저가|저점", match.group()) is not None
    note = "" if period else f"{'저가' if low else '고가'} 기간은 20일로 두었어요."
    if period is not None and (_group(match, "year") or 250 < period <= 265):
        period, note = _LONGEST_PERIOD, "1년(52주)은 250거래일로 봤어요."
    return _condition(match, "donchian_low" if low else "donchian_high", period or 20, "lt" if low else "gt", note_ko=note)


_TIMES = {"두": 2, "세": 3, "네": 4, "다섯": 5}
_DAY_WORDS = {"이틀": 2, "사흘": 3, "나흘": 4, "닷새": 5, "두": 2, "세": 3, "네": 4, "다섯": 5, "이": 2, "삼": 3, "사": 4, "오": 5}


def _streak(match: re.Match[str]) -> Token | None:
    raw = _group(match, "p", "p2")
    assert raw is not None
    days = _DAY_WORDS.get(raw) or int(raw)
    down = _group(match, "down", "down2") is not None
    return _condition(match, "down_days" if down else "up_days", days, "gte", Decimal(days))


DEFAULT_GAP = Decimal("0.02")


def _gap(match: re.Match[str]) -> Token | None:
    raw = _group(match, "n", "n2")
    size = _fraction(raw) if raw else DEFAULT_GAP
    up = _group(match, "up", "up2") is not None
    note = "" if raw else f"갭 크기를 말하지 않아 전날 종가보다 2% 이상 {'높게' if up else '낮게'} 시작한 때로 봤어요."
    return _condition(match, "gap_pct", 2, "gte" if up else "lte", size if up else -size, note_ko=note)


def _day_change(match: re.Match[str]) -> Token | None:
    up, sign, raw = _group(match, "up") is not None, _group(match, "sign", "sign2"), _group(match, "n", "n2")
    if _group(match, "up", "down") is None:
        up = sign != "-"
    elif sign is not None and (sign == "+") != up:
        return None
    if raw is None:
        return _condition(match, "day_change_pct", 2, "gt" if up else "lt", Decimal(0))
    size = _fraction(raw) * (1 if up else -1)
    return _condition(match, "day_change_pct", 2, "gte" if up else "lte", size)


_UNITS = {"조": 10**12, "억": 10**8, "만": 10**4, "천": 1000}


def _amount(text: str) -> Decimal:
    """"7만 5천", "100억", "70,000"."""
    total = Decimal(0)
    for number, unit in re.findall(rf"({_N})\s*([조억만천]?)", text.replace(",", "")):
        total += Decimal(number) * _UNITS.get(unit, 1)
    return total


def _price_level(match: re.Match[str]) -> Token | None:
    # A bare small number after "가격" is as likely a mistake as a price.
    if _group(match, "unit") is None and _amount(match["amount"]) < 1000:
        return None
    return _condition(match, "price", 2, _compare(match["cmp"]), _amount(match["amount"]))


def _money_level(match: re.Match[str]) -> Token | None:
    token = _price_level(match)
    return replace(token, kind="money_level") if token is not None else None


def _traded_value(match: re.Match[str]) -> Token | None:
    if (amount := _group(match, "amount")) is not None:
        return _condition(match, "traded_value", 2, _compare(match["cmp"]), _amount(amount))
    period, word, number = _group(match, "p"), _group(match, "word"), _group(match, "n")
    ratio = Decimal(_TIMES[word]) if word else Decimal(number or "2")
    notes = [
        "" if period else "평소 거래대금은 직전 20일 평균으로 봤어요.",
        "" if word or number else "급증은 평소의 2배 이상으로 봤어요.",
    ]
    return _condition(
        match, "traded_value_ratio", int(period or 20), "gte", ratio, note_ko=" ".join(filter(None, notes))
    )


def _volume(match: re.Match[str]) -> Token | None:
    period, word = _group(match, "p"), _group(match, "word")
    ratio = Decimal(_TIMES[word]) if word else Decimal(_group(match, "n") or ("1" if _group(match, "more") else "2"))
    notes = [
        "" if period else "평소 거래량은 직전 20일 평균으로 봤어요.",
        "" if word or _group(match, "n", "more") else "급증은 평소의 2배 이상으로 봤어요.",
    ]
    return _condition(
        match, "volume_ratio", int(period or 20), "gt" if _group(match, "more") else "gte", ratio,
        note_ko=" ".join(filter(None, notes)),
    )  # fmt: skip


VAGUE_FALL = Decimal("0.10")


def _vague_fall(match: re.Match[str]) -> Token:
    note = "얼마나 내려야 하는지 말하지 않아 20일 고점보다 10% 내린 때로 봤어요. 숫자로 말하면 바꿔요."
    return Token("move", match.start(), match.end(), PriceMove("down", VAGUE_FALL, "vague"), note_ko=note)


def _band_side(match: re.Match[str]) -> Token:
    upper = re.match(r"상", match.group()) is not None
    return Token("band_side", match.start(), match.end(), "upper" if upper else "lower")


def _two_lines(match: re.Match[str]) -> Token | None:
    first, second = int(_group(match, "a1", "a2") or 0), int(_group(match, "b1", "b2") or 0)
    word = re.sub(r"\s", "", match.group("how").lower())
    if first == second:
        return None
    if word.startswith(("골든", "golden", "데드", "dead")):
        first, second = sorted((first, second))
        operator: CompareOp = "crosses_above" if word.startswith(("골든", "golden")) else "crosses_below"
    elif re.match(r"상향|돌파|뚫(?!고내려)|넘|cross", word):
        operator = "crosses_above"
    elif re.match(r"하향|이탈|깨|뚫고내려|아래로", word):
        operator = "crosses_below"
    else:
        operator = "lt" if re.match(r"아래|밑|낮|이하", word) else "gt"
    return _condition(match, _average(match), first, operator, second=second)


def _named_cross(match: re.Match[str]) -> Token | None:
    golden = _group(match, "golden") is not None
    return _condition(
        match, _average(match), 5, "crosses_above" if golden else "crosses_below", second=20,
        note_ko=f"{'골든' if golden else '데드'}크로스는 5일선과 20일선으로 봤어요.",
    )  # fmt: skip


# The engine looks at the price at the time of each run. A backtest looks at the daily close.
CLOSE_NOTE = "전략은 장중에 정해진 간격으로 돌아서, 종가 대신 그때의 현재가로 판단해요."


def _price_word(match: re.Match[str]) -> Token:
    closing = re.match(r"종가|clos", match.group(), re.IGNORECASE)
    return Token("price", match.start(), match.end(), note_ko=CLOSE_NOTE if closing else "")


_CROSSING = re.compile(
    r"돌파|뚫|상향|넘어서|올라(?!\s*있)|위로\s*(?:가|갈|간|갔|오|올|온|와|왔)|\b(?:cross|break|move|rise)", re.IGNORECASE
)


def _price_line(operator: CompareOp) -> Build:
    def build(match: re.Match[str]) -> Token | None:
        note = CLOSE_NOTE if re.match(r"종가|close", match.group(), re.IGNORECASE) else ""
        token = _condition(
            match, _average(match), int(_group(match, "a1", "a2", "p3") or 0), operator, note_ko=note
        )
        over = operator == "gt" and _CROSSING.search(match.group()) is not None
        return replace(token, crossing=over) if token is not None else None

    return build


def _band(match: re.Match[str]) -> Token | None:
    upper = re.search(r"상단|상한|upper", match.group(), re.IGNORECASE) is not None
    return _condition(
        match, "bollinger_upper" if upper else "bollinger_lower", 20, "gte" if upper else "lte",
        note_ko="볼린저밴드 기간은 20일로 두었어요.",
    )  # fmt: skip


def _ratio(indicator: Literal["disparity_pct", "momentum_pct"], default: CompareOp) -> Build:
    def build(match: re.Match[str]) -> Token | None:
        level = _fraction(match.group("n")) * (-1 if match.group("sign") == "-" else 1)
        period, word = _group(match, "p"), _group(match, "cmp")
        if word is None and indicator == "disparity_pct" and level > 0:
            return None
        name = "이격도" if indicator == "disparity_pct" else "모멘텀"
        note = "" if period else f"{name} 기간은 20일로 두었어요."
        return _condition(
            match, indicator, int(period or 20), _compare(word) if word else default, level, note_ko=note
        )

    return build


def benchmark_of(name: str) -> Symbol:
    """The fund that stands for an index in a sentence. Without a US name it is the KOSPI 200."""
    found = next((code for code, words in _BENCH_NAMES if re.match(words, name, re.IGNORECASE)), "KRX:069500")
    return Symbol.parse(found)


def _regime(match: re.Match[str]) -> Token | None:
    period = int(_group(match, "a1", "a2") or 200)
    below = _group(match, "below", "bear") is not None
    try:
        regime = RegimeFilterSpec(
            benchmark_symbol=benchmark_of(match.group()),
            indicator="ema" if _average(match) == "ema" else "sma",
            period=period,
            # A sentence about the falling market says what to do then; the reader decides which.
            on_fail="exit_all" if below else "pause_buys",
        )
    except ValidationError:
        return None
    note = "" if _group(match, "a1", "a2") else "상승장과 하락장은 200일선으로 나눴어요."
    return Token("regime", match.start(), match.end(), regime, note_ko=note)


def _guard(field: GuardField, *, bare: bool = False) -> Build:
    def build(match: re.Match[str]) -> Token | None:
        sign = _group(match, "sign")
        if sign is not None and (sign == "+") != (field == "take_profit_pct"):
            return None
        level = _fraction(match.group("n"))
        try:
            PositionGuardSpec.model_validate({field: level})
        except ValidationError:
            return None
        note = f"단위 없이 말한 {match.group('n')}은(는) {match.group('n')}%로 봤어요." if bare else ""
        return Token("guard", match.start(), match.end(), (field, level), note_ko=note)

    return build


def _share(kind: Literal["weight", "tranche", "max"], limit: str) -> Build:
    def build(match: re.Match[str]) -> Token | None:
        raw = _group(match, "n", "n2", "n3")
        assert raw is not None
        level = _fraction(raw)
        return Token(kind, match.start(), match.end(), level) if 0 < level <= Decimal(limit) else None

    return build


def _shares(match: re.Match[str]) -> Token | None:
    try:
        SizingSpec(mode="fixed_qty", fixed_quantity=Decimal(match.group("n")))
    except ValidationError:
        return None
    return Token("shares", match.start(), match.end(), Decimal(match.group("n")))


def _cooldown(match: re.Match[str]) -> Token | None:
    days = int(match.group("n"))
    return Token("cooldown", match.start(), match.end(), days) if days <= 30 else None


def _action(name: Action) -> Build:
    def build(match: re.Match[str]) -> Token | None:
        text = match.group()
        return Token(
            "action", match.start(), match.end(), name,
            endless=re.match(r"계속|장기|쭉|오래|꾸준|평생", text) is not None,
            leads=re.search(r"(?:는|은|조건|신호|규칙|시점|:)\s*(?:은|는|이|:)?$", text) is not None
            and re.search(r"(?:하|사|파|있|가)는$", text) is None,
        )  # fmt: skip

    return build


_LEADS = r"(?:\s*(?:조건|신호|규칙|시점)(?:은|는|이|:)?|\s*(?:는|은)|\s*:)"
_BENCH_ANY = rf"(?:{_BENCH_US}|{_BENCH_NASDAQ}|{_BENCH_KR})"
_BENCH = rf"{_BENCH_ANY}(?:\s*(?:지수|ETF))?(?:이|가|은|는)?\s*"
_OVERSOLD = r"(?:과매도|과매수|oversold|overbought)"
_RSI_HEAD = r"(?:rsi|알에스아이)\s*(?:지표|지수|값)?\s*(?:\(\s*(?P<p1>\d{1,3})\s*일?\s*\)|(?P<p2>\d{1,3})일)?\s*(?:지표|값)?(?:가|이|은|는)?\s*"
_CMP_KO = r"이하|이상|초과|미만|아래|밑|위|넘|높|낮|깨|크|작|돌파"
_CMP_TAIL = rf"(?:로|으로)?(?:\s*(?:내려(?:{_GO}|{_COME})|떨어(?:{_FALL})|올라(?:{_GO}|{_COME}|{_STAND})|빠(?:{_FALL})))?(?:{_FALL}|{_FULL}|어도|어서도|어가(?:면|도|고)|어서(?:면|고))?"

_PRICE_WORD = r"(?:종가|주가|현재가|가격|시세|closing\s+price|price|close)(?:가|이|는|은)?"

_BUDGET = (
    r"\d+(?:\.\d+)?\s*만\s*원(?:어치|으로|씩|을|를)?|[\d,]{4,}\s*원(?:어치|으로|씩|을|를)?"
    r"|\$\s*[\d,.]*\d|\d+(?:\.\d+)?\s*달러(?:어치|로|씩|를)?"
)


def is_budget(phrase: str) -> bool:
    """True when the phrase is an amount of money and nothing else."""
    return re.fullmatch(rf"(?:{_BUDGET})", phrase.strip()) is not None


# An index with a rule of its own. The parser uses it to tell the index from the traded stock.
BENCHMARK_RULE = re.compile(
    rf"(?P<index>{_BENCH_ANY})(?:\s*(?:지수|ETF))?(?:이|가|은|는)?\s*"
    rf"(?:상승장|강세장|하락장|약세장|{_line('a')}(?:{_LINK}(?:{_BELOW}|{_ABOVE}))?)",
    re.IGNORECASE,
)

# The first row that matches a word completely takes it. Order matters where words overlap.
_ROWS: tuple[tuple[str, Build, bool], ...] = (
    # A holding time has no rule in the engine. It is named here so that no other row takes part of it.
    (rf"{_SPAN}{_FOR}{_HOLD}{_VERB_TAIL}", _token("unknown"), False),
    (rf"(?:(?P<p>\d{{1,2}}|두|세|네|다섯|이|삼|사|오)\s*(?:거래일|일)|(?P<p2>이틀|사흘|나흘|닷새))\s*(?:동안\s*|간\s*)?(?:연속(?:으로|해서)?|연달아|내리|계속(?:해서)?|째)\s*(?:종가(?:가|이)?\s*|주가(?:가|이)?\s*)?(?:(?P<down>{_FALLS})|(?P<up>{_RISES}))(?:\s*(?:한\s*)?(?:뒤|후)(?:에)?(?![가-힣]))?", _streak, True),
    (rf"(?:연속(?:으로|해서)?|연달아)\s*(?P<p>\d{{1,2}})\s*(?:거래일|일)\s*(?:동안\s*|간\s*)?(?:(?P<down>{_FALLS})|(?P<up>{_RISES}))", _streak, True),
    (r"(?:(?P<down>falls?|drops?|closes?\s+lower)|(?P<up>rises?|gains?|closes?\s+higher))\s*(?:for\s+)?(?P<p>\d{1,2})\s*(?:straight\s+days?|consecutive\s+days?|days?\s+in\s+a\s+row)", _streak, True),
    (rf"갭\s*(?:(?P<up>상승|업)|(?P<down>하락|다운))(?:이|으로)?(?:\s*(?P<n>{_NUM}){_NOT_RANGE}{_PCT}\s*(?:이상|넘게)?)?(?:\s*(?:{_DO}|{_GET}|출발(?:{_DO})?|시작(?:{_DO})?))?"
     rf"|(?P<n2>{_NUM}){_NOT_RANGE}{_PCT}\s*(?:이상|넘게)?\s*갭\s*(?:(?P<up2>상승|업)|(?P<down2>하락|다운))(?:이|으로)?(?:\s*(?:{_DO}|{_GET}|출발(?:{_DO})?|시작(?:{_DO})?))?", _gap, True),
    (rf"(?:전일|전날|어제|하루)\s*(?:종가\s*)?(?:대비|보다|만에|에)?\s*(?:(?P<sign>[+-])?(?P<n>{_NUM}){_NOT_RANGE}{_PCT}\s*(?:이상|넘게)?\s*)?(?:(?P<up>{_RISES})|(?P<down>{_FALLS}))"
     rf"|(?:전일|전날|어제)\s*(?:종가\s*)?대비\s*(?P<sign2>[+-])(?P<n2>{_NUM}){_NOT_RANGE}{_PCT}", _day_change, True),
    (rf"거래\s*대금(?:이|은|도)?\s*(?:(?P<amount>[\d,.]+\s*(?:조|억|만)(?:\s*\d+\s*(?:억|만))?)\s*(?:원|달러)?\s*(?:을|를)?\s*(?P<cmp>이상|초과|넘|이하|미만){_CMP_TAIL}"
     rf"|(?:(?:직전\s*|최근\s*)?(?:(?P<p>\d{{1,3}})일\s*)?(?:평소|평상시|평균|보통)(?:\s*거래\s*대금)?(?:의|보다|에)?\s*(?:대비|비해)?\s*)?(?:(?:(?P<n>{_NUM})|(?P<word>두|세|네|다섯))\s*배(?:\s*(?:이상|넘게|초과))?(?:로|가|나)?(?:\s*(?:{_VOLUME_UP}|넘(?:{_FULL})))?|(?:급증|폭증|폭발|{_VOLUME_UP})))", _traded_value, True),
    # "7만원 이하면 사고 8만원 넘으면 팔아": the second amount is a price when the first one is.
    (rf"(?P<amount>[\d,.]+\s*(?:만\s*(?:\d+\s*천)?|천)?)\s*(?P<unit>원|달러)\s*(?:을|를|보다)?\s*(?P<cmp>{_CMP_KO}){_CMP_TAIL}", _money_level, True),
    (rf"{_PRICE_WORD}\s*(?P<amount>[\d,.]+\s*(?:만\s*(?:\d+\s*천)?|천)?)\s*(?P<unit>원|달러)?\s*(?:을|를|보다)?\s*(?P<cmp>{_CMP_KO}){_CMP_TAIL}", _price_level, True),
    (rf"하락장(?:에서는|에서|에는|엔|에|이면|일\s*때는?)?\s*(?:신규\s*)?(?:매수(?:를|는)?\s*)?(?:하지\s*)?{_STOP}|(?:하락장|200일선)\s*필터", _token("market_pause"), False),
    (rf"{_BENCH}(?:(?P<bull>상승장|강세장)|(?P<bear>하락장|약세장)|{_line('a')}(?:{_LINK}(?:(?P<below>{_BELOW})|(?:{_ABOVE})))?)", _regime, True),
    (_BUDGET, _token("budget"), False),
    (rf"macd(?:\s*히스토그램)?(?:이|가|도|은|는)?\s*(?:양전환|양수|플러스|상승\s*전환|상승|골든\s*크로스|0\s*(?:이상|위|보다\s*(?:크|높))(?:{_FULL})?|0선?(?:을)?\s*(?:상향\s*)?돌파)",
     lambda m: _condition(m, "macd_hist", 12, "gt", Decimal(0), note_ko="MACD는 기본 기간(12·26·9)의 히스토그램으로 봤어요."), True),
    (rf"macd(?:\s*히스토그램)?(?:이|가|도|은|는)?\s*(?:음전환|음수|마이너스|하락\s*전환|데드\s*크로스|0\s*(?:미만|아래|보다\s*(?:작|낮))(?:{_FULL})?)",
     lambda m: _condition(m, "macd_hist", 12, "lt", Decimal(0), note_ko="MACD는 기본 기간(12·26·9)의 히스토그램으로 봤어요."), True),
    (rf"(?:(?:sma|ema|지수\s*이평선?)\s*)?{_line('a')}\s*(?:이|가|은|는|과|와|/|,)?\s*{_line('b')}\s*(?:을|를|의|이|보다|에서|위로|선)?\s*(?:sma\s*|ema\s*)?"
     rf"(?P<how>골든\s*크로스|데드\s*크로스|상향\s*돌파|하향\s*(?:돌파|이탈)|아래로\s*(?:뚫|내려)(?:{_FULL}|{_GO})?|{_BELOW}|{_ABOVE}|cross)", _two_lines, True),
    (r"(?:(?:sma|ema|이평선?|이동\s*평균선?|지수\s*이평선?)\s*)?(?:(?P<golden>골든\s*크로스|golden\s*cross)|데드\s*크로스|dead\s*cross)", _named_cross, True),
    (rf"(?:최근\s*)?(?:(?P<p>\d{{1,3}})\s*(?P<unit>거래일|일|주)\s*)?(?:최근\s*)?(?:전?고점|신?고가|최고가)\s*(?:대비|에서|보다)\s*-?(?P<n>{_NUM}){_NOT_RANGE}{_PCT}\s*(?:이상|넘게)?\s*(?:{_FALLS}|(?!\s*(?:이내|이하|미만|안|{_RISES})))", _drop_from_high, True),
    (rf"(?:drops?|falls?|dips?)\s*(?:by\s*)?(?P<n>{_NUM}){_PCT}\s*(?:from|below|off)\s*(?:the\s+|its\s+|a\s+)?(?:(?P<p>\d{{1,3}})[\s-]*(?P<unit>day)s?\s+)?high", _drop_from_high, True),
    (rf"(?P<n>{_NUM}){_PCT}\s*(?:dip|drop|off|below)\s*(?:from|below|off)?\s*(?:the\s+|its\s+|a\s+)?(?:(?P<p>\d{{1,3}})[\s-]*(?P<unit>day)s?\s+)?high", _drop_from_high, True),
    (rf"(?P<year>(?:1|일)\s*년)\s*(?:신고가|최고가)\s*(?:을|를|가)?\s*(?:돌파|갱신|경신|기록|찍(?:{_FULL})|넘(?:{_FULL})?|뚫(?:{_FULL})?)?", _breakout, True),
    (rf"(?:최근\s*)?(?:(?P<p>\d{{1,3}})\s*(?P<unit>거래일|일|주)\s*)?(?:신고가|전고점|최고가|돈치안(?:\s*채널)?(?:\s*상단)?|donchian)\s*(?:을|를|가)?\s*(?:상향\s*)?(?:돌파|상향|갱신|경신|기록|찍(?:{_FULL})|나오(?:면|고|는)|넘(?:{_FULL})?|뚫(?:{_FULL})?|breakout)?", _breakout, True),
    (r"(?:breaks?\s+(?:above\s+)?(?:the\s+|its\s+|a\s+)?)?(?P<p>\d{1,3})[\s-]*(?P<unit>day)s?\s+high(?:\s+breakout)?", _breakout, True),
    # "10일 저가" needs its period: a low of no stated length is the day's own.
    (rf"(?:최근\s*)?(?P<p>\d{{1,3}})\s*(?P<unit>거래일|일|주)\s*(?:중\s*)?(?:최저점|저점|저가)\s*(?:을|를|이|가|보다)?\s*(?:{_BELOW})", _breakout, True),
    (rf"(?:최근\s*)?(?P<p>\d{{1,3}})\s*(?P<unit>거래일|일|주)\s*(?:중\s*)?(?:최고점|고점|고가)\s*(?:을|를|이|가|보다)?\s*(?:{_ABOVE})", _breakout, True),
    (rf"거래량(?:이|은|도)?\s*(?:조건(?:을|은|이)?\s*)?(?:(?:직전\s*|최근\s*)?(?:(?P<p>\d{{1,3}})일\s*)?(?:평소|평상시|평균|보통\s*때|보통)(?:\s*거래량)?(?:의|보다|에)?\s*(?:대비|비해)?\s*)?"
     rf"(?:(?:(?P<n>{_NUM})|(?P<word>두|세|네|다섯))\s*배(?:\s*(?:이상|넘게|초과))?(?:로|가|나)?(?:\s*(?:{_VOLUME_UP}|넘(?:{_FULL})))?|(?P<more>많(?:{_FULL}|아지면?)|늘(?:{_FULL}))|(?:급증|폭증|폭발|{_VOLUME_UP}))", _volume, True),
    (r"volume\s*(?:is\s*)?(?:at\s+least\s*|over\s*|above\s*)?(?P<n>\d+(?:\.\d+)?)\s*(?:x|times)\s*(?:its\s+|the\s+)?(?:(?P<p>\d{1,3})[\s-]*days?\s*)?average", _volume, True),
    (r"(?:상단|하단|상한선|하한선)(?:을|를|에|까지)?(?:\s*(?:터치|도달|닿(?:으면|을|고)?))?", _band_side, True),
    (rf"(?:최근\s*)?(?:(?P<p>\d{{1,3}})\s*(?P<unit>거래일|일|주)\s*)?(?:신저가|전저점|최저가)\s*(?:을|를)?\s*(?:하향\s*)?(?:이탈|돌파|갱신|경신|깨(?:{_FALL}|면|고)?)", _breakout, True),
    (r"볼린저\s*(?:밴드\s*)?(?:의\s*)?(?:하단|상단|하한|상한)(?:선|밴드)?(?:을|를|에|까지)?(?:\s*(?:터치|도달|닿(?:으면|을|고)?))?|bollinger\s*(?:bands?\s*)?(?:lower|upper)(?:\s*band)?|(?:lower|upper)\s*bollinger(?:\s*band)?", _band, True),
    (rf"(?:(?P<p>\d{{1,3}})일\s*)?이격도(?:가|이)?\s*(?P<sign>[+-])?(?P<n>{_NUM}){_PCT}\s*(?P<cmp>{_CMP_KO})?", _ratio("disparity_pct", "lte"), True),
    (rf"(?:(?P<p>\d{{1,3}})일\s*)?(?:모멘텀|momentum)(?:이|가)?\s*(?P<sign>[+-])?(?P<n>{_NUM}){_PCT}\s*(?P<cmp>{_CMP_KO})?", _ratio("momentum_pct", "gte"), True),
    (rf"{_RSI_HEAD}(?:is\s+|falls?\s+|drops?\s+|goes\s+|rises?\s+|gets\s+)?(?:(?P<cmp2><=|>=|<|>|at\s+most|at\s+least|below|under|above|over)\s*(?P<n2>{_N})(?![\d.]|\s*~)"
     rf"|(?P<n>{_N}){_NOT_RANGE}\s*(?:선)?\s*(?:을|를|보다|선)?\s*(?:(?P<cmp>{_CMP_KO}|under|below|over|above|<=|>=|<|>){_CMP_TAIL}(?:\s*의?\s*(?P<state2>{_OVERSOLD}))?|(?P<state>{_OVERSOLD})|(?=까지)))", _rsi, True),
    (rf"(?:{_RSI_HEAD})?(?P<state>{_OVERSOLD})(?:권)?", _rsi, True),
    (rf"{_PRICE}{_line('a')}{_LINK}(?:{_BELOW})", _price_line("lt"), True),
    (rf"{_PRICE}{_line('a')}{_LINK}(?:{_ABOVE})", _price_line("gt"), True),
    (rf"{_PRICE}(?:(?:cross(?:es|ed|ing)?|breaks?|moves?|rises?)\s+)?(?:over|above)\s+(?:the\s+|its\s+)?(?P<p3>\d{{1,3}})[\s-]*days?\s*(?:simple\s+|exponential\s+)?(?:moving\s+average|ma|sma|ema)\b", _price_line("gt"), False),
    (rf"{_PRICE}(?:under|below)\s+(?:the\s+|its\s+)?(?P<p3>\d{{1,3}})[\s-]*days?\s*(?:simple\s+|exponential\s+)?(?:moving\s+average|ma|sma|ema)\b", _price_line("lt"), False),
    # A price has to be compared with something. "종가에 매수" and "주가 70000 이하" have no rule.
    (rf"{_PRICE_WORD}\s*(?:{_NUM}|[\d,]+)\s*(?:만\s*)?(?:원|달러)?\s*(?:{_CMP_KO}){_CMP_TAIL}", _token("unknown"), True),
    (rf"{_PRICE_WORD}(?:\s*기준(?:으로)?)?", _price_word, False),
    # A level without an indicator. The reader decides whether the sentence says which one.
    (rf"(?P<n>{_NUM}){_NOT_RANGE}\s*(?:을|를|보다)?\s*(?P<cmp>{_CMP_KO}|under|below|over|above|<=|>=|<|>){_CMP_TAIL}", _level, True),
    # Guards. A label takes the percentage on the side where it stands next to it, from left to right.
    *((rf"{label}{_LABEL_TAIL}\s*(?:없(?:이|고|음|어도?)|안\s*(?:함|하고|해)|(?:는|은|을|를)?\s*(?:절대\s*)?하지\s*(?:는\s*)?(?:않|마|말)\w*|(?:는|은)?\s*필요\s*없\w*){_POLITE}", _token("no_guard", field), False) for field, label in _LABELS),
    *((rf"{label}{_LABEL_TAIL}(?:은|는|을|를|이|가)?\s*[:=]?\s*{_BASIS}?{_at('+-')}{_NOT_RANGE}{_CHANGES_LEVEL}(?:으로|로|에서|에|까지만?|이고|이며|고|면|이면)?(?:\s*(?:{_verb('하', '할', '한', '했')}|해{_POLITE}|두고|둬|걸고|걸어)){{0,1}}", _guard(field), False) for field, label in _LABELS),
    *((rf"{_BASIS}?{_at('+-')}{_NOT_RANGE}\s*(?:에서|에|이면|면|로|의|시|되면|짜리|도달(?:하면|\s*시)?)?\s*{label}(?:{_LABEL_TAIL}{_VERB_TAIL})", _guard(field), False) for field, label in _LABELS),
    # "손절 7 익절 14" leaves the unit out.
    *((rf"{label}{_LABEL_TAIL}(?:은|는|을|를|이|가)?\s*[:=]?\s*(?P<sign>[+-])?(?P<n>{_NUM}){_NOT_RANGE}(?:으로|로)?(?=\s*(?:$|[,;/\n]|{_ANY_LABEL}|비중))", _guard(field, bare=True), False) for field, label in _LABELS),
    *((rf"{label}{_LABEL_TAIL}(?P<lead>\s*(?:은|는|[:=]))?{_VERB_TAIL}", _token("guard_label", field), False) for field, label in _LABELS),
    # Size.
    (rf"(?:투자\s*)?(?:비중|(?:전체\s*)?자산의|원금의|투자금의|자본의|계좌의)(?:은|는|을|를)?\s*[:=]?\s*(?P<n>{_NUM}){_NOT_RANGE}{_PCT}{_CHANGES_LEVEL.replace('|씩|비중', '')}(?:씩|만큼|만|으로|로|를|을)*"
     rf"|(?P<n2>{_NUM}){_PCT}\s*(?:의\s*)?(?:비중|투자|투입)(?:으로|로|만|만큼|을|를|{_DO})*|(?P<n3>{_NUM}){_PCT}\s*(?:만큼|어치|를|을|만)?(?=\s*(?:매수|진입|사고|사줘|사서|buy))", _share("weight", "1"), False),
    (rf"(?P<n>{_NUM}){_PCT}\s*씩(?:만|으로)?", _share("tranche", "0.5"), False),
    (rf"(?:최대|한도|총)(?:는|은)?\s*(?P<n>{_NUM}){_PCT}(?:까지만?|로|으로)*", _share("max", "1"), False),
    (rf"(?:조금씩|차곡차곡|여러\s*번)\s*(?:더\s*)?(?={_BUY})", _token("split"), False),
    (r"분할(?:해서|하여|로|해)?|나눠서?|나누어서?|tranches?|split", _token("split"), False),
    (r"(?P<n>(?<![\d.~])\d{1,6})\s*주(?!\s*(?:일|간|동안|뒤|후|전|연속))(?:씩|만|를|을)*", _shares, False),
    # Prices that move, without a stated high.
    (rf"(?:많이|크게|확|훅)\s*(?:{_FALLS})|급락(?:{_DO}|{_GET})?|폭락(?:{_DO}|{_GET})?", _vague_fall, True),
    (rf"(?P<basis>{_BASIS})?(?:(?P<sign>[+-])?(?P<n>{_NUM}){_NOT_RANGE}{_PCT}\s*(?:이상|넘게)?\s*(?:(?P<up>{_RISES}|{_EARNED})|(?P<down>{_FALLS}|{_LOST}))"
     rf"|(?P<sign2>[+-])?(?:(?P<gain>수익률?|이익)|(?P<loss>손실률?))(?:이|가)?\s*(?P<n2>{_NUM}){_PCT}(?:\s*(?:이상|넘게))?(?:\s*(?:{_BECOME}|{_GET}|{_RISE}|도달))?"
     rf"|(?:(?P<plus>\+)|(?P<minus>-))(?P<n3>{_NUM}){_PCT}(?=\s*(?:되|이면|면|에서|에|도달|일)))", _price_move, True),
    (rf"(?:drops?|falls?|dips?)\s*(?:by\s*)?(?P<n>{_NUM}){_PCT}", lambda m: Token("move", m.start(), m.end(), PriceMove("down", _fraction(m.group("n")), "unsaid")), False),
    # Orders and checks.
    (r"시장가(?:로)?(?:\s*주문(?:으로)?)?|market\s*orders?", _token("order", "market"), False),
    (r"지정가(?:로)?(?:\s*주문(?:으로)?)?|limit\s*orders?", _token("order", "limit"), False),
    (rf"ai\s*(?:검토|확인|필터|가드)(?:{_VERB_TAIL}|\s*추가)", _token("ai"), False),
    (r"쿨다운\s*(?P<n>\d{1,3})\s*(?:일|봉|bars?)?", _cooldown, False),
    # Actions. The negated ones come first.
    (rf"(?:신규\s*|추가\s*)?(?:매수|진입)(?:는|은|를|을)?\s*(?:하지\s*)?{_STOP}|(?:사|담)지\s*(?:는\s*)?{_STOP}|안\s*(?:사|산|담)[가-힣]*", _action("pause"), False),
    (r"매도(?:는|은|를|을)?\s*(?:하지\s*)?(?:말|마|않|안\s*(?:하|함|해)|없이)[가-힣]*|팔지\s*(?:는\s*)?(?:말|마|않)[가-힣]*|안\s*(?:팔|판)[가-힣]*", _action("keep"), False),
    (rf"(?:매수|진입){_LEADS}", _action("buy"), False),
    (rf"{_SELL}{_LEADS}", _action("sell"), False),
    (rf"{_BUY}{_VERB_TAIL}|\b(?:buy|enter|entry)\b", _action("buy"), False),
    (rf"{_SELL}{_VERB_TAIL}|\b(?:sell|exit)\b", _action("sell"), False),
    (rf"(?:(?:계속(?:해서)?|장기(?:간|적으로|로)?|쭉|오래|꾸준히|평생)\s*)?{_HOLD}{_VERB_TAIL}|\bhold(?:ing)?\b", _action("hold"), False),
    (r"일\s*때(?:는|에는|에)?", _token("filler"), False),
    # Joints.
    (r"그렇지\s*않으면|아니면|그\s*외에는?", _token("else"), False),
    (r"또는|혹은|\bor\b", _token("or"), False),
    (r"그리고|동시에|이면서|\band\b|\bthen\b|&|및", _token("and"), False),
    (r"(?:아니|아닌|아닐|아님|않|말고|말아|못|없|제외|빼고|금지|외에)[가-힣]*|마(?:라|세요)?|안|\b(?:not|don'?t|never|without|except|unless|no)\b", _token("not"), False),
    (r"(?:절반|반|일부|조금|약간)(?:만|씩|을|은|는|정도)?|half", _token("part"), False),
    (rf"[+-]?(?P<n>{_N}){_PCT}(?:만|를|을|는|은|로|으로)?", _token("percent"), False),
    (r"\b(?:only|while)\b", _token("only"), False),
    (r"[,;\n/+·]|\.(?!\d)", _token("break"), False),
)  # fmt: skip


@dataclass(frozen=True)
class _Row:
    whole: re.Pattern[str]
    loose: re.Pattern[str]
    build: Build
    is_condition: bool


def _row(pattern: str, build: Build, is_condition: bool) -> _Row:
    full = f"(?:{pattern})" + (_TAIL if is_condition else "")
    return _Row(re.compile(full + _WORD_END, re.IGNORECASE), re.compile(full, re.IGNORECASE), build, is_condition)


_COMPILED = tuple(_row(*row) for row in _ROWS)

# Words that carry no rule. A word that could change a rule must not be in this list.
_FILLER = frozenset(
    ["전략", "자동매매", "조건", "규칙", "만들어줘", "만들어", "만들어주세요", "만들고", "짜줘", "짜", "해줘", "하는", "하면", "하고", "하는데", "이고", "이면", "때", "때는", "경우", "다시", "바로", "즉시", "항상", "종목", "주식", "이", "그", "내", "나는", "새", "새로운", "좀", "싶어", "싶다", "주세요", "줘", "거", "것", "초안", "시점", "신호", "시", "하나", "무조건", "아예", "그때", "부탁해", "부탁해요", "부탁드려요", "아", "음", "근데", "그럼", "그러면", "이제", "그냥", "걍", "일단", "우선", "걸로", "거로", "것으로", "가자", "하자", "해", "해줄래", "줄래", "해주라", "해주세요", "해줘요", "좋겠어", "좋겠어요", "싶은데", "싶어요", "정도", "정도로", "하나", "etf", "a", "an", "the", "when", "if", "it", "its", "is", "of", "in", "on", "at", "to", "for", "with", "my", "strategy", "strategies", "condition", "rule", "please", "stock", "build", "create", "make", "new", "draft", "i", "want"]
)
_PARTICLE = re.compile(r"(?:에서는|에서|으로는|으로|까지|부터|이랑|에는|은|는|이|가|을|를|의|에|로|도|랑|와|과|주는|주를|주가|주)$")
_DELIMITER = re.compile(r"[\s,./()\[\]!?·:;\"'~]")
_WORD_CHAR = re.compile(r"[가-힣A-Za-z0-9_]")


def _is_filler(word: str) -> bool:
    lowered = word.lower()
    return lowered in _FILLER or _PARTICLE.sub("", lowered) in {*_FILLER, ""}


_AFTER_OWN_WORDS = re.compile(rf"(?:에서|에|에는|에만|에도|만|도|는|(?:으로|로)|까지)?{_WORD_END}")


def _own_words(text: str, at: int) -> Token | None:
    """A condition in exactly the words that the app uses for it."""
    found = read_condition(text, at)
    if found is None:
        return None
    condition, end = found
    after = _AFTER_OWN_WORDS.match(text, end)
    if after is None:
        return None
    return Token(
        "condition", at, after.end(), condition,
        only=after.group().endswith("만"), also=after.group().endswith("도"), until=after.group() == "까지",
    )  # fmt: skip


def _match(text: str, at: int) -> Token | None:
    if (own := _own_words(text, at)) is not None:
        return own
    for row in _COMPILED:
        # A match that ends with its word is better than a longer one that stops inside it.
        match = row.whole.match(text, at) or row.loose.match(text, at)
        if match is None or match.end() == at:
            continue
        token = row.build(match)
        if token is None:
            return Token("unknown", match.start(), match.end())
        if not row.is_condition:
            return replace(token, leads=token.leads or bool(match.groupdict().get("lead")))
        words = re.sub(r"\s", "", match.group())
        return replace(
            token,
            only=re.search(r"만$|동안[가-힣]*$|(?:는|은|인)한$", words) is not None,
            also=re.search(r"도$", words) is not None,
            joins_or=re.search(r"거나$|이나$|(?<=[스위하상래])나$", words) is not None,
            joins_and=re.search(r"고$|며$|면서$|[와과랑]$", words) is not None,
            until="까지" in words[-6:],
        )
    return None


def _word_end(text: str, at: int) -> int:
    found = _DELIMITER.search(text, at)
    return found.start() if found is not None else len(text)


_PLAIN = str.maketrans({"\u2018": "'", "\u2019": "'", "\u201c": '"', "\u201d": '"', "\u223c": "~"})


def plain_characters(text: str) -> str:
    """Replace full-width and typographic characters one by one, so that offsets stay the same."""
    single = (n if len(n := unicodedata.normalize("NFKC", ch)) == 1 else ch for ch in _CHATTER.sub(_blank, text))
    return "".join(single).translate(_PLAIN)


# "ㅋㅋ", "ㅠㅠ" and "ㄱㄱ" say nothing. "ㄴㄴ" says no.
_CHATTER = re.compile(r"[ㄱㄷㅂㅅㅇㅈㅊㅋㅎㅜㅠㅡ]+(?![가-힣])")


def _blank(match: re.Match[str]) -> str:
    return " " * len(match.group())


_IF_ENDING = re.compile(r"(?:면|때|시)\s*$")


def _bare_label(text: str, at: int) -> Token | None:
    """In "10% 오르면 익절 5% 손절" the first label belongs to the condition before it."""
    for field, label in _LABELS:
        match = re.compile(rf"{label}{_VERB_TAIL}{_WORD_END}", re.IGNORECASE).match(text, at)
        if match is not None:
            return Token("guard_label", at, match.end(), field)
    return None


def split_words(text: str, named: list[Token]) -> list[Token]:
    """Return the tokens of `text` in order. `named` are the places that name the stock."""
    names = {token.start: token for token in named}
    tokens: list[Token] = []
    at = 0
    while at < len(text):
        if not _WORD_CHAR.match(text[at]) and text[at] not in "+-$,;\n/·.&":
            at += 1
            continue
        found = _read_at(text, at, names)
        if tokens and found.kind in {"guard", "unknown"} and tokens[-1].kind == "move" and _IF_ENDING.search(text[: tokens[-1].end]):
            found = _bare_label(text, at) or found
        tokens.append(found)
        at = max(found.end, at + 1)
    return tokens


def _read_at(text: str, at: int, names: dict[int, Token]) -> Token:
    token = names.get(at) or _match(text, at)
    end = _word_end(text, at + 1)
    if token is None:
        # "주식매수": a filler glued to a word that has a meaning.
        for cut in range(end - 1, at + 1, -1):
            if _is_filler(text[at:cut]) and _match(text, cut) is not None:
                return Token("filler", at, cut)
        return Token("filler" if _is_filler(text[at:end]) else "unknown", at, end)
    if token.end >= len(text) or not _WORD_CHAR.match(text[token.end]) or not _WORD_CHAR.match(text[token.end - 1]):
        return token
    # Letters are left behind the match. They must be a particle or the next word.
    end = _word_end(text, token.end)
    rest = text[token.end : end]
    if _PARTICLE.fullmatch(rest) or _is_filler(rest):
        return replace(token, end=end) if token.kind != "symbol" else token
    following = _match(text, token.end)
    if following is not None and following.kind != "unknown":
        return token
    return Token("unknown", at, end)
