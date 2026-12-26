"""Provider adapters for Codex OAuth, OpenAI, Gemini, Anthropic, DeepSeek, GLM, and LiteLLM."""

from __future__ import annotations

import asyncio
import json
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any, ClassVar, Protocol, runtime_checkable

import httpx

from app.ai.codex_auth import (
    CODEX_CLIENT_ID,
    CODEX_REFRESH_URL,
    CodexAuthTokens,
    needs_proactive_refresh,
    persist_refreshed_tokens,
    read_codex_auth,
    validate_provider_url,
)
from app.ai.models import (
    DEFAULT_PROVIDER_BASE_URLS,
    AIProviderError,
    AIProviderId,
    ProviderModelInfo,
)
from app.workflow.completion import CompletionSender
from app.workflow.llm import is_selectable_chat_model

CODEX_CLIENT_VERSION = "0.171.0"
CODEX_ORIGINATOR = "signalloom"
ANTHROPIC_VERSION = "2023-06-01"

CURATED_PROVIDER_MODELS: dict[AIProviderId, tuple[tuple[str, str], ...]] = {
    "codex": (
        ("gpt-5.4", "GPT-5.4 (Codex)"),
        ("gpt-5.3-codex", "GPT-5.3 Codex"),
        ("gpt-5.1-codex-mini", "GPT-5.1 Codex Mini"),
    ),
    "openai": (
        ("gpt-4o", "GPT-4o"),
        ("gpt-4o-mini", "GPT-4o Mini"),
        ("o3-mini", "o3-mini"),
    ),
    "gemini": (
        ("gemini-2.5-pro", "Gemini 2.5 Pro"),
        ("gemini-2.5-flash", "Gemini 2.5 Flash"),
    ),
    "anthropic": (
        ("claude-sonnet-4-5", "Claude Sonnet 4.5"),
        ("claude-opus-4-1", "Claude Opus 4.1"),
        ("claude-haiku-4-5", "Claude Haiku 4.5"),
    ),
    "deepseek": (
        ("deepseek-chat", "DeepSeek Chat (V3)"),
        ("deepseek-reasoner", "DeepSeek Reasoner (R1)"),
    ),
    "glm": (
        ("glm-4.5", "GLM-4.5"),
        ("glm-4.5-air", "GLM-4.5 Air"),
        ("glm-4-plus", "GLM-4 Plus"),
    ),
    "ollama": (),
    "local_openai": (),
    "litellm": (),
}


def _model_info(provider: AIProviderId, model_id: str, label: str | None = None) -> ProviderModelInfo:
    cleaned = model_id.strip()
    return ProviderModelInfo(
        provider=provider,
        model=cleaned,
        ref=f"{provider}/{cleaned}",
        label=(label or cleaned).strip() or cleaned,
    )


def _merge_curated_and_live(
    provider: AIProviderId,
    live: list[ProviderModelInfo],
) -> list[ProviderModelInfo]:
    """Keep live models authoritative; preserve curated display labels when IDs overlap."""
    curated_labels = dict(CURATED_PROVIDER_MODELS.get(provider, ()))
    if not live:
        return [_model_info(provider, mid, lbl) for mid, lbl in CURATED_PROVIDER_MODELS.get(provider, ())]
    seen: set[str] = set()
    merged: list[ProviderModelInfo] = []
    for item in live:
        if item.model in seen:
            continue
        seen.add(item.model)
        nice_label = curated_labels.get(item.model, item.label)
        merged.append(_model_info(provider, item.model, nice_label))
    return merged


def _raise_http_status_error(provider: AIProviderId, status_code: int) -> None:
    if status_code in {401, 403}:
        raise AIProviderError(
            "provider_auth",
            f"{provider}: Authentication rejected (HTTP {status_code}). Check your API key or sign-in.",
            status_code=401,
        )
    if status_code == 429:
        raise AIProviderError(
            "provider_error",
            f"{provider}: Rate limited or quota exceeded (HTTP 429).",
            status_code=429,
        )
    if status_code == 404:
        raise AIProviderError(
            "provider_error",
            f"{provider}: Endpoint or model not found (HTTP 404). Check Base URL and model name.",
            status_code=502,
        )
    raise AIProviderError(
        "provider_error",
        f"{provider}: Provider request failed (HTTP {status_code}).",
        status_code=502,
    )


@runtime_checkable
class AIProviderAdapter(Protocol):
    """Uniform async provider adapter contract (never places orders)."""

    @property
    def provider_id(self) -> AIProviderId: ...

    async def list_models(self) -> list[ProviderModelInfo]: ...

    async def complete_text(
        self,
        *,
        model: str,
        system_prompt: str,
        user_prompt: str,
        json_mode: bool = False,
        max_tokens: int = 1024,
    ) -> str: ...

    async def close(self) -> None: ...


class OpenAICompatibleAdapter:
    """Adapter for OpenAI, DeepSeek, Zhipu GLM, and LiteLLM/OpenAI-compatible gateways."""

    def __init__(
        self,
        *,
        provider_id: AIProviderId,
        api_key: str,
        base_url: str | None = None,
        timeout_seconds: float = 20.0,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._provider_id: AIProviderId = provider_id
        self._api_key = api_key.strip()
        raw_url = (base_url or DEFAULT_PROVIDER_BASE_URLS[provider_id]).strip()
        if not raw_url:
            raise AIProviderError(
                "invalid_input",
                f"{provider_id}: Base URL is required.",
            )
        normalized = validate_provider_url(raw_url)
        # Ensure `/v1` or `/v4` path preservation while avoiding duplicate `/v1/v1`
        self._base_url = normalized
        self._owns_client = http_client is None
        self._client = http_client or httpx.AsyncClient(timeout=max(2.0, timeout_seconds))
        self._sender = CompletionSender(self._client)

    @property
    def provider_id(self) -> AIProviderId:
        return self._provider_id

    def _endpoint(self, suffix: str) -> str:
        # For LiteLLM / self-hosted servers lacking version prefix, append `/v1`
        if self._provider_id in {"litellm", "local_openai"} and not (
            self._base_url.endswith("/v1") or "/v1/" in self._base_url
        ):
            return f"{self._base_url}/v1{suffix}"
        return f"{self._base_url}{suffix}"

    def _headers(self) -> dict[str, str]:
        headers = {"content-type": "application/json"}
        if self._api_key:
            headers["authorization"] = f"Bearer {self._api_key}"
        return headers

    async def close(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    async def list_models(self) -> list[ProviderModelInfo]:
        try:
            resp = await self._client.get(self._endpoint("/models"), headers=self._headers())
        except httpx.TimeoutException as exc:
            raise AIProviderError("provider_error", f"{self._provider_id}: Model listing timed out.", status_code=504) from exc
        except httpx.HTTPError as exc:
            raise AIProviderError("provider_error", f"{self._provider_id}: Could not reach provider.", status_code=502) from exc

        if resp.status_code in {401, 403}:
            _raise_http_status_error(self._provider_id, resp.status_code)
        # Some OpenAI-compatible vendors (e.g. certain GLM endpoints) omit `/models` with 404/405
        if resp.status_code in {404, 405} and CURATED_PROVIDER_MODELS.get(self._provider_id):
            return _merge_curated_and_live(self._provider_id, [])
        if resp.status_code >= 400:
            _raise_http_status_error(self._provider_id, resp.status_code)

        try:
            payload: Any = resp.json()
        except ValueError:
            return _merge_curated_and_live(self._provider_id, [])

        raw_items = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(raw_items, list):
            return _merge_curated_and_live(self._provider_id, [])

        live: list[ProviderModelInfo] = []
        for item in raw_items:
            if not isinstance(item, dict):
                continue
            raw_id = item.get("id")
            if not isinstance(raw_id, str):
                continue
            mid = raw_id.strip()
            if not mid or not is_selectable_chat_model(mid):
                continue
            if self._provider_id == "openai" and not (
                mid.startswith(("gpt-", "o1", "o3", "o4", "chatgpt-"))
            ):
                continue
            live.append(_model_info(self._provider_id, mid, mid))
        live.sort(key=lambda m: m.model)
        return _merge_curated_and_live(self._provider_id, live)

    async def complete_text(
        self,
        *,
        model: str,
        system_prompt: str,
        user_prompt: str,
        json_mode: bool = False,
        max_tokens: int = 1024,
    ) -> str:
        body: dict[str, Any] = {
            "model": model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "max_tokens": max_tokens,
        }
        if json_mode:
            body["response_format"] = {"type": "json_object"}

        content = (await self.chat_message(body)).get("content")
        if isinstance(content, list):
            parts = [str(p.get("text", "")) for p in content if isinstance(p, dict) and p.get("type") == "text"]
            content = "".join(parts)
        if not isinstance(content, str) or not content.strip():
            raise AIProviderError("provider_error", f"{self._provider_id}: Empty completion response.", status_code=502)
        return content

    async def chat_message(
        self, body: dict[str, Any], *, timeout_seconds: float | None = None
    ) -> dict[str, Any]:
        """Send one chat completion and return the first message as the provider wrote it."""
        try:
            resp = await self._sender.post(
                self._endpoint("/chat/completions"),
                headers=self._headers(),
                body=body,
                timeout=httpx.USE_CLIENT_DEFAULT if timeout_seconds is None else timeout_seconds,
            )
        except httpx.TimeoutException as exc:
            raise AIProviderError("provider_error", f"{self._provider_id}: Request timed out.", status_code=504) from exc
        except httpx.HTTPError as exc:
            raise AIProviderError("provider_error", f"{self._provider_id}: Could not reach provider.", status_code=502) from exc

        if resp.status_code >= 400:
            _raise_http_status_error(self._provider_id, resp.status_code)

        try:
            data: Any = resp.json()
        except ValueError as exc:
            raise AIProviderError("provider_error", f"{self._provider_id}: Invalid JSON response.", status_code=502) from exc

        choices = data.get("choices") if isinstance(data, dict) else None
        if not isinstance(choices, list) or not choices:
            raise AIProviderError("provider_error", f"{self._provider_id}: Response missing choices.", status_code=502)
        message = choices[0].get("message") if isinstance(choices[0], dict) else None
        return message if isinstance(message, dict) else {}


class OllamaAdapter:
    """Adapter for Ollama local/homelab servers (`/api/tags` + OpenAI-compatible `/v1/chat/completions`)."""

    def __init__(
        self,
        *,
        base_url: str | None = None,
        api_key: str = "",
        timeout_seconds: float = 30.0,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        raw_url = (base_url or DEFAULT_PROVIDER_BASE_URLS["ollama"]).strip()
        if not raw_url:
            raise AIProviderError("invalid_input", "ollama: Base URL is required.")
        normalized = validate_provider_url(raw_url)
        if normalized.endswith("/v1"):
            normalized = normalized[:-3].rstrip("/")
        self._base_url = normalized
        self._api_key = api_key.strip()
        self._owns_client = http_client is None
        self._client = http_client or httpx.AsyncClient(timeout=max(5.0, timeout_seconds))

    @property
    def provider_id(self) -> AIProviderId:
        return "ollama"

    def _headers(self) -> dict[str, str]:
        headers = {"content-type": "application/json"}
        if self._api_key:
            headers["authorization"] = f"Bearer {self._api_key}"
        return headers

    async def close(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    async def list_models(self) -> list[ProviderModelInfo]:
        try:
            resp = await self._client.get(f"{self._base_url}/api/tags", headers=self._headers())
        except httpx.TimeoutException as exc:
            raise AIProviderError("provider_error", "ollama: Connection timed out.", status_code=504) from exc
        except httpx.HTTPError as exc:
            raise AIProviderError(
                "provider_error",
                "ollama: Could not reach Ollama server. Check URL and ensure Ollama is running.",
                status_code=502,
            ) from exc

        if resp.status_code in {401, 403}:
            _raise_http_status_error("ollama", resp.status_code)
        if resp.status_code >= 400:
            # Fallback to OpenAI-compatible `/v1/models`
            try:
                v1_resp = await self._client.get(f"{self._base_url}/v1/models", headers=self._headers())
            except httpx.HTTPError as exc:
                raise AIProviderError("provider_error", "ollama: Could not reach Ollama server.", status_code=502) from exc
            if v1_resp.status_code >= 400:
                _raise_http_status_error("ollama", v1_resp.status_code)
            try:
                v1_payload: Any = v1_resp.json()
            except ValueError:
                return []
            raw_v1 = v1_payload.get("data") if isinstance(v1_payload, dict) else None
            if not isinstance(raw_v1, list):
                return []
            found = [
                _model_info("ollama", str(item["id"]).strip(), str(item["id"]).strip())
                for item in raw_v1
                if isinstance(item, dict)
                and isinstance(item.get("id"), str)
                and is_selectable_chat_model(str(item["id"]))
            ]
            found.sort(key=lambda m: m.model)
            return found

        try:
            payload: Any = resp.json()
        except ValueError:
            return []

        raw_models = payload.get("models") if isinstance(payload, dict) else None
        if not isinstance(raw_models, list):
            return []

        models: list[ProviderModelInfo] = []
        seen: set[str] = set()
        for item in raw_models:
            if not isinstance(item, dict):
                continue
            raw_name = item.get("name") or item.get("model")
            if not isinstance(raw_name, str):
                continue
            mid = raw_name.strip()
            if not mid or mid in seen or not is_selectable_chat_model(mid):
                continue
            seen.add(mid)
            models.append(_model_info("ollama", mid, mid))
        models.sort(key=lambda m: m.model)
        return models

    async def complete_text(
        self,
        *,
        model: str,
        system_prompt: str,
        user_prompt: str,
        json_mode: bool = False,
        max_tokens: int = 1024,
    ) -> str:
        body: dict[str, Any] = {
            "model": model,
            "stream": False,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "options": {"temperature": 0, "num_predict": max_tokens},
        }
        if json_mode:
            body["format"] = "json"
        try:
            resp = await self._client.post(
                f"{self._base_url}/api/chat",
                headers=self._headers(),
                json=body,
            )
        except httpx.TimeoutException as exc:
            raise AIProviderError("provider_error", "ollama: Request timed out.", status_code=504) from exc
        except httpx.HTTPError as exc:
            raise AIProviderError("provider_error", "ollama: Could not reach Ollama server.", status_code=502) from exc

        if resp.status_code >= 400:
            _raise_http_status_error("ollama", resp.status_code)

        try:
            data: Any = resp.json()
        except ValueError as exc:
            raise AIProviderError("provider_error", "ollama: Invalid JSON response.", status_code=502) from exc

        msg = data.get("message") if isinstance(data, dict) else None
        content = msg.get("content") if isinstance(msg, dict) else None
        if not isinstance(content, str) or not content.strip():
            raise AIProviderError("provider_error", "ollama: Empty completion response.", status_code=502)
        return content


class GeminiAdapter:
    """Adapter for Google Gemini REST API (`generativelanguage.googleapis.com/v1beta`)."""

    def __init__(
        self,
        *,
        api_key: str,
        base_url: str | None = None,
        timeout_seconds: float = 20.0,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._api_key = api_key.strip()
        if not self._api_key:
            raise AIProviderError("invalid_input", "gemini: API key is required.")
        raw_url = (base_url or DEFAULT_PROVIDER_BASE_URLS["gemini"]).strip()
        normalized = validate_provider_url(raw_url)
        if not normalized.endswith("/v1beta") and not normalized.endswith("/v1"):
            normalized = f"{normalized}/v1beta"
        self._base_url = normalized
        self._owns_client = http_client is None
        self._client = http_client or httpx.AsyncClient(timeout=max(2.0, timeout_seconds))

    @property
    def provider_id(self) -> AIProviderId:
        return "gemini"

    def _headers(self) -> dict[str, str]:
        return {
            "content-type": "application/json",
            "x-goog-api-key": self._api_key,
        }

    async def close(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    async def list_models(self) -> list[ProviderModelInfo]:
        try:
            resp = await self._client.get(
                f"{self._base_url}/models",
                params={"pageSize": 100},
                headers=self._headers(),
            )
        except httpx.TimeoutException as exc:
            raise AIProviderError("provider_error", "gemini: Model listing timed out.", status_code=504) from exc
        except httpx.HTTPError as exc:
            raise AIProviderError("provider_error", "gemini: Could not reach provider.", status_code=502) from exc

        if resp.status_code >= 400:
            _raise_http_status_error("gemini", resp.status_code)

        try:
            payload: Any = resp.json()
        except ValueError:
            return _merge_curated_and_live("gemini", [])

        raw_models = payload.get("models") if isinstance(payload, dict) else None
        if not isinstance(raw_models, list):
            return _merge_curated_and_live("gemini", [])

        live: list[ProviderModelInfo] = []
        for item in raw_models:
            if not isinstance(item, dict):
                continue
            raw_name = item.get("name")
            if not isinstance(raw_name, str):
                continue
            mid = raw_name.removeprefix("models/").strip()
            if not mid.startswith("gemini-"):
                continue
            methods = item.get("supportedGenerationMethods")
            if isinstance(methods, list) and "generateContent" not in methods:
                continue
            if not is_selectable_chat_model(mid) or "image" in mid.lower():
                continue
            display = item.get("displayName")
            label = display if isinstance(display, str) and display.strip() else mid
            live.append(_model_info("gemini", mid, label))
        live.sort(key=lambda m: m.model, reverse=True)
        return _merge_curated_and_live("gemini", live)

    async def complete_text(
        self,
        *,
        model: str,
        system_prompt: str,
        user_prompt: str,
        json_mode: bool = False,
        max_tokens: int = 1024,
    ) -> str:
        gen_cfg: dict[str, Any] = {"maxOutputTokens": max_tokens, "temperature": 0}
        if json_mode:
            gen_cfg["responseMimeType"] = "application/json"
        body: dict[str, Any] = {
            "systemInstruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
            "generationConfig": gen_cfg,
        }
        try:
            resp = await self._client.post(
                f"{self._base_url}/models/{model}:generateContent",
                headers=self._headers(),
                json=body,
            )
        except httpx.TimeoutException as exc:
            raise AIProviderError("provider_error", "gemini: Request timed out.", status_code=504) from exc
        except httpx.HTTPError as exc:
            raise AIProviderError("provider_error", "gemini: Could not reach provider.", status_code=502) from exc

        if resp.status_code >= 400:
            _raise_http_status_error("gemini", resp.status_code)

        try:
            data: Any = resp.json()
        except ValueError as exc:
            raise AIProviderError("provider_error", "gemini: Invalid JSON response.", status_code=502) from exc

        candidates = data.get("candidates") if isinstance(data, dict) else None
        if not isinstance(candidates, list) or not candidates:
            raise AIProviderError("provider_error", "gemini: Response missing candidates.", status_code=502)
        content = candidates[0].get("content") if isinstance(candidates[0], dict) else None
        parts = content.get("parts") if isinstance(content, dict) else None
        if not isinstance(parts, list):
            raise AIProviderError("provider_error", "gemini: Response missing text parts.", status_code=502)
        text = "".join(str(p.get("text", "")) for p in parts if isinstance(p, dict))
        if not text.strip():
            raise AIProviderError("provider_error", "gemini: Empty completion response.", status_code=502)
        return text


class AnthropicAdapter:
    """Adapter for Anthropic Claude Messages API (`api.anthropic.com/v1`)."""

    def __init__(
        self,
        *,
        api_key: str,
        base_url: str | None = None,
        timeout_seconds: float = 20.0,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._api_key = api_key.strip()
        if not self._api_key:
            raise AIProviderError("invalid_input", "anthropic: API key is required.")
        raw_url = (base_url or DEFAULT_PROVIDER_BASE_URLS["anthropic"]).strip()
        normalized = validate_provider_url(raw_url)
        if not normalized.endswith("/v1"):
            normalized = f"{normalized}/v1"
        self._base_url = normalized
        self._owns_client = http_client is None
        self._client = http_client or httpx.AsyncClient(timeout=max(2.0, timeout_seconds))
        self._sender = CompletionSender(self._client)

    @property
    def provider_id(self) -> AIProviderId:
        return "anthropic"

    def _headers(self) -> dict[str, str]:
        return {
            "content-type": "application/json",
            "x-api-key": self._api_key,
            "anthropic-version": ANTHROPIC_VERSION,
        }

    async def close(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    async def list_models(self) -> list[ProviderModelInfo]:
        try:
            resp = await self._client.get(
                f"{self._base_url}/models",
                params={"limit": 100},
                headers=self._headers(),
            )
        except httpx.TimeoutException as exc:
            raise AIProviderError("provider_error", "anthropic: Model listing timed out.", status_code=504) from exc
        except httpx.HTTPError as exc:
            raise AIProviderError("provider_error", "anthropic: Could not reach provider.", status_code=502) from exc

        if resp.status_code >= 400:
            _raise_http_status_error("anthropic", resp.status_code)

        try:
            payload: Any = resp.json()
        except ValueError:
            return _merge_curated_and_live("anthropic", [])

        raw_items = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(raw_items, list):
            return _merge_curated_and_live("anthropic", [])

        live: list[ProviderModelInfo] = []
        for item in raw_items:
            if not isinstance(item, dict):
                continue
            mid = item.get("id")
            if not isinstance(mid, str) or not mid.strip():
                continue
            display = item.get("display_name")
            label = display if isinstance(display, str) and display.strip() else mid.strip()
            live.append(_model_info("anthropic", mid.strip(), label))
        return _merge_curated_and_live("anthropic", live)

    async def complete_text(
        self,
        *,
        model: str,
        system_prompt: str,
        user_prompt: str,
        json_mode: bool = False,
        max_tokens: int = 1024,
    ) -> str:
        effective_system = system_prompt
        if json_mode and "json" not in effective_system.lower():
            effective_system = f"{effective_system}\nRespond ONLY with a valid JSON object."
        body: dict[str, Any] = {
            "model": model,
            "max_tokens": max_tokens,
            "system": effective_system,
            "messages": [{"role": "user", "content": user_prompt}],
        }
        try:
            resp = await self._sender.post(
                f"{self._base_url}/messages", headers=self._headers(), body=body
            )
        except httpx.TimeoutException as exc:
            raise AIProviderError("provider_error", "anthropic: Request timed out.", status_code=504) from exc
        except httpx.HTTPError as exc:
            raise AIProviderError("provider_error", "anthropic: Could not reach provider.", status_code=502) from exc

        if resp.status_code >= 400:
            _raise_http_status_error("anthropic", resp.status_code)

        try:
            data: Any = resp.json()
        except ValueError as exc:
            raise AIProviderError("provider_error", "anthropic: Invalid JSON response.", status_code=502) from exc

        blocks = data.get("content") if isinstance(data, dict) else None
        if not isinstance(blocks, list):
            raise AIProviderError("provider_error", "anthropic: Response missing content blocks.", status_code=502)
        text = "".join(
            str(b.get("text", ""))
            for b in blocks
            if isinstance(b, dict) and b.get("type") == "text"
        )
        if not text.strip():
            raise AIProviderError("provider_error", "anthropic: Empty completion response.", status_code=502)
        return text


class CodexAdapter:
    """Adapter for OpenAI Codex (ChatGPT OAuth plan) Responses API (`chatgpt.com/backend-api/codex`)."""

    _refresh_locks: ClassVar[dict[str, asyncio.Lock]] = {}

    def __init__(
        self,
        *,
        token_path: Path,
        base_url: str | None = None,
        refresh_url: str | None = None,
        validate_path: Callable[[Path], Path] | None = None,
        timeout_seconds: float = 30.0,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._token_path = token_path
        self._validate_path = validate_path
        raw_base = (base_url or DEFAULT_PROVIDER_BASE_URLS["codex"]).strip()
        self._base_url = validate_provider_url(raw_base)
        raw_refresh = (
            refresh_url
            or os.environ.get("CODEX_REFRESH_TOKEN_URL_OVERRIDE", "").strip()
            or CODEX_REFRESH_URL
        )
        self._refresh_url = validate_provider_url(raw_refresh)
        self._owns_client = http_client is None
        self._client = http_client or httpx.AsyncClient(timeout=max(5.0, timeout_seconds))

    @property
    def provider_id(self) -> AIProviderId:
        return "codex"

    async def close(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    def _resolved_token_path(self) -> Path:
        if self._validate_path is not None:
            return self._validate_path(self._token_path)
        return self._token_path

    def _lock_for(self, path: Path) -> asyncio.Lock:
        key = str(path.resolve(strict=False))
        lock = self._refresh_locks.get(key)
        if lock is None:
            lock = asyncio.Lock()
            self._refresh_locks[key] = lock
        return lock

    async def _load_tokens(self, *, force_refresh: bool = False) -> CodexAuthTokens:
        path = self._resolved_token_path()
        tokens = read_codex_auth(path)
        if not force_refresh and not needs_proactive_refresh(tokens):
            return tokens
        if not tokens.refresh_token:
            return tokens

        async with self._lock_for(path):
            latest = read_codex_auth(path)
            if latest.refresh_token != tokens.refresh_token:
                return latest
            if not force_refresh and not needs_proactive_refresh(latest):
                return latest
            try:
                resp = await self._client.post(
                    self._refresh_url,
                    json={
                        "client_id": CODEX_CLIENT_ID,
                        "grant_type": "refresh_token",
                        "refresh_token": latest.refresh_token,
                    },
                )
            except httpx.HTTPError as exc:
                if not force_refresh:
                    return latest
                raise AIProviderError("provider_error", "codex: Token refresh request failed.", status_code=502) from exc

            if resp.status_code in {400, 401}:
                reread = read_codex_auth(path)
                if reread.refresh_token != latest.refresh_token:
                    return reread
                raise AIProviderError("provider_auth", "codex: Sign-in expired. Please sign in again.", status_code=401)
            if resp.status_code >= 400:
                if not force_refresh:
                    return latest
                raise AIProviderError("provider_error", f"codex: Token refresh failed (HTTP {resp.status_code}).", status_code=502)

            try:
                body: Any = resp.json()
            except ValueError as exc:
                raise AIProviderError("provider_error", "codex: Invalid refresh response.", status_code=502) from exc
            new_access = body.get("access_token") if isinstance(body, dict) else None
            if not isinstance(new_access, str) or not new_access.strip():
                raise AIProviderError("provider_error", "codex: Refresh omitted access token.", status_code=502)
            new_refresh = body.get("refresh_token") if isinstance(body, dict) else None
            new_id = body.get("id_token") if isinstance(body, dict) else None
            return persist_refreshed_tokens(
                path,
                spent_refresh_token=latest.refresh_token,
                new_access_token=new_access.strip(),
                new_refresh_token=new_refresh.strip() if isinstance(new_refresh, str) and new_refresh.strip() else None,
                new_id_token=new_id.strip() if isinstance(new_id, str) and new_id.strip() else None,
            )

    def _headers(self, tokens: CodexAuthTokens, *, accept_sse: bool = False) -> dict[str, str]:
        headers = {
            "authorization": f"Bearer {tokens.access_token}",
            "originator": CODEX_ORIGINATOR,
        }
        if tokens.account_id:
            headers["chatgpt-account-id"] = tokens.account_id
        if accept_sse:
            headers["content-type"] = "application/json"
            headers["accept"] = "text/event-stream"
        return headers

    async def list_models(self) -> list[ProviderModelInfo]:
        for attempt in range(2):
            tokens = await self._load_tokens(force_refresh=(attempt == 1))
            try:
                resp = await self._client.get(
                    f"{self._base_url}/models",
                    params={"client_version": CODEX_CLIENT_VERSION},
                    headers=self._headers(tokens),
                )
            except httpx.TimeoutException as exc:
                raise AIProviderError("provider_error", "codex: Model listing timed out.", status_code=504) from exc
            except httpx.HTTPError as exc:
                raise AIProviderError("provider_error", "codex: Could not reach Codex backend.", status_code=502) from exc

            if resp.status_code == 401 and attempt == 0:
                continue
            if resp.status_code >= 400:
                _raise_http_status_error("codex", resp.status_code)

            try:
                payload: Any = resp.json()
            except ValueError:
                return _merge_curated_and_live("codex", [])
            raw_models = payload.get("models") if isinstance(payload, dict) else None
            if not isinstance(raw_models, list):
                return _merge_curated_and_live("codex", [])
            sortable: list[tuple[int, ProviderModelInfo]] = []
            for item in raw_models:
                if not isinstance(item, dict):
                    continue
                visibility = item.get("visibility")
                if visibility is not None and visibility != "list":
                    continue
                slug = item.get("slug")
                if not isinstance(slug, str) or not slug.strip():
                    continue
                display = item.get("display_name")
                label = display.strip() if isinstance(display, str) and display.strip() else slug.strip()
                prio_raw = item.get("priority", 999)
                prio = int(prio_raw) if isinstance(prio_raw, (int, float)) else 999
                sortable.append((prio, _model_info("codex", slug.strip(), label)))
            sortable.sort(key=lambda pair: (pair[0], pair[1].model))
            return _merge_curated_and_live("codex", [m for _, m in sortable])
        raise AIProviderError("provider_auth", "codex: Sign-in rejected after token refresh.", status_code=401)

    async def complete_text(
        self,
        *,
        model: str,
        system_prompt: str,
        user_prompt: str,
        json_mode: bool = False,
        max_tokens: int = 1024,
    ) -> str:
        _ = max_tokens  # Codex backend rejects max_output_tokens
        effective_system = system_prompt
        if json_mode and "json" not in effective_system.lower():
            effective_system = f"{effective_system}\nRespond ONLY with a valid JSON object."
        payload: dict[str, Any] = {
            "model": model,
            "stream": True,
            "instructions": effective_system,
            "input": [
                {
                    "type": "message",
                    "role": "user",
                    "content": [{"type": "input_text", "text": user_prompt}],
                }
            ],
            "tool_choice": "none",
            "parallel_tool_calls": False,
            "store": False,
            "include": [],
        }

        for attempt in range(2):
            tokens = await self._load_tokens(force_refresh=(attempt == 1))
            try:
                async with self._client.stream(
                    "POST",
                    f"{self._base_url}/responses",
                    headers=self._headers(tokens, accept_sse=True),
                    json=payload,
                ) as resp:
                    if resp.status_code == 401 and attempt == 0:
                        continue
                    if resp.status_code >= 400:
                        _raise_http_status_error("codex", resp.status_code)
                    return await _parse_codex_sse_stream(resp)
            except httpx.TimeoutException as exc:
                raise AIProviderError("provider_error", "codex: Request timed out.", status_code=504) from exc
            except httpx.HTTPError as exc:
                raise AIProviderError("provider_error", "codex: Could not reach Codex backend.", status_code=502) from exc

        raise AIProviderError("provider_auth", "codex: Sign-in rejected after token refresh.", status_code=401)


async def _parse_codex_sse_stream(resp: httpx.Response) -> str:
    chunks: list[str] = []
    completed = False
    event_name: str | None = None
    data_lines: list[str] = []

    def flush_block() -> bool:
        nonlocal completed, event_name, data_lines
        if not data_lines:
            event_name = None
            return False
        raw_data = "\n".join(data_lines).strip()
        cur_event = event_name
        event_name = None
        data_lines = []
        if not raw_data or raw_data == "[DONE]":
            return False
        try:
            ev: Any = json.loads(raw_data)
        except ValueError as exc:
            raise AIProviderError("provider_error", "codex: Malformed SSE event.", status_code=502) from exc
        if not isinstance(ev, dict):
            return False
        ev_type = ev.get("type") or cur_event
        if ev_type == "response.output_text.delta":
            delta = ev.get("delta")
            if isinstance(delta, str):
                chunks.append(delta)
        elif ev_type == "response.completed":
            completed = True
            return True
        elif ev_type == "response.incomplete":
            details = ev.get("response", {}).get("incomplete_details", {}) if isinstance(ev.get("response"), dict) else {}
            if isinstance(details, dict) and details.get("reason") == "content_filter":
                raise AIProviderError("provider_error", "codex: Response blocked by content filter.", status_code=502)
            completed = True
            return True
        elif ev_type in {"response.failed", "error"}:
            raise AIProviderError("provider_error", "codex: Response failed on backend.", status_code=502)
        return False

    async for line in resp.aiter_lines():
        if line == "":
            if flush_block():
                break
            continue
        if line.startswith(":"):
            continue
        if line.startswith("event:"):
            event_name = line[6:].strip()
        elif line.startswith("data:"):
            data_lines.append(line[5:].lstrip())
    if not completed:
        flush_block()

    result = "".join(chunks).strip()
    if not completed or not result:
        raise AIProviderError("provider_error", "codex: Stream closed before returning a result.", status_code=502)
    return result
