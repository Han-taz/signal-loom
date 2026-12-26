"""The last step before a reply is shown and stored: internal names become the words of the screens.

Models repeat what tools return, such as `KRX:005930`, `needs_user_approval` or `11:10 UTC`, and a
prompt does not stop that reliably. A formula is left as it is, because the user can type it.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from functools import partial
from zoneinfo import ZoneInfo

from app.domain.models import Symbol
from app.market.symbols import catalog_names
from app.workflow.formula import FormulaError, parse_formula
from app.workflow.registry import describe_registered_nodes

_SEOUL = ZoneInfo("Asia/Seoul")

# (Korean, English). The words are those of the strategy and settings screens.
_WORDS: dict[str, tuple[str, str]] = {
    **{node.type: (node.label_ko, node.label_en) for node in describe_registered_nodes()},
    "needs_user_approval": ("승인해야 시작해요", "needs your approval"),
    "runs_after_your_reply": ("답변이 끝나면 시작해요", "starts after this reply"),
    "operator-halt": ("전체 정지 버튼", "the stop button"),
    "operator-resume": ("다시 시작 버튼", "the resume button"),
    "APPROVAL_REQUIRED": ("승인 후 주문", "ask first"),
    "DRY_RUN": ("알림만", "alerts only"),
    "stop_loss_pct": ("손절", "stop loss"),
    "take_profit_pct": ("익절", "take profit"),
    "trailing_stop_pct": ("추적 손절", "trailing stop"),
    "reentry_cooldown_bars": ("다시 사기까지 봉 수", "bars before buying again"),
    "equity_fraction": ("자산 비중", "share of account"),
    "tranche_fraction": ("1회 매수 비중", "share per step"),
    "max_equity_fraction": ("최대 비중", "maximum share"),
    "min_drop_from_avg_cost_pct": ("추가 매수 하락폭", "drop before adding"),
    "order_kind": ("주문 종류", "order type"),
    "latest_close": ("현재가", "price"),
    "gte": ("이상", "at or above"),
    "lte": ("이하", "at or below"),
    "gt": ("초과", "above"),
    "lt": ("미만", "below"),
    "crosses_above": ("위로 올라서면", "crosses above"),
    "crosses_below": ("아래로 내려가면", "crosses below"),
    "execution_policy": ("주문 방식", "permission"),
    "workflow": ("전략", "strategy"),
}
# Words of the app that a reply must not rename, with the names a model gives them.
_SCREEN_WORDS_KO = (
    (re.compile(r"워크플로우|워크플로"), "전략"),
    (re.compile(r"실행\s*취소"), "되돌리기"),
    (re.compile(r"실행\s*정책"), "주문 방식"),
    (re.compile(r"노드"), "블록"),
    (re.compile(r"(?:가격\s*)?알림(?=(?:을|를)?\s*(?:설정|추가|등록|목록|삭제|수정|조건|만들))"), "감시"),
    (re.compile(r"US Non-?Farm Payrolls?|Non-?Farm Payrolls?", re.IGNORECASE), "미국 고용 발표"),
    (re.compile(r"FOMC Rate Decision", re.IGNORECASE), "FOMC 금리 결정"),
    (re.compile(r"US CPI(?: Release)?\b", re.IGNORECASE), "미국 물가(CPI) 발표"),
)  # fmt: skip

_KEPT = re.compile(r"\]\([^)\s]*\)|https?://[^\s)>\]]+|`[^`\n]+`")
_SYMBOL = re.compile(r"\b(?:KRX|NXT|NASDAQ|NYSE|AMEX):[A-Z0-9][A-Z0-9.\-]*\b")
_ID = r"(?:watch|act|prop|chg|wf|thr|turn|rcpt|sch|sched|rx)-[0-9a-f]{8,}"
_LABELLED_ID = re.compile(rf"\s*[(\[]\s*(?:[\w가-힣 ]{{0,12}}[:=]?\s*)?`?{_ID}`?\s*[)\]]|\s*(?:\bID\s*)?`?\b{_ID}\b`?")
_STAMP = re.compile(
    r"(?P<day>\d{4}-\d{2}-\d{2})[T ](?P<time>\d{2}:\d{2})(?::\d{2}(?:\.\d+)?)?\s*(?:Z\b|\+00:?00|\(?UTC\)?)"
)
_CLOCK = re.compile(r"(?<![\d:])(?P<time>[0-2]?\d:[0-5]\d)(?::\d{2})?\s*(?:Z\b|\(?UTC\)?)")
_JOSA_AFTER = r"(?P<mark>`?)(?P<josa>(?:을|를|이|가|은|는|과|와|으로|로)(?![가-힣]))?"
_CODE_WORD = re.compile(
    r"(?<![\w:./-])(?P<code>[A-Za-z][A-Za-z0-9]*(?:_[A-Za-z0-9]+)+|operator-(?:halt|resume)|workflow)"
    rf"(?![A-Za-z0-9_(]|\[){_JOSA_AFTER}"
)
_OPERATORS = re.compile(rf"`(?P<code>gte|lte|gt|lt)(?=`){_JOSA_AFTER}")
# Names of tools that a model repeats, such as "(command:create_watch)" and "(#)" for a missing link.
_COMMAND = re.compile(r"\s*[(\[]?\s*\b(?:command|tool|function)\s*:\s*[A-Za-z_][\w+,. ]*[)\]]?|\s*\(#[^)]*\)", re.IGNORECASE)
_EMPTY = re.compile(r"``|\(\s*\)|\[\s*\](?!\()")
_OFFER = re.compile(
    r"[^.!?\n]*(?:할까요|드릴까요|볼까요|둘까요|하시겠어요|하시겠습니까|드릴까|괜찮을까요|원하시나요|원하세요"
    r"|\b(?:shall|should|may|can)\s+I\b[^?\n]*|\bwould\s+you\s+like\b[^?\n]*|\bdo\s+you\s+want\b[^?\n]*)\s*\?",
    re.IGNORECASE,
)
# "The app cannot do that", said by a model.
_CANNOT = re.compile(
    r"[^.!?\n]*(?:(?:구현|지원|추가|표현|처리|설정|생성|사용|적용|반영)(?:이|을|할|하는\s*것이)?\s*(?:수\s*(?:는\s*)?없|불가|되지\s*않|하지\s*않|안\s*(?:되|돼|됩))"
    r"|(?:기능|노드|블록|조건|규칙|방법)[이가은는]?\s*(?:아직\s*)?(?:없(?!이)|지원되지)|불가능"
    r"|\b(?:not\s+(?:supported|possible|available)|cannot|can't|unsupported|impossible)\b)[^.!?\n]*[.!?]?",
    re.IGNORECASE,
)


def without_offers(text: str) -> str:
    """Drop questions such as "진행할까요?" from a reply that has buttons and expects no answer."""
    return _tidy(_OFFER.sub("", text))


def without_refusals(text: str) -> str:
    """Drop what a model says the app cannot do. The server says that itself where the code shows it."""
    return _tidy(_CANNOT.sub("", text))


def claims_impossible(text: str) -> bool:
    return _CANNOT.search(text) is not None


def plain_words(text: str, *, ko: bool, keep_ids: bool = False) -> str:
    """`keep_ids` is for a question about which of several strategies with one name is meant."""
    kept: list[str] = []

    def keep(match: re.Match[str]) -> str:
        found = match.group()
        if found.startswith("`") and not _is_formula(found.strip("`")):
            return found
        kept.append(found)
        return f"\x00{len(kept) - 1}\x00"

    text = _COMMAND.sub("", text)

    def rewrite(part: str) -> str:
        part = _STAMP.sub(lambda m: _seoul(m, ko=ko), part)
        part = _CLOCK.sub(lambda m: _seoul(m, ko=ko), part)
        part = part if keep_ids else _LABELLED_ID.sub("", part)
        part = _SYMBOL.sub(lambda m: _name(m, m.string, ko=ko), part)
        part = _OPERATORS.sub(lambda m: "`" + _with_josa(word_for(m.group("code"), ko=ko), m), part)
        return _CODE_WORD.sub(lambda m: _with_josa(word_for(m.group("code"), ko=ko), m), part)

    out = rewrite(_KEPT.sub(keep, text))
    if ko:
        for pattern, word in _SCREEN_WORDS_KO:
            out = re.sub(rf"(?:{pattern.pattern}){_JOSA_AFTER}", partial(_with_josa, word), out, flags=pattern.flags)
    # "감시(알림)" is an explanation, and "전략(전략)" is what is left of one.
    out = re.sub(r"(`?)([가-힣]{2,})\1\s?\(\2\)", r"\1\2\1", out)
    out = _tidy(out)
    return re.sub("\x00(\\d+)\x00", lambda m: kept[int(m.group(1))], out)


def word_for(code: str, *, ko: bool) -> str:
    """The word of the screens for one block type, permission or setting."""
    # A block is called after its type, with a number when there are several.
    known = _WORDS.get(code) or _WORDS.get(re.sub(r"_\d+$", "", code))
    return known[0 if ko else 1] if known is not None else code.replace("_", " ")


def _is_formula(text: str) -> bool:
    try:
        parse_formula(text)
    except FormulaError:
        return False
    return True


def _name(match: re.Match[str], part: str, *, ko: bool) -> str:
    """The ticker where its name stands beside it, and otherwise the name with the ticker."""
    symbol = Symbol.parse(match.group())
    names = [name for name in catalog_names(symbol) if name != symbol.ticker]
    before, after = part[: match.start()].rstrip(" (`["), part[match.end() :].lstrip(" )`]|·")
    if not names or any(before.endswith(name) or after.startswith(name) for name in names):
        return symbol.ticker
    return f"{names[0 if ko or len(names) == 1 else 1]}({symbol.ticker})"


def _seoul(match: re.Match[str], *, ko: bool) -> str:
    zone = "(한국 시간)" if ko else "(Korean time)"
    found = match.groupdict()
    clock = datetime.strptime(found["time"], "%H:%M").replace(tzinfo=UTC)
    if found.get("day") is None:
        # Seoul has no summer time, so a clock without a date is always nine hours ahead.
        later = clock + timedelta(hours=9)
        next_day = ("다음 날 " if ko else "next day ") if later.date() > clock.date() else ""
        return f"{next_day}{later:%H:%M} {zone}"
    there = datetime.fromisoformat(f"{found['day']}T{found['time']}+00:00").astimezone(_SEOUL)
    return f"{there:%Y-%m-%d %H:%M} {zone}"


_JOSA = {"을": "을를", "를": "을를", "이": "이가", "가": "이가", "은": "은는", "는": "은는", "과": "과와", "와": "과와"}


def _with_josa(word: str, match: re.Match[str]) -> str:
    """The word with the Korean particle that fits its last letter: 손절을, 자산 비중을, 전략으로."""
    josa = match.group("josa") or ""
    last = ord(word[-1]) - ord("가")
    final = last % 28 if 0 <= last <= ord("힣") - ord("가") else None
    if final is not None and josa in _JOSA:
        josa = _JOSA[josa][0 if final else 1]
    elif final is not None and josa:
        josa = "로" if final in {0, 8} else "으로"
    return f"{word}{match.group('mark')}{josa}"


def _tidy(text: str) -> str:
    text = _EMPTY.sub("", text)
    text = re.sub(r"[ \t]+([.,)])", r"\1", text)
    text = re.sub(r"(?<=\S)[ \t]{2,}(?=\S)", " ", text)
    text = re.sub(r"^\s*(?:[-*>]|\d+\.)?\s*$\n?", "", text, flags=re.MULTILINE) if not text.strip() else text
    lines = [line.rstrip() for line in text.split("\n")]
    lines = [line for line in lines if not re.fullmatch(r"\s*(?:[-*>]|\d+\.)", line)]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
