"""Searching through the AI connection: only search records count, and who answers when it fails."""

from __future__ import annotations

import copy
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.ai.adapters import OpenAICompatibleAdapter
from app.search.ai_provider import read_results, searching_models
from app.search.models import SearchError
from app.search.service import WebSearchService

NOW = datetime(2026, 12, 25, 10, tzinfo=UTC)
RECORDED: dict[str, Any] = json.loads(
    (Path(__file__).parent / "fixtures" / "ai_web_search.json").read_text(encoding="utf-8")
)
HAIKU, SONNET = "anthropic/claude-haiku-5-5", "anthropic/claude-sonnet-5-5"


def test_a_real_reply_gives_title_address_source_date_and_quote() -> None:
    results = read_results(RECORDED["claude"], days=7, limit=10, now=NOW)
    assert results is not None
    first = results[0]
    assert first.title.startswith("'반도체 호황' 삼성 하반기 메모리 성과급 최대 100%")
    assert (first.url, first.source) == ("https://www.fnnews.com/news/202612221437325612", "fnnews.com")
    assert first.date is not None and first.date.date().isoformat() == "2026-12-22"
    assert (first.date_kind, first.provider) == ("updated", "ai")
    assert "메모리" in first.snippet and "**" not in first.snippet
    # Pages of 28 and 29 days ago are outside the week that was asked for.
    assert not any("wowtv" in result.url for result in results)
    longer = read_results(RECORDED["claude"], days=60, limit=20, now=NOW)
    assert longer is not None and any("wowtv" in result.url for result in longer)


def test_what_the_model_wrote_never_becomes_a_result() -> None:
    message = copy.deepcopy(RECORDED["claude"])
    message["content"] = "[특종](https://invented.example/1) 삼성전자 100만원 돌파"
    cited = {"url": "https://invented.example/2", "title": "Invented", "cited_text": "x"}
    message["provider_specific_fields"]["citations"].append([cited])
    results = read_results(message, days=7, limit=20, now=NOW)
    assert results and not any("invented" in result.url for result in results)
    assert read_results({"content": message["content"]}, days=7, limit=5, now=NOW) is None


def test_links_that_hide_the_publisher_are_dropped() -> None:
    assert RECORDED["gemini"]["annotations"]
    assert read_results(RECORDED["gemini"], days=7, limit=5, now=NOW) == []


def test_openai_style_annotations_have_no_invented_date() -> None:
    note = {"type": "url_citation", "url_citation": {"url": "https://a.example/1", "title": "제목"}}
    (result,) = read_results({"annotations": [note, "junk"]}, days=7, limit=5, now=NOW) or []
    assert (result.title, result.source, result.date) == ("제목", "a.example", None)


def test_a_failed_search_inside_the_reply_is_an_error() -> None:
    failed = {"type": "web_search_tool_result", "content": {"error_code": "unavailable"}}
    with pytest.raises(SearchError, match="failed"):
        read_results(
            {"provider_specific_fields": {"web_search_results": [failed]}}, days=7, limit=5, now=NOW
        )


def test_the_cheapest_newest_searching_model_comes_first() -> None:
    names = ["solar-pro4", "anthropic/claude-opus-5-6", SONNET, "anthropic/claude-haiku-4-5",
             "anthropic/claude-haiku-latest", HAIKU, "anthropic/claude-haiku-4-5-20251001"]  # fmt: skip
    ranked = searching_models(names)
    assert ranked[:2] == [HAIKU, "anthropic/claude-haiku-4-5"]
    assert ranked.index(SONNET) < ranked.index("anthropic/claude-opus-5-6")
    assert "solar-pro4" not in ranked


class Gateway:
    """The AI settings with one gateway whose replies are chosen by model."""

    def __init__(self, replies: dict[str, Any]) -> None:
        self.replies = replies
        self.bodies: list[dict[str, Any]] = []
        self.connected = True
        self.adapter = OpenAICompatibleAdapter(
            provider_id="litellm", api_key="sk-secret", base_url="https://gateway.example",
            http_client=httpx.AsyncClient(transport=httpx.MockTransport(self._answer)),
        )  # fmt: skip

    def _answer(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        self.bodies.append(body)
        reply = self.replies.get(body["model"], 404)
        if isinstance(reply, int):
            return httpx.Response(reply, text="sk-secret")
        return httpx.Response(200, json={"choices": [{"message": reply}]})

    def search_gateway(self) -> OpenAICompatibleAdapter | None:
        return self.adapter if self.connected else None

    async def gateway_model_names(self) -> list[str]:
        return ["solar-pro4", *self.replies]


def _claude() -> dict[str, Any]:
    """The recorded reply with pages that are new on any day the test runs."""
    message = copy.deepcopy(RECORDED["claude"])
    for page in message["provider_specific_fields"]["web_search_results"][0]["content"]:
        page["page_age"] = "1 days ago"
    return message


def _service(tmp_path: Path, gateway: Gateway, gdelt: httpx.Response | None = None) -> WebSearchService:
    transport = httpx.MockTransport(lambda _request: gdelt or httpx.Response(429))
    return WebSearchService(
        data_dir=tmp_path, http_client=httpx.AsyncClient(transport=transport), ai=gateway
    )


async def test_connecting_finds_a_model_that_really_searches(tmp_path: Path) -> None:
    gateway = Gateway({HAIKU: {"content": "뉴스를 찾을 수 없습니다."}, SONNET: _claude()})
    service = _service(tmp_path, gateway)
    assert not service.connected and gateway.bodies == []

    await service.connect("ai")
    status = await service.status()
    assert (status.active_provider, status.providers[0].model) == ("ai", SONNET)
    assert status.providers[0].recommended and status.providers[0].models == [HAIKU, SONNET]
    assert [body["model"] for body in gateway.bodies] == [HAIKU, SONNET]

    await service.search("삼성전자 반도체")
    sent = gateway.bodies[-1]
    assert "삼성전자 반도체" in sent["messages"][1]["content"] and sent["web_search_options"]
    assert "sk-secret" not in (tmp_path / "web_search.json").read_text()
    assert (await _service(tmp_path, gateway).status()).providers[0].model == SONNET


async def test_a_chosen_model_that_cannot_search_changes_nothing(tmp_path: Path) -> None:
    gateway = Gateway({HAIKU: _claude(), "solar-pro4": {"content": "모름"}})
    service = _service(tmp_path, gateway)
    await service.connect("ai")
    for model, message in (("solar-pro4", "without searching"), ("missing", "404")):
        with pytest.raises(SearchError, match=message) as caught:
            await service.connect("ai", model=model)
        assert "sk-secret" not in str(caught.value)
    assert (await service.status()).providers[0].model == HAIKU


async def test_without_a_gateway_the_ai_search_cannot_be_turned_on(tmp_path: Path) -> None:
    gateway = Gateway({HAIKU: _claude()})
    gateway.connected = False
    service = _service(tmp_path, gateway)
    with pytest.raises(ValueError, match="LiteLLM"):
        await service.connect("ai")
    assert not service.connected and not (await service.status()).providers[0].configured


async def test_an_earlier_provider_answers_when_the_active_one_fails(tmp_path: Path) -> None:
    gateway = Gateway({HAIKU: _claude()})
    article = {"url": "https://news.example/a", "title": "KOSPI up", "seendate": "20261224T011500Z"}
    service = _service(tmp_path, gateway, httpx.Response(200, json={"articles": [article]}))
    await service.connect("ai")
    gateway.replies[HAIKU] = 500
    # GDELT was never turned on, so nothing is sent to it.
    with pytest.raises(SearchError, match="did not search"):
        await service.search("KOSPI")

    gateway.replies[HAIKU] = _claude()
    await service.connect("gdelt")
    await service.connect("ai")
    assert [p.id for p in (await service.status()).providers if p.fallback] == ["gdelt"]
    gateway.replies[HAIKU] = 500
    assert [result.provider for result in await service.search("KOSPI")] == ["gdelt"]

    with pytest.raises(SearchError) as caught:
        await service.search("금리 인하")
    assert "AI 연결:" in caught.value.ko and "GDELT: 영어" in caught.value.ko
    await service.connect(None)
    assert not any(p.fallback for p in (await service.status()).providers)
