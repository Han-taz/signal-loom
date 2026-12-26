"""Web search through the connected AI gateway.

A model runs the search, but only the search records of the reply are read. What the model wrote
is dropped, so an invented headline or address cannot become a result.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from datetime import UTC, datetime, timedelta
from typing import Any

from app.ai.adapters import OpenAICompatibleAdapter
from app.ai.models import AIProviderError
from app.search.models import SearchError, SearchProviderId, SearchResult
from app.search.providers import make_result

# A search and the citations took 5 to 7 seconds on 2026-12-25.
_TIMEOUT_SECONDS = 30.0
_MAX_TOKENS = 900
_SYSTEM = (
    "You are the search step of a news reader. Search the web once with the given query. Then "
    "write one short sentence per relevant article and cite the article. Add nothing else."
)
# Families that search through `web_search_options`, cheapest first.
_SEARCHING_MODELS = tuple(re.compile(p) for p in (r"claude.*haiku", r"claude.*sonnet", r"sonar", r"search", r"claude"))
_AGE = re.compile(r"(\d+)\s+(minute|hour|day|week|month|year)s?\s+ago", re.IGNORECASE)
_AGE_UNITS = {
    "minute": timedelta(minutes=1),
    "hour": timedelta(hours=1),
    "day": timedelta(days=1),
    "week": timedelta(days=7),
    "month": timedelta(days=30),
    "year": timedelta(days=365),
}
# Google's grounding links hide the publisher behind a redirect.
_REDIRECT_HOSTS = frozenset({"vertexaisearch.cloud.google.com"})


def searching_models(names: Iterable[str]) -> list[str]:
    """The gateway's models that may search, best choice first: cheap family, newest version."""

    def family(name: str) -> int | None:
        return next((n for n, p in enumerate(_SEARCHING_MODELS) if p.search(name.lower())), None)

    ranked = sorted(set(names), reverse=True)
    # A dated or "latest" name points at a model that is also listed by its version.
    ranked.sort(key=lambda name: bool(re.search(r"latest|\d{8}", name)))
    ranked.sort(key=lambda name: rank if (rank := family(name)) is not None else 99)
    return [name for name in ranked if family(name) is not None]


def _page_date(raw: object, now: datetime) -> datetime | None:
    text = raw if isinstance(raw, str) else ""
    if match := _AGE.fullmatch(text.strip()):
        try:
            moment = now - int(match.group(1)) * _AGE_UNITS[match.group(2).lower()]
        except OverflowError:
            return None
        # The age names a day, not a time. Noon UTC is that day in Seoul and in New York.
        return moment.replace(hour=12, minute=0, second=0, microsecond=0)
    for pattern in ("%B %d, %Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(text.strip(), pattern).replace(tzinfo=UTC)
        except ValueError:
            continue
    return None


def _dicts(raw: object) -> list[dict[str, Any]]:
    return [item for item in raw if isinstance(item, dict)] if isinstance(raw, list) else []


def read_results(
    message: dict[str, Any], *, days: int, limit: int, now: datetime
) -> list[SearchResult] | None:
    """The pages in the reply's search records, cited ones first. None when nothing was searched."""
    fields = message.get("provider_specific_fields")
    fields = fields if isinstance(fields, dict) else {}
    calls = _dicts(fields.get("web_search_results"))
    pages = [page for call in calls for page in _dicts(call.get("content"))]
    if calls and not pages and any(isinstance(call.get("content"), dict) for call in calls):
        raise SearchError(
            "The AI connection's search failed.", "AI 연결의 검색이 오류로 끝났어요. 잠시 뒤에 다시 해 보세요."
        )
    annotations = [
        note["url_citation"]
        for note in _dicts(message.get("annotations"))
        if isinstance(note.get("url_citation"), dict)
    ]
    if not calls and not annotations:
        return None

    raw_groups = fields.get("citations")
    groups = raw_groups if isinstance(raw_groups, list) else []
    quotes: dict[str, list[str]] = {}
    for cited in (c for group in groups for c in _dicts(group)):
        url, text = cited.get("url"), cited.get("cited_text")
        if isinstance(url, str) and isinstance(text, str):
            quotes.setdefault(url, []).append(text.replace("**", "").strip())

    found: dict[str, SearchResult] = {}
    for page in [*pages, *annotations]:
        date = _page_date(page.get("page_age"), now)
        quoted = quotes.get(str(page.get("url")), [])
        # Without a date only a page the model used for its answer counts as news.
        if date < now - timedelta(days=days + 1) if date is not None else pages and not quoted:
            continue
        snippet = " ".join(quoted)
        result = make_result("ai", page, snippet=snippet, date=date, date_kind="updated")
        # A page without a title of its own says nothing about its content.
        if result is None or result.source in _REDIRECT_HOSTS or result.title == result.source:
            continue
        found.setdefault(result.url, result)
    return sorted(found.values(), key=lambda r: r.url not in quotes)[:limit]


class GatewayProvider:
    """Searches with one model of the gateway, which bills the search and its tokens."""

    id: SearchProviderId = "ai"

    def __init__(
        self,
        gateway: OpenAICompatibleAdapter,
        model: str,
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._gateway = gateway
        self._model = model
        self._clock = clock

    async def search(self, query: str, *, days: int, limit: int) -> list[SearchResult]:
        now = self._clock()
        body = {
            "model": self._model,
            "messages": [
                {"role": "system", "content": _SYSTEM},
                {
                    "role": "user",
                    "content": f"Query: {query}\nToday is {now:%Y-%m-%d}. Look for news of the last {days} days.",
                },
            ],
            "max_tokens": _MAX_TOKENS,
            "web_search_options": {"search_context_size": "low"},
        }
        try:
            message = await self._gateway.chat_message(body, timeout_seconds=_TIMEOUT_SECONDS)
        except AIProviderError as exc:
            raise SearchError(
                f"The AI connection did not search ({exc.message})",
                "AI 연결로 검색하지 못했어요. 모델이나 사용량을 확인해 주세요.",
            ) from exc
        results = read_results(message, days=days, limit=limit, now=now)
        if results is None:
            raise SearchError(
                f"The model {self._model} answered without searching. Choose another model.",
                f"{self._model} 모델이 검색하지 않고 답했어요. 다른 모델을 골라 주세요.",
            )
        return results
