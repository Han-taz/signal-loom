"""Keeps holdings, amounts, and personal details out of queries that leave the machine.

The query is written by a model that may have read the account in the same turn, so a prompt
cannot be the safeguard. The check fails closed: an unknown number or an unreadable account
makes the query stricter.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Sequence

from app.domain.models import Symbol
from app.search.company_names import HeldStock, all_listed, compact, has_name, hints_at, plain

__all__ = ["MAX_QUERY_LENGTH", "HeldStock", "UnsafeQueryError", "check_query"]

MAX_QUERY_LENGTH = 120


class UnsafeQueryError(ValueError):
    """The query may reveal something private. The message tells the model what to change."""


# Numbers that name an index, a date, or a filing instead of an amount.
_PUBLIC_NUMBERS = re.compile(
    r"S&P\s*500|2차\s*전지|에스앤피\s*500|(?:코스피|KOSPI|KODEX|코덱스)\s*200|(?:나스닥|Nasdaq)[\s-]*100|(?:닛케이|Nikkei)\s*225"
    r"|\b13[FDG]\b|\b(?:10|8|20|6)-[KQF]\b|\b(?:Q[1-4]|[1-4]Q|[12]H|H[12])\b|[1-4]\s*분기"
    r"|(?<!\d)(?:19[5-9]\d|20[0-3]\d)(?!\d)(?:\s*년)?(?:\s*\d{1,2}\s*월)?(?!\s*(?:주|원|달러|만|억|천|[$%]|shares?|won|usd|krw|dollars?))"
    r"|(?<!\d)(?:1[0-2]|[1-9])\s*월(?:\s*(?:3[01]|[12]\d|[1-9])\s*일)?",
    re.IGNORECASE,
)
_SPELLED_AMOUNT = re.compile(
    r"[일이삼사오육칠팔구십백천만억조]+\s*(?:원|달러)|[십백천만억]+\s*주(?![가-힣])"
    r"|\b(?:ten|dozen|hundred|thousand|million|billion)s?\s+(?:shares?|won|dollars?|usd|krw)\b",
    re.IGNORECASE,
)
_PERSONAL = re.compile(
    r"(?:^|\s)(?:내|나의|저의|제|제가|내가|우리)(?=\s|$)|계좌|잔고|예수금|평단|평균\s*단가|매입\s*(?:가|단가)|평가\s*(?:금액|손익)"
    r"|보유\s*(?:수량|종목|주식|비중|중)|주민\s*번호|비밀번호"
    r"|\b(?:my|mine|our|user'?s?|client'?s?|password)\b|\baccount\s*(?:number|balance|value|holder)"
    r"|\baverage\s+cost\b|\bshares\s+(?:held|owned)\b|\bi\s+(?:hold|own|bought|have)\b",
    re.IGNORECASE,
)
_ADDRESS = re.compile(r"@|https?:|www\.|\S{31,}")
# Words of a market question that name no company.
_COMMON_WORDS = frozenset(
    ["뉴스", "주가", "주식", "증시", "시장", "전망", "실적", "공시", "이슈", "소식", "최근", "오늘", "이번주", "환율", "금리", "물가", "경기", "업황", "수출", "반도체", "배당", "정책", "news", "stock", "stocks", "share", "price", "market", "markets", "outlook", "earnings", "report", "latest", "today", "week", "guidance", "results", "forecast", "korea", "korean", "us", "fed", "rate", "rates", "inflation", "economy", "sector", "the", "a", "an", "of", "on", "in", "for", "and", "to", "about"]
)


def _foreign_script(text: str) -> bool:
    """True for letters outside Hangul and Latin, such as a Cyrillic letter that looks Latin."""
    return any(ch.isalpha() and not unicodedata.name(ch, "").startswith(("HANGUL", "LATIN")) for ch in text)


def _only_known_words(text: str, asked: str) -> bool:
    """True when each word is common or was written by the user."""
    said = compact(asked)
    return all(
        word.lower() in _COMMON_WORDS or word.isdigit() or (len(word) > 1 and word.lower() in said)
        for word in re.findall(r"[^\W_]+", _PUBLIC_NUMBERS.sub(" ", text))
    )


def check_query(
    query: str,
    *,
    user_texts: Sequence[str],
    holdings: Iterable[Symbol | HeldStock] | None,
    private_terms: Iterable[str] = (),
) -> str:
    """Return the query with tidy spacing, or raise when it could reveal something private.

    `holdings` is None when the account could not be read; then every listed company counts as
    held. A held company may be named only if the user named it. If the name of a held stock is
    not known, the query may hold only common words and the user's own.
    """
    text = plain(query)
    asked = " \n ".join(plain(t) for t in user_texts)
    if len(text) < 2:
        raise UnsafeQueryError("The query is empty.")
    if len(text) > MAX_QUERY_LENGTH:
        raise UnsafeQueryError(f"Keep the query under {MAX_QUERY_LENGTH} characters.")
    if _ADDRESS.search(text):
        raise UnsafeQueryError("Remove addresses, links, and long codes from the query.")
    if any(_foreign_script(w) and w not in asked for w in text.split()):
        raise UnsafeQueryError("Write the query in Korean or English letters.")
    if _PERSONAL.search(text) or _SPELLED_AMOUNT.search(text):
        raise UnsafeQueryError("Do not mention the user, their account, or an amount.")
    rest = _PUBLIC_NUMBERS.sub(" ", text)
    for token in re.findall(r"\S*\d\S*", rest):
        # A product name such as HBM4 is fine when the user wrote it. A bare number never is.
        is_code = re.fullmatch(r"[A-Za-z]{1,6}-?\d{1,3}[A-Za-z]?[을를은는이가의]?", token)
        if not (is_code and token.lower() in asked.lower()):
            raise UnsafeQueryError(
                f"Remove {token!r}. Only years, dates, quarters, and index names may have numbers."
            )
    for candidate in holdings if holdings is not None else all_listed():
        held = candidate if isinstance(candidate, HeldStock) else HeldStock(candidate)
        if not has_name(held) and not _only_known_words(text, asked):
            raise UnsafeQueryError(
                "The name of a held stock is not known, so the query may contain only common "
                "words and words the user wrote."
            )
        if hints_at(text, asked, held):
            raise UnsafeQueryError(
                "The query names a stock the user did not name in this chat, which could reveal "
                "their holdings. Ask the user which stock to search for."
            )
    for term in private_terms:
        packed = compact(plain(term))
        if len(packed) >= 4 and packed in compact(text) and packed not in compact(asked):
            raise UnsafeQueryError("The query contains the name of a saved strategy or schedule.")
    return text
