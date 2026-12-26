"""Chooses the connected search provider and keeps its key beside the AI provider keys."""

from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any, Protocol

import httpx
from pydantic import BaseModel, ConfigDict, ValidationError

from app.ai.adapters import OpenAICompatibleAdapter
from app.ai.hub import atomic_write_0600
from app.search.ai_provider import GatewayProvider, searching_models
from app.search.models import (
    SEARCH_PROVIDER_IDS,
    SearchError,
    SearchProviderId,
    SearchProviderInfo,
    SearchResult,
    SearchStatus,
)
from app.search.providers import GdeltProvider, TavilyProvider, WebSearchProvider

MAX_RESULTS = 6
_CACHE_SECONDS = 600.0
_CACHE_ENTRIES = 64

# Models tried when the user names none. Each try costs one search and up to 30 seconds.
_MODELS_TRIED = 2
# Always in the news, in Korean, and says nothing about the user.
_TEST_QUERY = "코스피"

_FACTS: dict[SearchProviderId, dict[str, Any]] = {
    "ai": {
        "label": "AI 연결",
        "needs_key": False,
        "signup_url": None,
        "terms_url": "https://docs.litellm.ai/docs/completion/web_search",
        "recommended": True,
        "limits_ko": "이미 연결한 AI(LiteLLM)로 검색해요. 한국어로 찾고 5~10초 걸려요. 검색할 때마다 "
        "AI 요금이 나갈 수 있어요. 2026년 12월 Claude 기준 1번에 약 $0.01와 토큰 요금이에요.",
        "limits_en": "Searches with the AI you already connected (LiteLLM). Takes Korean queries and 5 "
        "to 10 seconds. Each search may cost money: about $0.01 plus tokens with Claude in December 2026.",
    },
    "gdelt": {
        "label": "GDELT",
        "needs_key": False,
        "signup_url": None,
        "terms_url": "https://www.gdeltproject.org/about.html",
        "limits_ko": "무료, 키 없음. 최근 3개월 뉴스 제목만 찾고 영어 검색어로 찾아요. 10초 넘게 걸리고, 요청을 거절할 때가 많아요.",
        "limits_en": "Free, no key. Finds news titles of the last three months with English queries. "
        "It takes over 10 seconds and refuses many requests.",
    },
    "tavily": {
        "label": "Tavily",
        "needs_key": True,
        "signup_url": "https://app.tavily.com",
        "terms_url": "https://www.tavily.com/terms",
        "limits_ko": "API 키 필요. 한국어 검색과 본문 요약을 줘요. 검색 1번에 1크레딧을 쓰고, 약관상 검색어를 보관할 수 있어요.",
        "limits_en": "Needs an API key. Takes Korean queries and returns excerpts. One credit per "
        "search. Its terms let it keep queries.",
    },
}


# Words that pull a search towards the date of an event instead of this week's articles.
_DATE_WORDS = re.compile(
    r"(?<!\d)(?:19|20)\d{2}\s*년?(?=\s|$)|(?<!\d)\d{1,2}\s*(?:월|일)(?=\s|$)"
    r"|(?:이번|지난)\s*(?:주|달)|최근|요즘|오늘|최신|뉴스|소식|기사|분위기|정리"
    r"|\b(?:january|february|march|april|may|june|july|august|september|october|november|december"
    r"|this week|today|latest|recent|news)\b",
    re.IGNORECASE,
)
_WORDS_KEPT = 3


def newest_first(query: str) -> str:
    """A second query for an empty result: the first words of the checked one, asking for this week.

    Measured on 25 December 2026: "미국 증시 이번 주 금리 연준 FOMC 2026년 12월" returned nine pages about
    the meeting two weeks before, all rightly dropped as old. "미국 증시 금리 이번 주 뉴스" returned
    articles of the day.
    """
    words = _DATE_WORDS.sub(" ", query).split()[:_WORDS_KEPT]
    korean = re.search(r"[가-힣]", query) is not None
    return " ".join([*words, "이번 주 뉴스" if korean else "news this week"])


def _checked_key(raw: str) -> str:
    """A key goes into an HTTP header, which takes ASCII without spaces only."""
    key = raw.strip()
    if key and (not key.isascii() or not key.isprintable() or any(ch.isspace() for ch in key)):
        raise ValueError("The API key contains characters that cannot be part of a key.")
    return key


class _Stored(BaseModel):
    model_config = ConfigDict(extra="ignore")

    active: SearchProviderId | None = None
    # Providers the user turned on before the active one. They answer when it fails.
    fallbacks: list[SearchProviderId] = []
    model: str | None = None
    keys: dict[str, str] = {}


class AIConnection(Protocol):
    """What the search needs from the AI provider settings."""

    def search_gateway(self) -> OpenAICompatibleAdapter | None: ...

    async def gateway_model_names(self) -> list[str]: ...


class WebSearchService:
    """Off until the user connects a provider, because a query leaves this machine."""

    def __init__(
        self,
        *,
        data_dir: Path,
        http_client: httpx.AsyncClient | None = None,
        ai: AIConnection | None = None,
    ) -> None:
        self._ai = ai
        self._file = data_dir / "web_search.json"
        self._owns_client = http_client is None
        self._client = http_client or httpx.AsyncClient(follow_redirects=False)
        self._stored = self._load()
        self._gdelt = GdeltProvider(self._client)
        self._cache: dict[tuple[str, int], tuple[float, list[SearchResult]]] = {}

    def _load(self) -> _Stored:
        try:
            return _Stored.model_validate_json(self._file.read_text(encoding="utf-8"))
        except (OSError, ValidationError):
            return _Stored()

    async def close(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    @property
    def connected(self) -> bool:
        return self._stored.active is not None

    async def status(self) -> SearchStatus:
        gateway = self._ai.search_gateway() if self._ai is not None else None
        names = await self._ai.gateway_model_names() if self._ai is not None and gateway else []

        def info(pid: SearchProviderId) -> SearchProviderInfo:
            if pid == "ai":
                extra = {"configured": gateway is not None, "models": searching_models(names),
                         "model": self._stored.model}  # fmt: skip
            else:
                needs_key = _FACTS[pid]["needs_key"]
                extra = {"configured": not needs_key or bool(self._stored.keys.get(pid))}
            return SearchProviderInfo.model_validate(
                {"id": pid, "fallback": pid in self._stored.fallbacks, **_FACTS[pid], **extra}
            )

        return SearchStatus(
            connected=self.connected,
            active_provider=self._stored.active,
            how_to_connect_ko="설정 > AI 연결 > 웹 검색에서 'AI 연결'을 켜 주세요. 이미 연결한 AI로 뉴스를 찾아요. "
            "GDELT(무료)나 Tavily API 키로도 쓸 수 있어요.",
            how_to_connect_en="Open Settings > AI > Web search and turn on the AI connection. "
            "It finds news with the AI you already connected. GDELT (free) or a Tavily API key also work.",
            providers=[info(pid) for pid in SEARCH_PROVIDER_IDS],
        )

    async def connect(
        self, provider: SearchProviderId | None, api_key: str | None = None, model: str | None = None
    ) -> None:
        """Choose the provider, or none. An empty key deletes the stored one.

        The AI connection is stored only after a search with the model worked (SearchError if not).
        """
        stored = self._stored
        keys = dict(stored.keys)
        if model is not None and provider != "ai":
            raise ValueError("Only the AI connection takes a model.")
        if api_key is not None:
            if provider is None or not _FACTS[provider]["needs_key"]:
                raise ValueError("This provider takes no API key.")
            cleaned = _checked_key(api_key)
            keys.pop(provider, None)
            if cleaned:
                keys[provider] = cleaned
            else:
                active = None if stored.active == provider else stored.active
                rest = [p for p in stored.fallbacks if p != provider] if active else []
                self._save(stored.model_copy(update={"active": active, "fallbacks": rest, "keys": keys}))
                return
        if provider is not None and _FACTS[provider]["needs_key"] and not keys.get(provider):
            raise ValueError("This provider needs an API key.")
        if provider == "ai":
            model, _ = await self._working_model(model)
        earlier = [stored.active, *stored.fallbacks] if provider is not None else []
        self._save(
            _Stored(
                active=provider,
                fallbacks=[p for p in dict.fromkeys(earlier) if p is not None and p != provider],
                model=model if provider == "ai" else stored.model,
                keys=keys,
            )
        )

    def _save(self, updated: _Stored) -> None:
        atomic_write_0600(self._file, json.loads(updated.model_dump_json()))
        self._stored = updated
        self._cache.clear()

    async def _working_model(self, wanted: str | None) -> tuple[str, list[SearchResult]]:
        """Search with the wanted model, or with the likely ones until one returns news."""
        if self._ai is None or (gateway := self._ai.search_gateway()) is None:
            raise ValueError("Connect a LiteLLM gateway under AI settings first.")
        candidates = [wanted] if wanted else searching_models(await self._ai.gateway_model_names())
        failure = SearchError(
            "The AI connection offers no model that can search.",
            "연결한 AI에 검색할 수 있는 모델이 없어요.",
        )
        for name in candidates[:_MODELS_TRIED]:
            try:
                results = await GatewayProvider(gateway, name).search(_TEST_QUERY, days=7, limit=3)
            except SearchError as exc:
                failure = exc
                continue
            if results:
                return name, results
            failure = SearchError(
                f"The model {name} returned no readable news.", f"{name} 모델이 읽을 수 있는 뉴스를 주지 않았어요."
            )
        raise failure

    def _provider(self, provider: SearchProviderId, api_key: str | None = None) -> WebSearchProvider:
        if provider == "gdelt":
            return self._gdelt
        if provider == "ai":
            gateway = self._ai.search_gateway() if self._ai is not None else None
            if gateway is None or self._stored.model is None:
                raise SearchError(
                    "The AI connection for searching is gone.", "검색에 쓰던 AI 연결이 없어졌어요."
                )
            return GatewayProvider(gateway, self._stored.model)
        try:
            key = _checked_key(api_key or "") or self._stored.keys.get(provider, "")
        except ValueError as exc:
            raise SearchError(str(exc), "API 키에 쓸 수 없는 문자가 있어요.") from exc
        if not key:
            raise SearchError("This provider needs an API key.", "API 키가 필요해요.")
        return TavilyProvider(self._client, key)

    async def search(self, query: str, *, days: int = 7) -> list[SearchResult]:
        """Search with the active provider, then with the earlier ones if it fails.

        Call `check_query` on the query first.
        """
        if self._stored.active is None:
            raise SearchError("No web search provider is connected.", "웹 검색이 연결되지 않았어요.")
        key = (query.lower(), days)
        cached = self._cache.get(key)
        if cached is not None and time.monotonic() - cached[0] < _CACHE_SECONDS:
            return cached[1]
        failures: list[tuple[str, SearchError]] = []
        for pid in (self._stored.active, *self._stored.fallbacks):
            try:
                provider = self._provider(pid)
                results = await provider.search(query, days=days, limit=MAX_RESULTS)
                if not results and (simpler := newest_first(query)) != query:
                    results = await provider.search(simpler, days=days, limit=MAX_RESULTS)
            except SearchError as exc:
                failures.append((_FACTS[pid]["label"], exc))
                continue
            self._cache[key] = (time.monotonic(), results)
            while len(self._cache) > _CACHE_ENTRIES:
                self._cache.pop(next(iter(self._cache)))
            return results
        prefix = "Every search failed. " if len(failures) > 1 else ""
        raise SearchError(
            prefix + " ".join(f"{name}: {exc}" for name, exc in failures),
            " ".join(f"{name}: {exc.ko}" for name, exc in failures),
        )

    async def test(
        self, provider: SearchProviderId, api_key: str | None, model: str | None = None
    ) -> tuple[list[SearchResult], str | None]:
        """Run one fixed query, before or after the provider is connected. Returns the model used."""
        if provider == "ai":
            try:
                name, results = await self._working_model(model or self._stored.model)
            except ValueError as exc:
                raise SearchError(str(exc), "먼저 AI 연결에서 LiteLLM을 연결해 주세요.") from exc
            return results, name
        return await self._provider(provider, api_key).search("KOSPI", days=7, limit=3), None
