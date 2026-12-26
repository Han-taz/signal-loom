"""OpenAI/LiteLLM-compatible LLM client for AI research workflow nodes (B.1, G.6)."""

from __future__ import annotations

import json
import time
from decimal import Decimal, InvalidOperation
from typing import Any, Protocol, runtime_checkable

import httpx
from pydantic import BaseModel, ConfigDict, Field

from app.domain.models import Symbol
from app.market.symbols import SymbolSearchItem, parse_ai_symbol_candidates
from app.workflow.completion import CompletionSender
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

    async def list_models(self, *, refresh: bool = False) -> list[str]: ...

    async def close(self) -> None: ...


@runtime_checkable
class SymbolNLResolver(Protocol):
    """Optional read-only capability to map natural-language queries to stock symbols."""

    async def resolve_symbols(
        self,
        *,
        query: str,
        limit: int = 5,
    ) -> list[SymbolSearchItem]: ...


_NON_CHAT_MODEL_MARKERS: tuple[str, ...] = (
    "embedding",
    "embed",
    "rerank",
    "router",
    "whisper",
    "tts",
    "dall-e",
    "moderation",
)


def is_selectable_chat_model(model_id: str, *, default_model: str = "") -> bool:
    """Return True if a proxy model id is suitable for chat-based AI signal evaluation."""
    cleaned = model_id.strip()
    if not cleaned:
        return False
    if default_model and cleaned == default_model:
        return True
    lowered = cleaned.lower()
    return not any(marker in lowered for marker in _NON_CHAT_MODEL_MARKERS)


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
        self._sender = CompletionSender(self._client)
        self._models_cache: list[str] | None = None
        self._models_cache_at: float = 0.0
        self._models_cache_ttl_seconds: float = 60.0

    @property
    def default_model(self) -> str:
        return self._default_model

    async def close(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    async def list_models(self, *, refresh: bool = False) -> list[str]:
        """Discover available chat models from `/v1/models` with a short TTL cache."""
        now = time.monotonic()
        if (
            not refresh
            and self._models_cache is not None
            and (now - self._models_cache_at) < self._models_cache_ttl_seconds
        ):
            return list(self._models_cache)

        headers: dict[str, str] = {}
        if self._api_key:
            headers["authorization"] = f"Bearer {self._api_key}"

        try:
            resp = await self._client.get(f"{self._base_url}/v1/models", headers=headers)
            resp.raise_for_status()
            payload: Any = resp.json()
        except (httpx.HTTPError, ValueError):
            if self._models_cache is not None:
                return list(self._models_cache)
            return [self._default_model] if self._default_model else []

        raw_items = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(raw_items, list):
            return [self._default_model] if self._default_model else []

        seen: set[str] = set()
        others: list[str] = []
        has_default = False
        for item in raw_items:
            if not isinstance(item, dict):
                continue
            raw_id = item.get("id")
            if not isinstance(raw_id, str):
                continue
            model_id = raw_id.strip()
            if not model_id or model_id in seen:
                continue
            if not is_selectable_chat_model(model_id, default_model=self._default_model):
                continue
            seen.add(model_id)
            if model_id == self._default_model:
                has_default = True
            else:
                others.append(model_id)

        others.sort()
        ordered: list[str] = []
        if has_default or self._default_model:
            ordered.append(self._default_model)
        ordered.extend(others)
        self._models_cache = ordered
        self._models_cache_at = now
        return list(ordered)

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

        resp = await self._sender.post(
            f"{self._base_url}/v1/chat/completions",
            headers=headers,
            body={
                "model": active_model,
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

    async def resolve_symbols(
        self,
        *,
        query: str,
        limit: int = 5,
    ) -> list[SymbolSearchItem]:
        """Resolve a natural-language stock query into strictly validated SymbolSearchItems."""
        cleaned = query.strip()
        if not cleaned:
            return []
        bounded = max(1, min(limit, 8))
        system_msg = (
            "You are a Korean & US stock ticker lookup assistant. "
            "Given a user query (company name, product, theme, or natural-language description), "
            f"return up to {bounded} real publicly traded stocks or ETFs on KRX, NASDAQ, NYSE, or AMEX. "
            "Respond ONLY with strict JSON: "
            '{"items":[{"exchange":"KRX"|"NASDAQ"|"NYSE"|"AMEX","ticker":"005930 or AAPL",'
            '"name_ko":"한국어 종목명","name_en":"English Name","sector_ko":"업종",'
            '"asset_type":"stock"|"etf","reason":"짧은 매칭 이유(30자 이내)"}]}. '
            "KRX tickers MUST be exact 6-digit codes. Never invent uncertain tickers."
        )
        headers: dict[str, str] = {"content-type": "application/json"}
        if self._api_key:
            headers["authorization"] = f"Bearer {self._api_key}"

        try:
            resp = await self._sender.post(
                f"{self._base_url}/v1/chat/completions",
                headers=headers,
                body={
                    "model": self._default_model,
                    "response_format": {"type": "json_object"},
                    "messages": [
                        {"role": "system", "content": system_msg},
                        {"role": "user", "content": cleaned},
                    ],
                },
                timeout=8.0,
            )
            resp.raise_for_status()
            data: Any = resp.json()
        except (httpx.HTTPError, ValueError):
            return []

        choices = data.get("choices") if isinstance(data, dict) else None
        if not isinstance(choices, list) or not choices:
            return []
        message = choices[0].get("message") if isinstance(choices[0], dict) else None
        content = message.get("content") if isinstance(message, dict) else None
        if not isinstance(content, str) or not content.strip():
            return []
        return parse_ai_symbol_candidates(content, limit=bounded)
