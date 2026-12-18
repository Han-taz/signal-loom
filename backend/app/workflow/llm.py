"""OpenAI/LiteLLM-compatible LLM client for AI research workflow nodes (B.1, G.6)."""

from __future__ import annotations

import json
from decimal import Decimal, InvalidOperation
from typing import Any, Protocol, runtime_checkable

import httpx
from pydantic import BaseModel, ConfigDict, Field

from app.domain.models import Symbol
from app.workflow.models import SignalDirection


class LLMDecision(BaseModel):
    """Strict typed decision returned by an LLM signal evaluation."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    direction: SignalDirection
    confidence: Decimal = Field(ge=Decimal("0"), le=Decimal("1"))
    rationale: str = Field(default="", max_length=400)


@runtime_checkable
class LLMClient(Protocol):
    """Narrow async protocol for AI research signal evaluation (never places orders)."""

    async def evaluate_signal(
        self,
        *,
        symbol: Symbol,
        prompt: str,
        market_summary: dict[str, str],
        model: str | None = None,
    ) -> LLMDecision: ...

    async def close(self) -> None: ...


def _strip_code_fence(raw: str) -> str:
    text = raw.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        return "\n".join(lines).strip()
    return text


def parse_llm_decision(raw_content: str) -> LLMDecision:
    """Strictly parse JSON content into LLMDecision; raises ValueError on invalid output."""
    cleaned = _strip_code_fence(raw_content)
    payload: Any = json.loads(cleaned)
    if not isinstance(payload, dict):
        raise ValueError("LLM response JSON must be an object.")
    raw_dir = str(payload.get("direction", "")).strip().lower()
    direction = SignalDirection(raw_dir)
    try:
        confidence = Decimal(str(payload.get("confidence", "0")))
    except InvalidOperation as exc:
        raise ValueError("Invalid confidence decimal in LLM response.") from exc
    rationale = str(payload.get("rationale", "")).strip()[:400]
    return LLMDecision(direction=direction, confidence=confidence, rationale=rationale)


class OpenAICompatibleLLMClient:
    """Minimal async client targeting OpenAI/LiteLLM `/v1/chat/completions` endpoints."""

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str = "",
        default_model: str = "gpt-4o-mini",
        timeout_seconds: float = 15.0,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        cleaned = base_url.strip().rstrip("/")
        if cleaned.endswith("/v1"):
            cleaned = cleaned[:-3]
        self._base_url = cleaned
        self._api_key = api_key.strip()
        self._default_model = default_model.strip() or "gpt-4o-mini"
        self._owns_client = http_client is None
        self._client = http_client or httpx.AsyncClient(timeout=max(1.0, timeout_seconds))

    async def close(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    async def evaluate_signal(
        self,
        *,
        symbol: Symbol,
        prompt: str,
        market_summary: dict[str, str],
        model: str | None = None,
    ) -> LLMDecision:
        active_model = (model or "").strip() or self._default_model
        system_msg = (
            "You are a disciplined quantitative equity research assistant. "
            "Respond ONLY with a strict JSON object with keys: "
            '{"direction": "bullish"|"bearish"|"neutral", "confidence": "0.00".."1.00", '
            '"rationale": "short explanation under 160 chars"}. '
            "When uncertain, always choose neutral."
        )
        user_payload = json.dumps(
            {
                "symbol": symbol.canonical,
                "instructions": prompt,
                "market_context": market_summary,
            },
            ensure_ascii=False,
        )
        headers: dict[str, str] = {"content-type": "application/json"}
        if self._api_key:
            headers["authorization"] = f"Bearer {self._api_key}"

        resp = await self._client.post(
            f"{self._base_url}/v1/chat/completions",
            headers=headers,
            json={
                "model": active_model,
                "temperature": 0,
                "response_format": {"type": "json_object"},
                "messages": [
                    {"role": "system", "content": system_msg},
                    {"role": "user", "content": user_payload},
                ],
            },
        )
        resp.raise_for_status()
        data: Any = resp.json()
        choices = data.get("choices") if isinstance(data, dict) else None
        if not isinstance(choices, list) or not choices:
            raise ValueError("LLM response missing choices.")
        message = choices[0].get("message") if isinstance(choices[0], dict) else None
        content = message.get("content") if isinstance(message, dict) else None
        if not isinstance(content, str) or not content.strip():
            raise ValueError("LLM response missing text content.")
        return parse_llm_decision(content)
