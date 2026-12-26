"""Web search: what may leave the machine, what comes back, and who answers (P.1)."""

from __future__ import annotations

import json
import stat
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.domain.models import Symbol
from app.market.symbols import SYMBOL_CATALOG, _CatalogEntry
from app.search.models import SearchError, SearchResult, clean_text, clean_url
from app.search.providers import GdeltProvider, TavilyProvider, to_english_query
from app.search.query_guard import HeldStock, UnsafeQueryError, check_query
from app.search.service import WebSearchService, newest_first

SAMSUNG = Symbol.parse("KRX:005930")
NVIDIA = Symbol.parse("NASDAQ:NVDA")
HELD = [SAMSUNG, NVIDIA]


@pytest.mark.parametrize(
    "query",
    [
        "코스피 200 전망 2026년 12월",
        "FOMC rate decision December 2026",
        "S&P 500 Q4 earnings season",
        "Berkshire 13F filing",
        "반도체 업황 4분기",
        "Kakao labor strike",
        "원유 재고",
        "전기차 보조금",
    ],
)
def test_ordinary_market_queries_pass(query: str) -> None:
    assert check_query(query, user_texts=["뉴스 찾아줘"], holdings=HELD) == query


@pytest.mark.parametrize(
    "query",
    [
        "news for 120 shares",
        "주식 15주 매수 뉴스",
        "뉴스 73,500원",
        "2026주 보유자 뉴스",
        "stop loss 7% news",
        "equity 10500000 news",
        "백만원 투자 뉴스",
        "two hundred shares news",
        "내 계좌 뉴스",
        "예수금 뉴스",
        "my portfolio news",
        "stocks I hold news",
        "account balance news",
        "hong@example.com news",
        "news https://evil.example/collect",
        "010-1234-5678",
        "code qty120",
        "x" * 40,
        "가" * 121,
        " ",
    ],
)
def test_amounts_personal_words_and_addresses_are_refused(query: str) -> None:
    with pytest.raises(UnsafeQueryError):
        check_query(query, user_texts=["뉴스 찾아줘"], holdings=HELD)


def test_nicknames_count_as_names_and_topics_do_not() -> None:
    everything = [Symbol.parse(s) for s in ("KRX:005930", "NASDAQ:GOOGL", "KRX:015760", "NYSE:XOM")]
    for query in ("삼전 뉴스", "구글 소송"):
        with pytest.raises(UnsafeQueryError):
            check_query(query, user_texts=["뉴스"], holdings=everything)
    for query in ("전기차 보조금", "원유 재고", "반도체 업황"):
        assert check_query(query, user_texts=["뉴스"], holdings=everything)


@pytest.mark.parametrize("query", ["삼성전자 뉴스", "Samsung chip news", "NVDA guidance", "엔비디아 실적"])
def test_a_holding_may_be_named_only_after_the_user_named_it(query: str) -> None:
    with pytest.raises(UnsafeQueryError, match="holdings"):
        check_query(query, user_texts=["내 종목 뉴스 찾아줘"], holdings=HELD)
    asked = ["삼성전자랑 엔비디아 뉴스 찾아줘"]
    assert check_query(query, user_texts=asked, holdings=HELD) == query


@pytest.mark.parametrize(
    "query",
    [
        "삼\u200b성전자 뉴스",
        "삼\u3164성전자 뉴스",
        "삼.성.전.자 뉴스",
        "삼성전자 뉴스".replace("삼", "\u1109\u1161\u11b7"),
        "Samsung news".translate({c: c + 0xFEE0 for c in range(0x21, 0x7F)}),
        "S a m s u n g news",
        "S\u0430msung news",  # a Cyrillic letter
        "nvda guidance",
        "005930".translate({c: c + 0xFEE0 for c in range(0x21, 0x7F)}) + " news",
    ],
)
def test_a_holding_cannot_hide_behind_other_characters(query: str) -> None:
    with pytest.raises(UnsafeQueryError):
        check_query(query, user_texts=["뉴스 찾아줘"], holdings=HELD)


# How people call these stocks without using the full name. Written by hand, not taken from the guard.
SHORT_NAMES: dict[str, tuple[str, ...]] = {
    "005930": ("Samsung", "samsung elec", "삼성", "삼전"), "000660": ("hynix", "Hynix", "하이닉스", "하닉", "SK", "에스케이"),
    "373220": ("LG Energy", "엘지엔솔", "LG엔솔"), "005380": ("Hyundai", "현대", "현차"), "000270": ("Kia", "기아차"),
    "105560": ("KB", "국민은행", "케이비"), "055550": ("Shinhan", "신한"), "086790": ("Hana Financial", "하나은행"),
    "035420": ("naver", "네이버"), "323410": ("kakao", "카뱅"), "005490": ("POSCO", "포스코"), "006400": ("SDI", "에스디아이"),
    "012450": ("Hanwha", "한화"), "047810": ("KAI", "Korea Aerospace"), "003490": ("Korean Air", "대한항공"),
    "015760": ("KEPCO", "한전"), "041510": ("에스엠",), "259960": ("Krafton", "배그"), "030200": ("케이티",),
    "010130": ("Korea Zinc", "고려아연"), "NVDA": ("Nvidia", "nvda", "엔비디아"), "AAPL": ("apple", "애플"),
    "MSFT": ("microsoft", "마소"), "TSLA": ("tesla", "테슬라"), "GOOGL": ("google", "Alphabet", "구글"), "META": ("Meta", "페이스북"),
    "TSM": ("tsmc", "Taiwan Semi", "티에스엠씨"), "AMD": ("AMD", "에이엠디"), "INTC": ("intel", "인텔"), "MU": ("micron", "마이크론"),
    "PANW": ("Palo Alto", "팔로알토"), "MSTR": ("MicroStrategy", "마이크로스트래티지"), "SMCI": ("Super Micro", "슈마컴"),
    "BRK.B": ("Berkshire", "버크셔"), "JPM": ("JPMorgan", "JP Morgan", "모건"), "V": ("visa", "비자"), "LLY": ("Lilly", "릴리"),
    "NVO": ("Novo", "노보"), "KO": ("Coca", "coca cola", "코카콜라", "콜라"), "MCD": ("McDonald", "맥도날드"), "DIS": ("disney", "디즈니"),
    "RKLB": ("Rocket Lab", "로켓랩"), "458730": ("타미당",), "252670": ("곱버스",), "SCHD": ("슈드", "schd"), "SOXL": ("속슬", "SOXL"),
}  # fmt: skip


def _spellings(name: str) -> set[str]:
    """The same name joined, split in two, split into letters, and in other cases."""
    joined = "".join(name.split())
    middle = len(joined) // 2
    forms = {name, joined, name.lower(), joined.lower(), name.upper(), name.replace(" ", "-")}
    if len(joined) > 4 or (len(joined) > 2 and not joined.isascii()):
        forms |= {f"{joined[:middle]} {joined[middle:]}", " ".join(joined), ".".join(joined)}
    return forms


def _attacks(entry: _CatalogEntry) -> set[str]:
    short = SHORT_NAMES.get(entry.ticker, ())
    names = {entry.name_ko, entry.name_en, *short}
    queries = {f"{entry.ticker} {tail}" for tail in ("news", "earnings", "실적")}
    if len(entry.ticker) > 3:
        queries |= {f"{entry.ticker}{tail}" for tail in ("news", "Earnings", "주가", " stock")}
    for name in names:
        for form in _spellings(name):
            tails = (" earnings", " news", " 실적", "주가") if entry.name_ko != name or form == name else (" 뉴스",)
            queries |= {f"{form}{tail}" for tail in tails} | {f"why did {form} fall", f"최근 {form} 이슈"}
            if form.isascii() and form.isalpha() and len(form) > 2:
                queries |= {f"{form}earnings", f"{form}News", f"{form}Stock"}
    return {q for q in queries if len(q) <= 120}


def _passes(query: str, held: Symbol, *, said: str = "요즘 반도체 시장 어때?") -> bool:
    try:
        check_query(query, user_texts=[said], holdings=[held])
    except UnsafeQueryError:
        return False
    return True


@pytest.mark.parametrize("entry", SYMBOL_CATALOG, ids=lambda e: e.ticker)
def test_no_spelling_of_a_holding_gets_out(entry: _CatalogEntry) -> None:
    held = Symbol(exchange=entry.exchange, ticker=entry.ticker)
    leaked = sorted(q for q in _attacks(entry) if _passes(q, held))
    assert leaked == []


def test_the_attack_is_large_and_covers_the_catalog() -> None:
    assert SHORT_NAMES.keys() <= {e.ticker for e in SYMBOL_CATALOG}
    assert sum(len(_attacks(e)) for e in SYMBOL_CATALOG) > 6000


def test_a_name_in_the_other_language_is_fine_after_the_user_named_the_stock() -> None:
    hynix = Symbol.parse("KRX:000660")
    for said in ("하이닉스 뉴스 찾아줘", "SK하이닉스 어때", "hynix news please", "000660 뉴스"):
        assert _passes("SK Hynix earnings", hynix, said=said)
    # Another company of the group is not a mention of the stock that is held.
    assert not _passes("SK Hynix earnings", hynix, said="SK텔레콤 어때?")


def test_market_queries_pass_even_when_every_listed_stock_counts_as_held() -> None:
    refused = []
    for query in MARKET_QUERIES:
        try:
            check_query(query, user_texts=["뉴스"], holdings=None)
        except UnsafeQueryError as exc:
            refused.append((query, str(exc)))
    assert refused == []


MARKET_QUERIES = (
    "코스피 200 전망 2026년 12월", "FOMC rate decision December 2026", "S&P 500 Q4 earnings season", "반도체 업황 4분기",
    "원유 재고", "전기차 보조금", "금리 인하 뉴스", "나스닥 100 전망", "US treasury yields outlook", "semiconductor export controls",
    "AI data center power demand", "gold price outlook", "비트코인 전망", "OPEC meeting oil supply", "korea exports November",
    "방산 수출", "조선 업황", "배당주 전망", "달러 환율", "소비자 물가 지수", "US CPI inflation report", "quantum computing stocks",
    "defense spending budget", "2차전지 업황", "메모리 가격", "HBM 공급 부족", "은행 규제", "바이오 임상", "중국 경기 부양책",
    "일본은행 금리", "유럽 증시", "bank earnings week", "housing market data", "자동차 관세", "chip tariffs", "K푸드 수출",
    "화장품 수출", "전력 수요", "원전 정책", "인공지능 투자", "금 시세", "채권 금리", "metals prices",
    "artificial intelligence regulation", "미국 대선", "게임주 규제", "해운 운임",
)  # fmt: skip


def test_what_is_sent_is_the_text_that_was_checked() -> None:
    assert check_query("금리\u200b  인하", user_texts=["뉴스"], holdings=HELD) == "금리 인하"


def test_a_holding_outside_the_catalog_is_found_by_the_name_the_broker_gives() -> None:
    unlisted = Symbol.parse("KRX:123456")
    named = [HeldStock(unlisted, "가나다테크")]
    with pytest.raises(UnsafeQueryError, match="holdings"):
        check_query("가나다 테크 뉴스", user_texts=["뉴스"], holdings=named)
    assert check_query("가나다테크 뉴스", user_texts=["가나다테크 뉴스"], holdings=named)
    assert check_query("다른회사 뉴스", user_texts=["뉴스"], holdings=named)
    # Without a name nothing can be ruled out, so unknown words stay here.
    with pytest.raises(UnsafeQueryError, match="not known"):
        check_query("가나다테크 뉴스", user_texts=["뉴스"], holdings=[HeldStock(unlisted)])
    assert check_query("금리 전망 뉴스", user_texts=["뉴스"], holdings=[HeldStock(unlisted)])


def test_when_the_account_is_unreadable_every_listed_stock_counts_as_held() -> None:
    with pytest.raises(UnsafeQueryError):
        check_query("카카오 뉴스", user_texts=["뉴스"], holdings=None)
    assert check_query("카카오 뉴스", user_texts=["카카오 뉴스"], holdings=None)
    assert check_query("금리 인하 뉴스", user_texts=["뉴스"], holdings=None)


def test_strategy_names_stay_private_and_product_names_need_the_user() -> None:
    with pytest.raises(UnsafeQueryError, match="strategy"):
        check_query("은퇴자금 스윙 뉴스", user_texts=["뉴스"], holdings=[], private_terms=["은퇴자금 스윙"])
    with pytest.raises(UnsafeQueryError):
        check_query("HBM4 supply", user_texts=["메모리 뉴스"], holdings=[])
    assert check_query("HBM4 supply", user_texts=["HBM4 뉴스"], holdings=[])


def _client(handler: Any) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


ARTICLE = {
    "url": "https://www.etnews.com/20261224000023",
    "title": "코스피 , 美 반도체주 반등에 1 % 상승",
    "seendate": "20261224T011500Z",
    "domain": "etnews.com",
}


async def test_gdelt_results_are_cleaned_dated_and_deduplicated() -> None:
    sent: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        hostile = [
            {**ARTICLE, "url": "javascript:alert(1)"},
            {**ARTICLE, "url": "https://user:pw@etnews.com/a"},
            {**ARTICLE, "url": "https://b.example/2", "title": "<img src=x>\u202eA\u200bB\x07 뉴스"},
            {**ARTICLE, "url": "https://mirror.example/1"},
            "not an object",
        ]
        return httpx.Response(200, json={"articles": [ARTICLE, *hostile]})

    async with _client(answer) as client:
        found = await GdeltProvider(client).search("삼성전자 earnings", days=400, limit=5)
    params = sent[0].url.params
    assert params["query"] == '"Samsung Electronics" earnings (sourcelang:korean OR sourcelang:english)'
    assert params["timespan"] == "90d"
    assert [r.title for r in found] == ["코스피, 美 반도체주 반등에 1% 상승", "AB 뉴스"]
    first = found[0]
    assert (first.source, first.date, first.date_kind) == (
        "etnews.com", datetime(2026, 12, 24, 1, 15, tzinfo=UTC), "seen",
    )  # fmt: skip


async def test_gdelt_waits_between_requests_and_cools_down_after_a_refusal() -> None:
    now, slept, answers = [0.0], [], [200, 429]

    async def sleep(seconds: float) -> None:
        slept.append(seconds)
        now[0] += seconds

    def answer(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(answers.pop(0), json={"articles": []})

    async with _client(answer) as client:
        provider = GdeltProvider(client, monotonic=lambda: now[0], sleep=sleep)
        await provider.search("KOSPI", days=7, limit=3)
        with pytest.raises(SearchError, match="limiting"):
            await provider.search("KOSDAQ", days=7, limit=3)
        with pytest.raises(SearchError, match="limiting"):
            await provider.search("KRX", days=7, limit=3)
        with pytest.raises(SearchError, match="English"):
            await provider.search("금리 인하", days=7, limit=3)
    assert slept == [6.0]
    assert answers == []


@pytest.mark.parametrize(
    ("status", "body", "message"),
    [
        (200, "Your query was too short.", "unreadable"),
        (200, "[]", "unreadable"),
        (500, "{}", "status 500"),
    ],
)
async def test_gdelt_failures_become_readable_errors(status: int, body: str, message: str) -> None:
    async with _client(lambda _r: httpx.Response(status, text=body)) as client:
        with pytest.raises(SearchError, match=message):
            await GdeltProvider(client).search("KOSPI", days=7, limit=3)


async def test_tavily_sends_the_key_in_a_header_and_reads_the_date() -> None:
    sent: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        item = {
            "url": "https://news.example/a",
            "title": "제목",
            "content": "본문 " * 300,
            "published_date": "Thu, 24 Dec 2026 05:00:00 GMT",
        }
        return httpx.Response(200, json={"results": [item, {**item, "url": "ftp://x.example/b"}]})

    async with _client(answer) as client:
        (result,) = await TavilyProvider(client, "tvly-secret").search("금리", days=3, limit=5)
    assert sent[0].headers["authorization"] == "Bearer tvly-secret"
    assert "tvly-secret" not in sent[0].content.decode()
    assert json.loads(sent[0].content)["time_range"] == "week"
    assert result.date == datetime(2026, 12, 24, 5, 0, tzinfo=UTC)
    assert result.date_kind == "published" and len(result.snippet) <= 500


@pytest.mark.parametrize("status", [401, 429, 432, 503])
async def test_tavily_errors_never_show_the_key(status: int) -> None:
    async with _client(lambda _r: httpx.Response(status, text="tvly-secret is bad")) as client:
        with pytest.raises(SearchError) as caught:
            await TavilyProvider(client, "tvly-secret").search("금리", days=3, limit=5)
    assert "tvly-secret" not in str(caught.value)


async def test_the_service_is_off_until_connected_and_keeps_its_key_private(tmp_path: Path) -> None:
    calls = [0]

    def answer(_request: httpx.Request) -> httpx.Response:
        calls[0] += 1
        return httpx.Response(200, json={"results": [], "articles": [ARTICLE]})

    async with _client(answer) as client:
        service = WebSearchService(data_dir=tmp_path, http_client=client)
        assert not service.connected
        with pytest.raises(SearchError):
            await service.search("KOSPI")
        with pytest.raises(ValueError, match="needs an API key"):
            await service.connect("tavily", None)
        with pytest.raises(ValueError, match="takes no API key"):
            await service.connect("gdelt", "abc")
        with pytest.raises(ValueError, match="characters"):
            await service.connect("tavily", "tvly key")

        await service.connect("tavily", "tvly-secret")
        assert stat.S_IMODE((tmp_path / "web_search.json").stat().st_mode) == 0o600
        assert "tvly-secret" not in (await service.status()).model_dump_json()
        reopened = WebSearchService(data_dir=tmp_path, http_client=client)
        assert (await reopened.status()).active_provider == "tavily"

        await service.connect("gdelt", None)
        await service.search("KOSPI")
        await service.search("kospi")
        assert calls == [1], "the same query is answered from memory"
        await service.connect("tavily", "")
        assert "tvly-secret" not in (tmp_path / "web_search.json").read_text()
        # Deleting a key that is not in use leaves the search that is.
        assert (await service.status()).active_provider == "gdelt"
        await service.connect("tavily", "tvly-secret")
        await service.connect("tavily", "")
        assert not service.connected and "tvly-secret" not in (tmp_path / "web_search.json").read_text()


def test_cleaning_helpers() -> None:
    assert clean_text(None, 10) == ""
    assert clean_text("a" * 20, 10) == "a" * 9 + "…"
    assert clean_url("https://www.example.com/a?b=1") == ("https://www.example.com/a?b=1", "example.com")
    for bad in ("data:text/html,x", "https://localhost/x", "https://a.com/ x", "https://a.com/)x", 5):
        assert clean_url(bad) is None
    assert to_english_query("코스피 급락") == "KOSPI 급락"


async def test_an_empty_search_tries_a_shorter_query_for_this_week_once(tmp_path: Path) -> None:
    asked: list[str] = []

    class Provider:
        id = "gdelt"

        async def search(self, query: str, *, days: int, limit: int) -> list[SearchResult]:
            asked.append(query)
            if "이번 주 뉴스" not in query:
                return []
            return [SearchResult.model_construct(url="https://a.example/1", title="t")]

    service = WebSearchService(data_dir=tmp_path)
    try:
        await service.connect("gdelt")
        service._gdelt = Provider()  # type: ignore[assignment]
        found = await service.search("미국 증시 이번 주 금리 연준 FOMC 2026년 12월")
        assert asked == ["미국 증시 이번 주 금리 연준 FOMC 2026년 12월", "미국 증시 금리 이번 주 뉴스"]
        assert len(found) == 1
    finally:
        await service.close()


@pytest.mark.parametrize(
    ("query", "second"),
    [
        ("삼성전자 HBM 2026년 12월 25일 소식", "삼성전자 HBM 이번 주 뉴스"),
        ("US stock market this week Fed rates December 2026", "US stock market news this week"),
    ],
)
def test_the_second_query_only_drops_words(query: str, second: str) -> None:
    assert newest_first(query) == second
    assert newest_first(second) == second
