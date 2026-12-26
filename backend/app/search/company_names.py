"""Every way to write the name of a stock, so that a holding cannot leave in another spelling.

The catalog gives names, tickers, and aliases. From them come the words that point to one company
("hynix" in "SK Hynix"), Latin letters spelled in Korean ("에스케이"), and joined or split forms.
A word is taken as telling unless a table here says that it is a topic or a common word, so a new
catalog entry is protected before anybody looks at it.
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from functools import lru_cache

from app.domain.models import Symbol
from app.market.symbols import SYMBOL_CATALOG

# Blank letters and marks that Unicode does not count as format characters.
_BLANKS = frozenset("\u115f\u1160\u3164\uffa0")
_HIDDEN_CATEGORIES = frozenset({"Cf", "Cc", "Co", "Cs", "Cn", "Mn", "Me"})

# Aliases that name a subject, a product group, or a market. An alias of two stocks is one too.
_TOPICS = frozenset(
    """반도체|반도체대장주|위탁생산|cdmo|로보틱스|바이오시밀러|주주환원|검색|웹툰|it|은행|간편결제|리튬|철강|배터리소재
    |음극재|전고체|화학|전장|가전|냉난방공조|hvac|생명보험|화재보험|방산|방산대장주|자주포|항공엔진|전차|탱크|미사일
    |잠수함|조선대장주|ai데이터센터전력|전력인프라|전력기기|수소|배전반|smr|소형모듈원전|가스터빈|전기|k팝|코스닥대장주
    |피하주사|sc제형|2차전지|간암|테스트소켓|tc본더|hbm장비|mlb|인쇄회로기판|ai기판|k푸드|식품|만두|폐암|ai데이터센터
    |항공주|여행|해운주|컨테이너|아연|제련|담배|도로|인프라|로봇|협동로봇|인공지능대장주|로보택시|이커머스|커스텀칩|asic
    |온디바이스ai|dram|노광장비|euv|암|반도체설계|ai소프트웨어|국방ai|빅데이터|ott|ai인프라|ai에이전트|클라우드보안
    |방화벽|암호화폐|퀀텀|ai서버|가치주|미국은행|건강보험|창고형마트|소비재|마트|유통|햄버거|프랜차이즈|커피|비행기|항공|석유
    |에너지|원유|월배당대장주|리츠|데이터센터전력|전력|위성|flng|코스피200|코스피|국내대표etf|코스피2배|인버스|하락베팅
    |에스앤피|에스앤피500|연금저축|미국빅테크|테크탑10|필라델피아반도체|미국반도체etf|sox|배터리etf|2차전지etf|금투자
    |금현물|미국지수|부|저보수|기술주etf|장기투자|미국배당주|커버드콜|나스닥커버드콜|나스닥3배|반도체3배|미국반도체|미국국채
    |장기채|채권|금리인하|금|비트코인etf""".replace("\n", "").replace(" ", "").split("|")
)
# Parts of a company name that many companies share.
_COMMON_LATIN = frozenset(
    ["electronics", "motor", "motors", "energy", "solution", "solutions", "biologics", "bank", "financial", "group", "holdings", "holding", "chem", "chemical", "life", "insurance", "fire", "marine", "heavy", "industries", "aerospace", "ocean", "electric", "innovation", "telecom", "air", "zinc", "infra", "robotics", "pref", "preferred", "future", "foods", "food", "semiconductor", "entertainment", "inc", "corp", "corporation", "company", "class", "platforms", "platform", "advanced", "micro", "devices", "technology", "technologies", "tech", "networks", "network", "global", "computing", "computer", "super", "health", "wholesale", "income", "trust", "etf", "etn", "fund", "us", "usa", "sp", "dow", "nasdaq", "kospi", "kosdaq", "dividend", "equity", "premium", "gold", "shares", "share", "treasury", "bond", "year", "bitcoin", "secondary", "battery", "top", "spot", "krx", "daily", "bull", "futures", "inverse", "leverage", "index", "korea", "korean", "american", "america", "united", "general", "national", "international", "first", "digital", "mobile", "auto", "car", "cars", "the", "and", "of", "ent", "co", "ltd", "plc", "nyse", "adr", "stock", "stocks", "news", "earnings", "report", "price", "outlook", "forecast", "results", "guidance", "market", "markets", "rally", "supply", "demand", "chip", "chips", "industrial", "shipbuilding", "taiwan", "lab", "oil", "crowd", "strike", "donald"]
)
_COMMON_HANGUL = (
    "바이오로직스", "에너지솔루션", "에어로스페이스", "엔터테인먼트", "조선해양", "이노베이션", "테크놀로지", "에너빌리티",
    "네트웍스", "로보틱스", "플랫폼스", "일렉트릭", "금융지주", "제일제당", "항공우주", "중공업", "텔레콤", "모터스",
    "컴퓨팅", "컴퓨터", "소프트", "에너지", "홀딩스", "반도체", "자동차", "인프라", "플랫폼", "퓨처엠", "식품", "전자", "화학",
    "금융", "지주", "홀딩", "그룹", "생명", "화재", "물산", "은행", "뱅크", "페이", "공업", "양행", "항공", "전력", "아연",
    "오션", "우선주", "우", "차",
)  # fmt: skip
_COMMON_HANGUL_STEMS = frozenset(
    ["한국", "대한", "미국", "대만", "국민", "우리", "하나", "나스닥", "반도체", "비트코인", "골드", "현물", "장기국채", "레버리지", "선물인버스", "금현물", "차전지산업", "배당다우존스", "테크", "필라델피아반도체나스닥", "인베스코", "커버드콜", "월배당", "배당주", "트러스트", "아이셰어즈", "미니", "클래스", "구글", "슈퍼", "인컴"]
)
# Ordinary words that contain a company name.
_HARMLESS = re.compile(r"intelligen\w*|pineapple\w*|alphabetical\w*|소비자|파인애플", re.IGNORECASE)
_LETTERS = dict(
    zip(
        "abcdefghijklmnopqrstuvwxyz",
        ["에이", "비", "씨", "디", "이", "에프", "지", "에이치", "아이", "제이", "케이", "엘", "엠", "엔", "오", "피", "큐", "알", "에스", "티", "유", "브이", "더블유", "엑스", "와이", "제트"],
        strict=True,
    )
)
_COMMON_ONLY = re.compile(rf"(?:{'|'.join(sorted(_COMMON_LATIN))})+")
_SPACED_LETTERS = re.compile(r"(?<![^\W_])[^\W\d_](?:[\W_]+[^\W\d_](?![^\W_])){2,}")
_LATIN_PIECE = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+")


def plain(text: str) -> str:
    """The text as a reader sees it: one form per letter, nothing invisible, single spaces."""
    folded = unicodedata.normalize("NFKC", text)
    seen = "".join(
        " " if ch.isspace() else ch
        for ch in folded
        if ch not in _BLANKS and (ch.isspace() or unicodedata.category(ch) not in _HIDDEN_CATEGORIES)
    )
    return " ".join(unicodedata.normalize("NFKC", seen).split())


def compact(text: str) -> str:
    """Letters and digits only, so that "삼.성 전자" is still 삼성전자."""
    return "".join(ch for ch in text.lower() if ch.isalnum())


@dataclass(frozen=True)
class HeldStock:
    """A stock in the account. `name` is the broker's name for it, empty when it gave none."""

    symbol: Symbol
    name: str = ""


@dataclass(frozen=True)
class NameForms:
    """`names` identify the stock. `words` are parts that point to it, or to its group."""

    names: frozenset[str]
    words: frozenset[str]


def _is_hangul(text: str) -> bool:
    return any("가" <= ch <= "힣" for ch in text)


def _telling_words(name: str) -> set[str]:
    """The words of a name that are not shared by many companies."""
    found: set[str] = set()
    for run in re.findall(r"[가-힣]+", name):
        stem = run
        for part in _COMMON_HANGUL:
            if stem.endswith(part) and stem != part:
                stem = stem.removesuffix(part)
                break
        if len(stem) > 1 and stem not in _COMMON_HANGUL_STEMS and stem not in _COMMON_HANGUL:
            found.add(stem)
    for run in re.findall(r"[A-Za-z]+", name):
        pieces = [p for p in _LATIN_PIECE.findall(run) if len(p) > 4 or p == run or p.isupper()]
        for word in {run, *pieces}:
            if len(word) > 1 and word.lower() not in _COMMON_LATIN:
                found.add(word.lower())
    return found


_INITIALS = re.compile(r"(?<![A-Za-z])[A-Z]{2,4}(?![A-Za-z])")


def _spelled(match: re.Match[str]) -> str:
    """"SK" as "에스케이"."""
    return "".join(_LETTERS[ch] for ch in match.group().lower())


_FUND_TAIL = re.compile(r"(?:\s+(?:ETF|Trust))+$")
_SHARED = frozenset(
    alias for alias, n in Counter(compact(a) for e in SYMBOL_CATALOG for a in {*e.aliases}).items() if n > 1
)


@lru_cache(maxsize=2048)
def forms_of(held: HeldStock) -> NameForms:
    symbol, account_name = held.symbol, plain(held.name)
    entry = next(
        (e for e in SYMBOL_CATALOG if e.ticker == symbol.ticker and e.exchange == symbol.exchange), None
    )
    written = {account_name} if account_name else set()
    aliases: set[str] = set()
    if entry is not None:
        written |= {entry.name_ko, entry.name_en}
        aliases = {a for a in entry.aliases if compact(a) not in _TOPICS | _SHARED}
    written |= {_INITIALS.sub(_spelled, name) for name in written}
    names = written | aliases
    for name in written:
        parts = name.split()
        if len(parts) > 1 and name.isascii() and (entry is None or entry.asset_type == "stock"):
            # "Super Micro" and "Taiwan Semi" name their company although each word is common.
            names.add(parts[0] + parts[1][:4])
    words: set[str] = set()
    if entry is not None and entry.asset_type != "stock":
        # The words of a fund name are its subject. Only the whole name is private.
        names |= {_FUND_TAIL.sub("", name) for name in written}
    else:
        for name in written:
            words |= _telling_words(name)
    return NameForms(
        frozenset(c for n in names if len(c := compact(n)) > 1),
        frozenset(c for w in words if len(c := compact(w)) > 1),
    )


@lru_cache(maxsize=512)
def _shape_of(text: str) -> tuple[str, frozenset[str], frozenset[str]]:
    """The packed text, its words, and what neighbouring pieces give when they are joined."""
    text = _SPACED_LETTERS.sub(lambda m: compact(m.group()), _HARMLESS.sub(" ", text))
    runs = re.findall(r"[가-힣]+|[A-Za-z]+|\d+", text)
    words = {r.lower() for r in runs}
    for run in runs:
        words |= {p.lower() for p in _LATIN_PIECE.findall(run)}
    joined: set[str] = set()
    for start in range(len(runs)):
        packed = runs[start].lower()
        for piece in runs[start + 1 : start + 8]:
            packed += piece.lower()
            if len(packed) > 12:
                break
            joined.add(packed)
    return compact(text), frozenset(words), frozenset(joined)


def _is_glued(word: str, form: str) -> bool:
    """True for a name with a common word attached, such as "kiamotors" or "nvdaearnings"."""
    rest = word.removeprefix(form) if word.startswith(form) else word.removesuffix(form)
    return rest != word and _COMMON_ONLY.fullmatch(rest) is not None


def says(text: str, form: str) -> bool:
    """True when the text contains the form as a word, joined to another word, or split."""
    packed, words, joined = _shape_of(text)
    if form in words or (len(form) > 2 and form in joined):
        return True
    if _is_hangul(form):
        if len(form) > 2:
            return form in packed
        return any(w.startswith(form) or w.endswith(form) for w in words) or form in joined
    if len(form) > 4:
        return form in packed
    return form.isalpha() and any(_is_glued(word, form) for word in words | joined)


def says_ticker(text: str, ticker: str) -> bool:
    """A ticker of three letters or fewer is often a word, so only its capitals count."""
    flags = re.IGNORECASE if len(ticker) > 3 else 0
    if re.search(rf"(?<![A-Za-z0-9]){re.escape(ticker)}(?![A-Za-z0-9])", text, flags):
        return True
    code = compact(ticker)
    if len(code) < 3 or not (code.isalpha() or code.isdigit()):
        return False
    if len(code) == 3:
        spaced = r"[\W_]+".join(ticker)
        return re.search(rf"(?<![A-Za-z0-9]){spaced}(?![A-Za-z0-9])", text) is not None or any(
            _is_glued(w.lower(), code) for w in re.findall(r"[A-Za-z]+", text) if ticker in w
        )
    return says(text, code)


def names_stock(text: str, held: HeldStock) -> bool:
    """True when the text names this stock, by its ticker or by any of its names."""
    return says_ticker(text, held.symbol.ticker) or any(says(text, n) for n in forms_of(held).names)


_GROUP_SIZE = Counter(
    word
    for e in SYMBOL_CATALOG
    for word in forms_of(HeldStock(Symbol(exchange=e.exchange, ticker=e.ticker))).words
)


def hints_at(text: str, asked: str, held: HeldStock) -> bool:
    """True when the text points to this stock and the user's own words did not."""
    if names_stock(asked, held):
        return False
    words = forms_of(held).words
    # "하이닉스" names one stock. "삼성" or "SK" names a group, which excuses only itself.
    if any(_GROUP_SIZE[w] < 2 and says(asked, w) for w in words):
        return False
    return names_stock(text, held) or any(says(text, w) and not says(asked, w) for w in words)


def has_name(held: HeldStock) -> bool:
    return bool(forms_of(held).names)


def all_listed() -> Iterable[HeldStock]:
    return (HeldStock(Symbol(exchange=e.exchange, ticker=e.ticker)) for e in SYMBOL_CATALOG)
