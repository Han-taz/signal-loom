"""Models that refuse `temperature` still answer, and a silent model is not called missing."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from app.ai.adapters import AnthropicAdapter, OpenAICompatibleAdapter
from app.ai.models import AIProviderError

REFUSAL = {"error": {"message": "claude-x does not support temperature=0.0. Only temperature=1 is supported."}}


def _client(sent: list[dict[str, Any]], *, refuses: bool, body: dict[str, Any]) -> httpx.AsyncClient:
    def answer(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content))
        if refuses and "temperature" in sent[-1]:
            return httpx.Response(400, json=REFUSAL)
        return httpx.Response(200, json=body)

    return httpx.AsyncClient(transport=httpx.MockTransport(answer))


OPENAI_BODY = {"choices": [{"message": {"content": "{}"}}]}
ANTHROPIC_BODY = {"content": [{"type": "text", "text": "{}"}]}


@pytest.mark.parametrize("kind", ["gateway", "anthropic"])
async def test_a_model_that_refuses_temperature_is_asked_again_once(kind: str) -> None:
    sent: list[dict[str, Any]] = []
    if kind == "gateway":
        client = _client(sent, refuses=True, body=OPENAI_BODY)
        adapter: Any = OpenAICompatibleAdapter(
            provider_id="litellm", base_url="https://gw.example", api_key="k", http_client=client
        )
    else:
        client = _client(sent, refuses=True, body=ANTHROPIC_BODY)
        adapter = AnthropicAdapter(api_key="k", http_client=client)
    async with client:
        for _ in range(2):
            assert await adapter.complete_text(model="m", system_prompt="s", user_prompt="u") == "{}"
    assert ["temperature" in body for body in sent] == [True, False, False]


async def test_other_models_keep_temperature_zero_and_other_errors_are_not_retried() -> None:
    sent: list[dict[str, Any]] = []
    async with _client(sent, refuses=False, body=OPENAI_BODY) as client:
        adapter = OpenAICompatibleAdapter(
            provider_id="litellm", base_url="https://gw.example", api_key="k", http_client=client
        )
        await adapter.complete_text(model="m", system_prompt="s", user_prompt="u")
    assert [body["temperature"] for body in sent] == [0]

    calls = 0

    def bad(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(400, json={"error": {"message": "context too long"}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(bad)) as client:
        adapter = OpenAICompatibleAdapter(
            provider_id="litellm", base_url="https://gw.example", api_key="k", http_client=client
        )
        with pytest.raises(AIProviderError):
            await adapter.complete_text(model="m", system_prompt="s", user_prompt="u")
    assert calls == 1
