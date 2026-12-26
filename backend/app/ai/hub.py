"""Multi-provider AI credential store, live connection tester, and unified LLM router."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
import uuid
from pathlib import Path
from typing import Any

import httpx
from pydantic import BaseModel, ConfigDict

from app.ai.adapters import (
    AIProviderAdapter,
    AnthropicAdapter,
    CodexAdapter,
    GeminiAdapter,
    OllamaAdapter,
    OpenAICompatibleAdapter,
)
from app.ai.codex_auth import (
    CodexDeviceLoginManager,
    check_token_path_in_home,
    default_codex_cli_token_path,
    summarize_codex_signin,
    validate_provider_url,
)
from app.ai.models import (
    ALL_PROVIDER_IDS,
    DEFAULT_PROVIDER_BASE_URLS,
    PROVIDER_AUTH_KINDS,
    PROVIDER_LABELS,
    AIProviderError,
    AIProviderId,
    AIProvidersOverview,
    AISettingsPatch,
    AISettingsPublic,
    ConfiguredVia,
    ProviderConnectionTestResult,
    ProviderCredentialsPatch,
    ProviderModelInfo,
    ProviderStatusPublic,
)
from app.domain.models import Symbol
from app.market.symbols import SymbolSearchItem, parse_ai_symbol_candidates
from app.workflow.llm import LLMDecision, parse_llm_decision

logger = logging.getLogger(__name__)


class _StoredProviderEntry(BaseModel):
    model_config = ConfigDict(extra="ignore")

    api_key: str | None = None
    token_path: str | None = None
    base_url: str | None = None


class _StoredHubFile(BaseModel):
    model_config = ConfigDict(extra="ignore")

    default_model: str | None = None
    providers: dict[str, _StoredProviderEntry] = {}


def atomic_write_0600(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.parent / f".{path.name}.{os.getpid()}.{uuid.uuid4().hex}.tmp"
    encoded = (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        os.write(fd, encoded)
    except Exception:
        os.close(fd)
        tmp.unlink(missing_ok=True)
        raise
    else:
        os.close(fd)
    try:
        os.replace(tmp, path)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise


def parse_model_ref(raw: str | None) -> tuple[AIProviderId | None, str]:
    """Parse `provider/model` or bare `model` string."""
    cleaned = (raw or "").strip()
    if not cleaned:
        return (None, "")
    if "/" in cleaned:
        prefix, rest = cleaned.split("/", 1)
        if prefix in ALL_PROVIDER_IDS and rest.strip():
            # Narrow literal check
            for pid in ALL_PROVIDER_IDS:
                if pid == prefix:
                    return (pid, rest.strip())
    return (None, cleaned)


class MultiProviderLLMHub:
    """Manages multi-provider AI auth, pre-save tests, and implements `LLMClient` + `SymbolNLResolver`."""

    def __init__(
        self,
        *,
        data_dir: Path,
        env_litellm_base_url: str = "",
        env_litellm_api_key: str = "",
        env_default_model: str = "gpt-4o-mini",
        timeout_seconds: float = 20.0,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._data_dir = data_dir
        self._creds_file = data_dir / "ai_providers.json"
        self._codex_signin_file = data_dir / "codex-auth.json"
        self._env_litellm_base_url = env_litellm_base_url.strip()
        self._env_litellm_api_key = env_litellm_api_key.strip()
        self._env_default_model = env_default_model.strip() or "gpt-4o-mini"
        self._timeout_seconds = max(2.0, timeout_seconds)
        self._shared_http_client = http_client

        self._state: _StoredHubFile = self._load_state()
        self._adapters: dict[AIProviderId, AIProviderAdapter] = {}
        self._models_cache: dict[AIProviderId, tuple[float, list[ProviderModelInfo], str | None]] = {}
        self._cache_ttl_seconds = 60.0
        self.codex_device = CodexDeviceLoginManager(
            signin_file=self._codex_signin_file,
            on_signin_changed=self._on_codex_signin_changed,
            http_client=http_client,
        )
        self._rebuild_all_adapters()

    @property
    def default_model(self) -> str:
        if self._state.default_model:
            return self._state.default_model
        if "litellm" in self._adapters and self._env_default_model:
            return f"litellm/{self._env_default_model}"
        for pid in ALL_PROVIDER_IDS:
            if pid in self._adapters:
                cached = self._models_cache.get(pid)
                if cached and cached[1]:
                    return cached[1][0].ref
        return self._env_default_model

    def has_any_provider(self) -> bool:
        return bool(self._adapters)

    def _load_state(self) -> _StoredHubFile:
        if not self._creds_file.is_file():
            return _StoredHubFile()
        try:
            raw: Any = json.loads(self._creds_file.read_text(encoding="utf-8"))
            return _StoredHubFile.model_validate(raw)
        except Exception:
            return _StoredHubFile()

    def _save_state(self, next_state: _StoredHubFile) -> None:
        atomic_write_0600(self._creds_file, next_state.model_dump(mode="json"))
        self._state = next_state

    def _on_codex_signin_changed(self) -> None:
        self._models_cache.pop("codex", None)
        self._rebuild_provider("codex")

    def _entry_for(self, pid: AIProviderId) -> _StoredProviderEntry:
        return self._state.providers.get(pid, _StoredProviderEntry())

    def _configured_via(self, pid: AIProviderId) -> ConfiguredVia | None:
        entry = self._entry_for(pid)
        if pid == "codex":
            if summarize_codex_signin(self._codex_signin_file) is not None:
                return "oauth"
            if entry.token_path:
                return "token_path"
            return None
        if pid in {"ollama", "local_openai"}:
            return "stored" if entry.base_url else None
        if pid == "litellm":
            if entry.api_key or entry.base_url:
                return "stored"
            if self._env_litellm_base_url:
                return "env"
            return None
        if entry.api_key:
            return "stored"
        return None

    def _build_adapter(
        self,
        pid: AIProviderId,
        *,
        api_key: str | None = None,
        token_path: str | None = None,
        base_url: str | None = None,
        use_env_fallback: bool = True,
    ) -> AIProviderAdapter | None:
        if pid == "codex":
            if token_path:
                resolved = check_token_path_in_home(token_path)
                return CodexAdapter(
                    token_path=resolved,
                    base_url=base_url,
                    validate_path=lambda p: check_token_path_in_home(str(p)),
                    timeout_seconds=self._timeout_seconds,
                    http_client=self._shared_http_client,
                )
            if summarize_codex_signin(self._codex_signin_file) is not None:
                return CodexAdapter(
                    token_path=self._codex_signin_file,
                    base_url=base_url,
                    timeout_seconds=self._timeout_seconds,
                    http_client=self._shared_http_client,
                )
            return None

        if pid == "ollama":
            eff_base = (base_url or "").strip()
            if not eff_base:
                return None
            return OllamaAdapter(
                base_url=eff_base,
                api_key=(api_key or "").strip(),
                timeout_seconds=self._timeout_seconds,
                http_client=self._shared_http_client,
            )

        if pid == "local_openai":
            eff_base = (base_url or "").strip()
            if not eff_base:
                return None
            return OpenAICompatibleAdapter(
                provider_id="local_openai",
                api_key=(api_key or "").strip(),
                base_url=eff_base,
                timeout_seconds=self._timeout_seconds,
                http_client=self._shared_http_client,
            )

        if pid == "litellm":
            eff_base = (base_url or "").strip() or (self._env_litellm_base_url if use_env_fallback else "")
            eff_key = (api_key or "").strip() or (
                self._env_litellm_api_key if (use_env_fallback and not base_url) else ""
            )
            if not eff_base:
                return None
            return OpenAICompatibleAdapter(
                provider_id="litellm",
                api_key=eff_key,
                base_url=eff_base,
                timeout_seconds=self._timeout_seconds,
                http_client=self._shared_http_client,
            )

        eff_key = (api_key or "").strip()
        if not eff_key:
            return None
        if pid == "gemini":
            return GeminiAdapter(
                api_key=eff_key,
                base_url=base_url,
                timeout_seconds=self._timeout_seconds,
                http_client=self._shared_http_client,
            )
        if pid == "anthropic":
            return AnthropicAdapter(
                api_key=eff_key,
                base_url=base_url,
                timeout_seconds=self._timeout_seconds,
                http_client=self._shared_http_client,
            )
        return OpenAICompatibleAdapter(
            provider_id=pid,
            api_key=eff_key,
            base_url=base_url,
            timeout_seconds=self._timeout_seconds,
            http_client=self._shared_http_client,
        )

    def _rebuild_provider(self, pid: AIProviderId) -> None:
        entry = self._entry_for(pid)
        try:
            adapter = self._build_adapter(
                pid,
                api_key=entry.api_key,
                token_path=entry.token_path if summarize_codex_signin(self._codex_signin_file) is None else None,
                base_url=entry.base_url,
                use_env_fallback=True,
            )
        except AIProviderError:
            adapter = None
        if adapter is None:
            self._adapters.pop(pid, None)
        else:
            self._adapters[pid] = adapter

    def _rebuild_all_adapters(self) -> None:
        for pid in ALL_PROVIDER_IDS:
            self._rebuild_provider(pid)

    async def close(self) -> None:
        await self.codex_device.close()
        for adapter in list(self._adapters.values()):
            await adapter.close()
        self._adapters.clear()

    def update_credentials(self, pid: AIProviderId, patch: ProviderCredentialsPatch) -> None:
        """Persist write-only provider credentials with anti-exfiltration URL/key checks."""
        current_entry = self._entry_for(pid)
        next_providers = dict(self._state.providers)

        if pid == "codex":
            next_token_path = current_entry.token_path
            if patch.token_path is not None:
                cleaned = patch.token_path.strip()
                next_token_path = None if not cleaned else str(check_token_path_in_home(cleaned))
            next_base = current_entry.base_url
            if patch.base_url is not None:
                cleaned_url = patch.base_url.strip()
                next_base = validate_provider_url(cleaned_url) if cleaned_url else None
            next_providers[pid] = _StoredProviderEntry(token_path=next_token_path, base_url=next_base)
        elif pid in {"ollama", "local_openai"}:
            next_base = current_entry.base_url
            next_key = current_entry.api_key
            changing_base = False
            if patch.base_url is not None:
                cleaned_url = patch.base_url.strip()
                candidate_base = validate_provider_url(cleaned_url) if cleaned_url else None
                if candidate_base != current_entry.base_url:
                    changing_base = True
                    next_base = candidate_base
            if changing_base and next_base is not None and current_entry.api_key and patch.api_key is None:
                raise AIProviderError(
                    "invalid_input",
                    "Changing Base URL while an auth token is stored requires re-entering or clearing the token.",
                    status_code=422,
                )
            if patch.api_key is not None:
                cleaned_key = patch.api_key.strip()
                next_key = cleaned_key or None
            if next_base is None:
                next_key = None
            next_providers[pid] = _StoredProviderEntry(api_key=next_key, base_url=next_base)
        else:
            next_key = current_entry.api_key
            next_base = current_entry.base_url
            changing_base = False
            if patch.base_url is not None:
                cleaned_url = patch.base_url.strip()
                candidate_base = validate_provider_url(cleaned_url) if cleaned_url else None
                default_url = DEFAULT_PROVIDER_BASE_URLS[pid]
                if candidate_base == default_url:
                    candidate_base = None
                if candidate_base != current_entry.base_url:
                    changing_base = True
                    next_base = candidate_base

            # Sunlight security invariant: never redirect an already-stored key to a different host
            if changing_base and current_entry.api_key and (patch.api_key is None or not patch.api_key.strip()):
                raise AIProviderError(
                    "invalid_input",
                    "Changing Base URL requires re-entering the API key in the same request.",
                    status_code=422,
                )

            if patch.api_key is not None:
                cleaned_key = patch.api_key.strip()
                if not cleaned_key:
                    next_key = None
                    if pid == "litellm" and patch.base_url is None:
                        next_base = None
                else:
                    next_key = cleaned_key

            if pid == "litellm" and next_key and not (next_base or self._env_litellm_base_url):
                raise AIProviderError(
                    "invalid_input",
                    "LiteLLM requires a Base URL alongside the API key.",
                    status_code=422,
                )

            next_providers[pid] = _StoredProviderEntry(api_key=next_key, base_url=next_base)

        self._save_state(
            _StoredHubFile(default_model=self._state.default_model, providers=next_providers)
        )
        self._models_cache.pop(pid, None)
        self._rebuild_provider(pid)

    def update_settings(self, patch: AISettingsPatch) -> AISettingsPublic:
        cleaned = (patch.default_model or "").strip() or None
        if cleaned is not None:
            pid, model_name = parse_model_ref(cleaned)
            if pid is None or not model_name:
                raise AIProviderError(
                    "invalid_input",
                    "default_model must be formatted as '<provider>/<model>'.",
                    status_code=422,
                )
            if pid not in self._adapters:
                raise AIProviderError(
                    "model_not_configured",
                    f"Provider '{pid}' is not configured yet.",
                    status_code=409,
                )
        self._save_state(_StoredHubFile(default_model=cleaned, providers=self._state.providers))
        return AISettingsPublic(default_model=self._state.default_model)

    async def _list_provider_models(
        self,
        pid: AIProviderId,
        *,
        refresh: bool = False,
    ) -> tuple[list[ProviderModelInfo], str | None]:
        adapter = self._adapters.get(pid)
        if adapter is None:
            return ([], None)
        now = time.monotonic()
        cached = self._models_cache.get(pid)
        if not refresh and cached is not None and (now - cached[0]) < self._cache_ttl_seconds:
            return (list(cached[1]), cached[2])
        try:
            models = await asyncio.wait_for(adapter.list_models(), timeout=8.0)
            self._models_cache[pid] = (now, models, None)
            return (list(models), None)
        except TimeoutError:
            err = "Model listing timed out."
            self._models_cache[pid] = (now, [], err)
            return ([], err)
        except AIProviderError as exc:
            self._models_cache[pid] = (now, [], exc.message)
            return ([], exc.message)
        except Exception:
            err = "Failed to fetch model list."
            self._models_cache[pid] = (now, [], err)
            return ([], err)

    def search_gateway(self) -> OpenAICompatibleAdapter | None:
        """The connected gateway that can search the web, if any."""
        adapter = self._adapters.get("litellm")
        return adapter if isinstance(adapter, OpenAICompatibleAdapter) else None

    async def gateway_model_names(self) -> list[str]:
        models, _ = await self._list_provider_models("litellm")
        return [info.model for info in models]

    async def get_provider_status(
        self,
        pid: AIProviderId,
        *,
        refresh: bool = False,
    ) -> ProviderStatusPublic:
        entry = self._entry_for(pid)
        via = self._configured_via(pid)
        models, models_error = await self._list_provider_models(pid, refresh=refresh)
        account: str | None = None
        if pid == "codex":
            oauth_info = summarize_codex_signin(self._codex_signin_file)
            if oauth_info is not None:
                account = oauth_info.account
            elif entry.token_path:
                cli_info = summarize_codex_signin(Path(entry.token_path))
                if cli_info is not None:
                    account = cli_info.account
        effective_base = entry.base_url
        if pid == "litellm" and effective_base is None and via == "env":
            effective_base = self._env_litellm_base_url
        return ProviderStatusPublic(
            id=pid,
            label=PROVIDER_LABELS[pid],
            auth_kind=PROVIDER_AUTH_KINDS[pid],
            configured=via is not None,
            configured_via=via,
            base_url=effective_base,
            default_base_url=DEFAULT_PROVIDER_BASE_URLS[pid],
            token_path=entry.token_path if pid == "codex" else None,
            default_token_path=default_codex_cli_token_path() if pid == "codex" else None,
            account=account,
            models=models,
            models_error=models_error,
        )

    async def get_overview(self, *, refresh: bool = False) -> AIProvidersOverview:
        statuses = list(
            await asyncio.gather(*(self.get_provider_status(pid, refresh=refresh) for pid in ALL_PROVIDER_IDS))
        )
        return AIProvidersOverview(
            default_model=self.default_model if self.has_any_provider() else None,
            providers=statuses,
        )

    async def test_connection(
        self,
        pid: AIProviderId,
        candidate: ProviderCredentialsPatch | None = None,
    ) -> ProviderConnectionTestResult:
        """Test unsaved (ephemeral) or saved credentials via real model listing + 1-turn probe."""
        ephemeral_adapter: AIProviderAdapter | None = None
        try:
            if candidate is not None and (
                candidate.api_key is not None
                or candidate.token_path is not None
                or candidate.base_url is not None
            ):
                entry = self._entry_for(pid)
                if pid != "codex" and candidate.base_url is not None:
                    cleaned_url = candidate.base_url.strip()
                    cand_base = validate_provider_url(cleaned_url) if cleaned_url else None
                    if (
                        cand_base != entry.base_url
                        and entry.api_key
                        and (candidate.api_key is None or not candidate.api_key.strip())
                    ):
                        raise AIProviderError(
                            "invalid_input",
                            "Testing a different Base URL requires entering the API key.",
                            status_code=422,
                        )
                eff_key = candidate.api_key if candidate.api_key is not None else entry.api_key
                eff_path = candidate.token_path if candidate.token_path is not None else entry.token_path
                eff_base = (
                    validate_provider_url(candidate.base_url)
                    if candidate.base_url and candidate.base_url.strip()
                    else (entry.base_url if candidate.base_url is None else None)
                )
                if pid in {"ollama", "local_openai"} and not eff_base:
                    eff_base = DEFAULT_PROVIDER_BASE_URLS[pid]
                ephemeral_adapter = self._build_adapter(
                    pid,
                    api_key=eff_key,
                    token_path=eff_path,
                    base_url=eff_base,
                    use_env_fallback=(pid == "litellm" and candidate.base_url is None),
                )
                adapter = ephemeral_adapter
            else:
                adapter = self._adapters.get(pid)

            if adapter is None:
                raise AIProviderError(
                    "model_not_configured",
                    f"{PROVIDER_LABELS[pid]} has no credentials to test yet.",
                    status_code=409,
                )

            started = time.monotonic()
            models = await asyncio.wait_for(adapter.list_models(), timeout=12.0)
            if not models:
                raise AIProviderError(
                    "provider_error",
                    f"{pid}: Connected, but no selectable chat models were returned.",
                    status_code=502,
                )
            target = models[0]
            reply = await asyncio.wait_for(
                adapter.complete_text(
                    model=target.model,
                    system_prompt="Connection probe. Reply with exactly: ok",
                    user_prompt="ok",
                    json_mode=False,
                    max_tokens=16,
                ),
                timeout=25.0,
            )
            if not reply.strip():
                raise AIProviderError("provider_error", f"{pid}: Empty probe response.", status_code=502)
            latency_ms = max(1, int((time.monotonic() - started) * 1000))
            return ProviderConnectionTestResult(
                ok=True,
                provider=pid,
                tested_model=target.ref,
                model_count=len(models),
                latency_ms=latency_ms,
                models=models[:30],
            )
        except TimeoutError as exc:
            raise AIProviderError("provider_error", f"{pid}: Connection test timed out.", status_code=504) from exc
        finally:
            if ephemeral_adapter is not None:
                await ephemeral_adapter.close()

    def _resolve_adapter_and_model(self, requested_model: str | None) -> tuple[AIProviderAdapter, str]:
        req_pid, req_model = parse_model_ref(requested_model)
        if req_pid is not None:
            adapter = self._adapters.get(req_pid)
            if adapter is None:
                raise AIProviderError(
                    "model_not_configured",
                    f"AI provider '{req_pid}' is not connected.",
                    status_code=409,
                )
            return (adapter, req_model)

        def_pid, def_model = parse_model_ref(self._state.default_model)
        if def_pid is not None and def_pid in self._adapters:
            return (self._adapters[def_pid], req_model or def_model)

        if "litellm" in self._adapters:
            return (self._adapters["litellm"], req_model or self._env_default_model)

        for pid in ALL_PROVIDER_IDS:
            adapter = self._adapters.get(pid)
            if adapter is not None:
                cached = self._models_cache.get(pid)
                fallback_model = (
                    cached[1][0].model
                    if cached and cached[1]
                    else (req_model or self._env_default_model)
                )
                return (adapter, req_model or fallback_model)

        raise AIProviderError(
            "model_not_configured",
            "No AI provider is configured. Connect a provider in AI Settings first.",
            status_code=409,
        )

    async def complete_json(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        model: str | None = None,
        max_tokens: int = 1200,
    ) -> str:
        """Run a JSON-oriented chat completion through whichever AI provider owns `model`."""
        adapter, active_model = self._resolve_adapter_and_model(model)
        try:
            return await adapter.complete_text(
                model=active_model,
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                json_mode=True,
                max_tokens=max_tokens,
            )
        except AIProviderError as exc:
            # Callers fall back to rules, so this log is the only trace of the cause.
            logger.warning("AI model %s did not answer: %s", active_model, exc.message)
            raise

    async def complete_text(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        model: str | None = None,
        max_tokens: int = 1200,
    ) -> str:
        """Run a natural Markdown chat completion through whichever AI provider owns `model`."""
        adapter, active_model = self._resolve_adapter_and_model(model)
        try:
            return await adapter.complete_text(
                model=active_model,
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                json_mode=False,
                max_tokens=max_tokens,
            )
        except AIProviderError as exc:
            # Callers fall back to rules, so this log is the only trace of the cause.
            logger.warning("AI model %s did not answer: %s", active_model, exc.message)
            raise

    def resolve_effective_model_ref(self, requested_model: str | None) -> str | None:
        """Return the canonical `<provider>/<model>` ref that will handle `requested_model`."""
        try:
            adapter, active_model = self._resolve_adapter_and_model(requested_model)
        except AIProviderError:
            return None
        return f"{adapter.provider_id}/{active_model}"

    # --- LLMClient & SymbolNLResolver protocol methods ---

    async def list_models(self, *, refresh: bool = False) -> list[str]:
        """Return all selectable `<provider>/<model>` refs across connected providers."""
        overview = await self.get_overview(refresh=refresh)
        refs: list[str] = []
        default_ref = overview.default_model
        for prov in overview.providers:
            if not prov.configured:
                continue
            for item in prov.models:
                refs.append(item.ref)
        if default_ref and default_ref in refs:
            refs.remove(default_ref)
            refs.insert(0, default_ref)
        return refs

    async def evaluate_signal(
        self,
        *,
        symbol: Symbol,
        prompt: str,
        market_summary: dict[str, str],
        model: str | None = None,
    ) -> LLMDecision:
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
        content = await self.complete_json(
            system_prompt=system_msg,
            user_prompt=user_payload,
            model=model,
            max_tokens=400,
        )
        return parse_llm_decision(content)

    async def resolve_symbols(
        self,
        *,
        query: str,
        limit: int = 5,
    ) -> list[SymbolSearchItem]:
        cleaned = query.strip()
        if not cleaned or not self.has_any_provider():
            return []
        system_msg = (
            "You map natural-language stock/ETF queries (Korean or English) to real KRX or US equity tickers. "
            "Respond ONLY with a strict JSON object: "
            '{"items": [{"exchange": "KRX"|"NASDAQ"|"NYSE"|"AMEX", "ticker": "...", '
            '"name_ko": "...", "name_en": "...", "sector_ko": "...", "sector_en": "...", '
            '"asset_type": "stock"|"etf", "reason": "short Korean reason"}]}. '
            "KRX tickers MUST be 6 digits (e.g. 005930). US tickers MUST be uppercase symbols (e.g. NVDA). "
            "Return at most the requested count. Never invent fake tickers."
        )
        try:
            content = await self.complete_json(
                system_prompt=system_msg,
                user_prompt=json.dumps({"query": cleaned, "limit": max(1, min(limit, 8))}, ensure_ascii=False),
                max_tokens=600,
            )
        except Exception:
            return []
        return parse_ai_symbol_candidates(content, limit=limit)
