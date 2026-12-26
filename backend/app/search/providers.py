"""Search providers. Each turns a checked query into cleaned results."""

from __future__ import annotations

import asyncio
import re
import time
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any, Literal, Protocol

import httpx

from app.market.symbols import SYMBOL_CATALOG
from app.search.models import (
    SearchError,
    SearchProviderId,
    SearchResult,
    clean_text,
    clean_url,
)

_TIMEOUT_SECONDS = 30.0
_HEADERS = {"user-agent": "stock-research-client/1.0", "accept": "application/json"}
_HANGUL = re.compile(r"[가-힣]")


class WebSearchProvider(Protocol):
    @property
    def id(self) -> SearchProviderId: ...

    async def search(self, query: str, *, days: int, limit: int) -> list[SearchResult]: ...


def make_result(
    provider: SearchProviderId,
    item: Any,
    *,
    snippet: object,
    date: datetime | None,
    date_kind: Literal["published", "seen", "updated"] = "published",
) -> SearchResult | None:
    if not isinstance(item, dict):
        return None
    address = clean_url(item.get("url"))
    title = clean_text(item.get("title"), 200)
    if address is None or not title:
        return None
    return SearchResult(
        title=title,
        url=address[0],
        source=address[1],
        snippet=clean_text(snippet, 500),
        date=date,
        date_kind=date_kind,
        provider=provider,
    )


def _unreadable() -> SearchError:
    return SearchError(
        "The search provider sent an unreadable answer.", "검색 서비스의 답을 읽을 수 없어요."
    )


def _busy() -> SearchError:
    return SearchError(
        "The search provider is limiting requests. Try again in a minute.",
        "지금 요청을 제한하고 있어요. 1분 뒤에 다시 해 보세요.",
    )


def _silent(exc: httpx.HTTPError) -> SearchError:
    return SearchError(
        f"The search provider did not answer ({type(exc).__name__}).", "검색 서비스가 답하지 않았어요."
    )


def _bad_status(status: int) -> SearchError:
    return SearchError(
        f"The search provider answered with status {status}.",
        f"검색 서비스가 오류를 돌려줬어요 (상태 {status}).",
    )


def _json_object(response: httpx.Response) -> dict[str, Any]:
    try:
        body: Any = response.json()
    except ValueError as exc:
        raise _unreadable() from exc
    if not isinstance(body, dict):
        raise _unreadable()
    return body


def to_english_query(query: str) -> str:
    """Replace Korean company names with quoted English ones, because GDELT matches English."""
    pairs = sorted(
        ((name, entry.name_en) for entry in SYMBOL_CATALOG for name in (entry.name_ko, *entry.aliases[:1])),
        key=lambda pair: -len(pair[0]),
    )
    for korean, english in pairs:
        if len(korean) > 1 and _HANGUL.search(korean) and korean in query:
            query = query.replace(korean, f' "{english}" ')
    query = query.replace("코스피", " KOSPI ").replace("코스닥", " KOSDAQ ")
    return " ".join(query.split())


class GdeltProvider:
    """GDELT DOC 2.0: news of the last three months in 65 languages, free and without a key.

    Its terms allow any use with a citation. It answers one request every five seconds at best.
    """

    id: SearchProviderId = "gdelt"
    _URL = "https://api.gdeltproject.org/api/v2/doc/doc"
    _MIN_GAP_SECONDS = 6.0
    _COOL_DOWN_SECONDS = 60.0

    def __init__(
        self,
        client: httpx.AsyncClient,
        *,
        monotonic: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._client = client
        self._monotonic = monotonic
        self._sleep = sleep
        self._lock = asyncio.Lock()
        self._next_at = 0.0

    async def search(self, query: str, *, days: int, limit: int) -> list[SearchResult]:
        text = re.sub(r"[^\w\s&.\-\"']", " ", to_english_query(query))
        if _HANGUL.search(text):
            raise SearchError(
                "This provider matches English only. Send the query in English.",
                "영어 검색어만 받아요.",
            )
        params = {
            "query": f"{text} (sourcelang:korean OR sourcelang:english)",
            "mode": "artlist",
            "format": "json",
            "sort": "hybridrel",
            "timespan": f"{min(days, 90)}d",
            "maxrecords": str(limit * 2),
        }
        async with self._lock:
            wait = self._next_at - self._monotonic()
            if wait > self._MIN_GAP_SECONDS:
                raise _busy()
            if wait > 0:
                await self._sleep(wait)
            try:
                response = await self._client.get(self._URL, params=params, headers=_HEADERS, timeout=_TIMEOUT_SECONDS)
            except httpx.HTTPError as exc:
                raise _silent(exc) from exc
            finally:
                self._next_at = self._monotonic() + self._MIN_GAP_SECONDS
            if response.status_code == 429:
                self._next_at = self._monotonic() + self._COOL_DOWN_SECONDS
                raise _busy()
        if response.status_code != 200:
            raise _bad_status(response.status_code)
        articles = _json_object(response).get("articles", [])
        found: dict[str, SearchResult] = {}
        for item in articles if isinstance(articles, list) else []:
            result = make_result(self.id, item, snippet="", date=_gdelt_time(item), date_kind="seen")
            if result is not None:
                # The same wire story appears on many sites.
                found.setdefault(result.title.lower(), result)
        return list(found.values())[:limit]


def _gdelt_time(item: Any) -> datetime | None:
    try:
        return datetime.strptime(str(item["seendate"]), "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
    except (KeyError, TypeError, ValueError):
        return None


class TavilyProvider:
    """Tavily search API with a key. One credit per basic search."""

    id: SearchProviderId = "tavily"
    _URL = "https://api.tavily.com/search"

    def __init__(self, client: httpx.AsyncClient, api_key: str) -> None:
        self._client = client
        self._api_key = api_key

    async def search(self, query: str, *, days: int, limit: int) -> list[SearchResult]:
        period = "day" if days <= 1 else "week" if days <= 7 else "month" if days <= 31 else "year"
        try:
            response = await self._client.post(
                self._URL,
                headers={**_HEADERS, "authorization": f"Bearer {self._api_key}"},
                json={
                    "query": query,
                    "topic": "news",
                    "time_range": period,
                    "max_results": limit,
                    "search_depth": "basic",
                },
                timeout=_TIMEOUT_SECONDS,
            )
        except httpx.HTTPError as exc:
            raise _silent(exc) from exc
        if response.status_code in {401, 403}:
            raise SearchError(
                "The search provider refused the API key.", "검색 서비스가 API 키를 거절했어요."
            )
        if response.status_code in {429, 432, 433}:
            raise SearchError(
                "The search quota is used up or requests are too frequent.",
                "검색 사용량을 다 썼거나 요청이 너무 잦아요.",
            )
        if response.status_code != 200:
            raise _bad_status(response.status_code)
        items = _json_object(response).get("results", [])
        results = [
            make_result(self.id, item, snippet=item.get("content"), date=_published(item))
            for item in (items if isinstance(items, list) else [])
            if isinstance(item, dict)
        ]
        return [result for result in results if result is not None][:limit]


def _published(item: dict[str, Any]) -> datetime | None:
    raw = item.get("published_date")
    if not isinstance(raw, str):
        return None
    for parse in (parsedate_to_datetime, datetime.fromisoformat):
        try:
            moment = parse(raw)
        except ValueError:
            continue
        return moment.replace(tzinfo=UTC) if moment.tzinfo is None else moment.astimezone(UTC)
    return None
