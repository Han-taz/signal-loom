"""What a clause is about, and which changes take a protection away (P.1)."""

from __future__ import annotations

import re
from collections.abc import Iterable

from app.copilot.change_set import keywords
from app.copilot.changes import GUARD_SLOTS, LIST_SLOTS, SIZE_SLOTS, Change

_SELLS = LIST_SLOTS - {"entry"} | GUARD_SLOTS | {"exit_on_entry_false"}
_BUYS = frozenset(["entry", "entry_logic", "regime"])
_ALL_RULES = _BUYS | _SELLS

# (words, the slots they are about)
_TOPICS: tuple[tuple[re.Pattern[str], frozenset[str]], ...] = tuple(
    (re.compile(words, re.IGNORECASE), frozenset(slots))
    for words, slots in (
        (r"손절|로스\s*컷|물리|물렸|자르|잘라|stop[\s_-]*loss|\bstop\b", ["stop_loss_pct"]),
        (r"추적|트레일링|trailing", ["trailing_stop_pct"]),
        (r"익절|이익\s*실현|먹|벌면|목표\s*(?:가|수익)|take[\s_-]*profit", ["take_profit_pct"]),
        (r"팔|파는|파세|매도|청산|정리|\bsell\b|\bexit\b", _SELLS),
        (r"(?<!모)사(?:게|고|는|지|면|줘|자|요|도록|기)|매수|진입|\bbuy|\bentry\b", _BUYS),
        (r"비중|크기|금액|규모|몰빵|투자금|자산의|allocation|\bsize\b|position", [*SIZE_SLOTS, "cash_buffer"]),
        (r"(?:많이|적게|조금만?|나눠|분할)\s*(?:씩\s*)?(?:사|매수|담)", SIZE_SLOTS),
        (r"안전|위험|리스크|보수적|공격적|\brisk|\bsafe", [*SIZE_SLOTS, "stop_loss_pct", "trailing_stop_pct", "regime"]),
        (r"하락장|상승장|시장|코스피|나스닥|S&P|\bmarket\b", ["regime"]),
        (r"시장가|지정가|주문\s*(?:종류|방식)|\blimit\b|\bmarket\s*order", ["order_kind", "limit_offset_bps"]),
        (r"\bai\b|인공지능", ["ai_guard", "ai_prompt", "ai_model", "ai_min_confidence"]),
        (r"이름|제목|\bname\b|rename", ["name"]),
        (r"설명(?:을|도|란)|description", ["description"]),
        (r"신호만|알림만|승인|주문\s*방식|dry|approval", ["policy"]),
        (r"쿨다운|다시\s*(?:사|매수)|재매수|재진입|cooldown", ["reentry_cooldown_bars"]),
        (r"리밸런|차이|벗어나|rebalanc|drift", ["drift_threshold"]),
        (r"주기|매달|매주|분기|cadence|monthly|weekly", ["cadence"]),
        (r"상위|몇\s*(?:개|종목)|\btop\b", ["top_n", "keep_rank"]),
        (r"조건|신호|필터|지표|선(?:을|이|은|으로|위|아래|\s)|평균|기간|거래량|거래\s*대금|신고가|최고가|최저가|변동|수익률|condition|filter|indicator|average|volume", _ALL_RULES),
    )
)  # fmt: skip
_INDICATORS: tuple[tuple[re.Pattern[str], frozenset[str]], ...] = tuple(
    (re.compile(words, re.IGNORECASE), frozenset(kinds))
    for words, kinds in (
        (r"\brsi|과매도|과매수", ["rsi"]),
        (r"볼린저|bollinger|밴드", ["bollinger_upper", "bollinger_lower", "bollinger_pct_b"]),
        (r"\bmacd", ["macd_hist"]),
        (r"이동\s*평균|이평|평균선|\d\s*일\s*선|골든|데드|\bsma\b|\bema\b|average", ["sma", "ema"]),
        (r"거래량|volume", ["volume_ratio"]),
        (r"거래\s*대금", ["traded_value", "traded_value_ratio"]),
        (r"모멘텀|수익률|momentum", ["momentum_pct"]),
        (r"고점\s*대비|눌림|낙폭|drawdown|\bdip\b", ["drawdown_pct"]),
        (r"신고가|최고가|돌파|breakout", ["donchian_high"]),
        (r"최저가|신저가|저점", ["donchian_low"]),
        (r"이격", ["disparity_pct"]),
        (r"변동(?:성|폭)|\batr\b", ["atr_pct"]),
        (r"연속", ["down_days", "up_days"]),
        (r"갭|\bgap\b", ["gap_pct"]),
        (r"전일|전날|어제|하루", ["day_change_pct"]),
    )
)
_REMOVES = re.compile(r"빼|삭제|없애|없이|지워|지우|제거|끄|그만|\b(?:remove|delete|drop|without)\b", re.IGNORECASE)
_REPLACES = re.compile(r"말고|대신|바꿔|바꾸|변경|교체|\b(?:replace|instead|change)\b", re.IGNORECASE)
_LOOSENS = re.compile(r"덜|늦게|완화|느슨|여유|넉넉|널널|헐렁|빡빡|타이트|버티|버텨|넓|크게|올려|높여|늘려|바꿔|바꾸|변경|\b(?:loosen|wider|less|later|raise|increase|change)\b", re.IGNORECASE)
_LESS = re.compile(r"줄여|줄이|낮춰|낮추|내려|덜|적게|작게|조금만|안전|보수적|\b(?:less|lower|reduce|decrease|smaller|safer)\b", re.IGNORECASE)
_STRICT_POLICY = {"DRY_RUN": 0, "APPROVAL_REQUIRED": 1, "AUTO": 2}


def topics_of(text: str) -> frozenset[str]:
    """The parts of a strategy that a clause is about."""
    found: set[str] = set()
    for words, slots in _TOPICS:
        if words.search(text):
            found |= slots
    if indicators_of(text) and not found & _ALL_RULES:
        found |= _ALL_RULES - GUARD_SLOTS
    return frozenset(found)


def indicators_of(text: str) -> frozenset[str]:
    return frozenset(kind for words, kinds in _INDICATORS if words.search(text) for kind in kinds)


def weakens_protection(change: Change) -> bool:
    """True when the strategy would sell later, less often or not at all, or ask less often."""
    slot, before, after = change.slot, change.before, change.after
    if slot in GUARD_SLOTS:
        return before is not None and (after is None or after > before)
    if slot == "signal_exit":
        return before is not None
    if slot == "exit_on_entry_false":
        return before is True
    if slot == "regime":
        return before is not None and before.on_fail == "exit_all" and (after is None or after != before)
    if slot == "policy":
        return _STRICT_POLICY[after] > _STRICT_POLICY[before]
    return slot == "own_shares_only" or slot.endswith(".own_shares_only")


_NAMES_A_SALE = re.compile(r"팔|파는|파세|매도|청산|정리|손절|익절|물리|자르|잘라|먹|추적|트레일링|\b(?:sell|exit|stop|profit|trailing)", re.IGNORECASE)


def names_a_sale(text: str) -> bool:
    """A wish that is only "safer" does not say that a sale or a stop may go or move away."""
    return _NAMES_A_SALE.search(text) is not None


def asks_for_something(clause: str) -> bool:
    """False for a greeting or a bare "해줘"."""
    return bool(keywords(clause)) or _REMOVES.search(clause) is not None


_GUARD_NAMES = re.compile(r"(?P<trailing_stop_pct>추적\s*손절|트레일링(?:\s*스탑)?)|(?P<stop_loss_pct>손절)|(?P<take_profit_pct>익절)", re.IGNORECASE)
_STAYS = re.compile(
    r"그대로|냅|놔|놓|두고|둬|두되|유지|남기|남겨|건드리지|살려"
    r"|(?:없애|없어지|빼|지우|지워|삭제|제거)\S*\s*(?:안\s*(?:돼|되|됨)|(?:말|마)(?![가-힣]*\s*고\s*(?:없애|빼))|마라|말아|싫)"
)


_EVERY_SALE = re.compile(r"다\s*(?:빼|없애|지워|지우|삭제|제거)|모두|전부|나머지|나머진|딴\s*거|다른\s*(?:거|건|것)|싹|만\s*(?:남|두고|놔|팔|파는|매도)|팔지\s*(?:마|말)|\ball\b|\bonly\b|\bnever\b", re.IGNORECASE)


def may_lose_the_stop(text: str, slot: str) -> bool:
    """A stop goes only when the message names it or speaks of every sale. "신호 매도만 빼" does neither."""
    return slot in {s for words, slots in _TOPICS[:3] if words.search(text) for s in slots} or _EVERY_SALE.search(text) is not None


def rules_that_stay(text: str) -> frozenset[str]:
    """The stops that a message wants to keep: "익절 그대로 두고 손절 빼", "손절 없애면 안 돼"."""
    names = list(_GUARD_NAMES.finditer(text))
    kept: set[str] = set()
    group: list[str] = []
    for index, name in enumerate(names):
        end = names[index + 1].start() if index + 1 < len(names) else len(text)
        said = re.split(r"[,.!?\n]", text[name.end() : end], maxsplit=1)[0]
        group.append(name.lastgroup or "")
        if re.fullmatch(r"\s*(?:이랑|랑|하고|과|와|이나|나|및|·|/)?\s*", said) and index + 1 < len(names):
            continue  # "손절이랑 익절은 그대로": the words behind the last one are about all of them.
        if _STAYS.search(said):
            kept |= set(group)
        group = []
    return frozenset(kept)


def asks_to_remove(clause: str) -> bool:
    return _REMOVES.search(clause) is not None


def asks_for_more_room(clause: str) -> bool:
    """"손절이 너무 빡빡해": the stop should be further away."""
    return _LOOSENS.search(clause) is not None and _LESS.search(clause) is None


_ASKS_TO_CHANGE = re.compile(r"(?:줘요?|주세요|줄래|주라|싶어요?|하자|가자|바꿔|말아|버텨)\s*[.!~ㅎㅋ]*$")
_ASKS_TO_BE_TOLD = re.compile(r"설명|알려|보여|분석|왜|확인|요약|비교|찾아|뭐|무엇|얼마|어떻|조회|검증|\?\s*$")


def is_a_wish_about_the_rule(message: str, parts: Iterable[str]) -> bool:
    """"코스피 안 좋을 땐 사지 말아줘" about an open strategy changes it. "손절 규칙 설명해줘" does not."""
    return _ASKS_TO_BE_TOLD.search(message) is None and any(
        _ASKS_TO_CHANGE.search(part.strip()) is not None and topics_of(part) for part in parts
    )
