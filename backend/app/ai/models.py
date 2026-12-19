"""Typed schemas and constants for SignalLoom multi-provider AI auth & routing."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

AIProviderId = Literal[
    "codex",
    "openai",
    "gemini",
    "anthropic",
    "deepseek",
    "glm",
    "ollama",
    "local_openai",
    "litellm",
]

ALL_PROVIDER_IDS: tuple[AIProviderId, ...] = (
    "codex",
    "openai",
    "gemini",
    "anthropic",
    "deepseek",
    "glm",
    "ollama",
    "local_openai",
    "litellm",
)

ProviderAuthKind = Literal["oauth_device", "api_key", "local_server"]
ConfiguredVia = Literal["oauth", "token_path", "stored", "env"]
AIErrorCode = Literal[
    "invalid_input",
    "model_not_configured",
    "provider_auth",
    "provider_error",
    "conflict",
]

PROVIDER_LABELS: dict[AIProviderId, str] = {
    "codex": "Codex (ChatGPT OAuth)",
    "openai": "OpenAI",
    "gemini": "Google Gemini",
    "anthropic": "Anthropic Claude",
    "deepseek": "DeepSeek",
    "glm": "Zhipu GLM (Z.ai)",
    "ollama": "Ollama (Local / Homelab)",
    "local_openai": "Self-Hosted (vLLM / LM Studio / llama.cpp)",
    "litellm": "LiteLLM / Custom OpenAI",
}

PROVIDER_AUTH_KINDS: dict[AIProviderId, ProviderAuthKind] = {
    "codex": "oauth_device",
    "openai": "api_key",
    "gemini": "api_key",
    "anthropic": "api_key",
    "deepseek": "api_key",
    "glm": "api_key",
    "ollama": "local_server",
    "local_openai": "local_server",
    "litellm": "api_key",
}

DEFAULT_PROVIDER_BASE_URLS: dict[AIProviderId, str] = {
    "codex": "https://chatgpt.com/backend-api/codex",
    "openai": "https://api.openai.com/v1",
    "gemini": "https://generativelanguage.googleapis.com/v1beta",
    "anthropic": "https://api.anthropic.com/v1",
    "deepseek": "https://api.deepseek.com/v1",
    "glm": "https://open.bigmodel.cn/api/paas/v4",
    "ollama": "http://127.0.0.1:11434",
    "local_openai": "http://127.0.0.1:1234/v1",
    "litellm": "",
}


class AIProviderError(Exception):
    """Fixed-message provider error that never echoes vendor secrets or raw bodies."""

    def __init__(self, code: AIErrorCode, message: str, *, status_code: int = 422) -> None:
        super().__init__(message)
        self.code: AIErrorCode = code
        self.message: str = message
        self.status_code: int = status_code


class ProviderModelInfo(BaseModel):
    """A selectable chat model exposed by a connected AI provider."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    provider: AIProviderId
    model: str = Field(min_length=1, max_length=160)
    ref: str = Field(min_length=3, max_length=200)
    label: str = Field(min_length=1, max_length=200)


class ProviderStatusPublic(BaseModel):
    """Public provider status returned to clients (never contains secrets)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: AIProviderId
    label: str
    auth_kind: ProviderAuthKind
    configured: bool
    configured_via: ConfiguredVia | None = None
    base_url: str | None = None
    default_base_url: str = ""
    token_path: str | None = None
    default_token_path: str | None = None
    account: str | None = None
    models: list[ProviderModelInfo] = Field(default_factory=list)
    models_error: str | None = None


class AIProvidersOverview(BaseModel):
    """Aggregate view of all AI providers and the active default model reference."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    default_model: str | None = None
    providers: list[ProviderStatusPublic] = Field(default_factory=list)


class ProviderCredentialsPatch(BaseModel):
    """Write-only credentials update payload (empty api_key clears stored credentials)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    api_key: str | None = Field(default=None, max_length=4096)
    token_path: str | None = Field(default=None, max_length=1024)
    base_url: str | None = Field(default=None, max_length=512)


class ProviderConnectionTestResult(BaseModel):
    """Verified live connection test outcome before or after saving credentials."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    ok: bool
    provider: AIProviderId
    tested_model: str
    model_count: int = Field(ge=0)
    latency_ms: int = Field(ge=0)
    models: list[ProviderModelInfo] = Field(default_factory=list)


class AISettingsPublic(BaseModel):
    """Persisted AI routing preferences."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    default_model: str | None = None


class AISettingsPatch(BaseModel):
    """Patch to update the active default model (`provider/model` or null to auto-select)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    default_model: str | None = Field(default=None, max_length=200)


class CodexDevicePending(BaseModel):
    """Pending ChatGPT Codex OAuth device-code authorization flow."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    state: Literal["pending"] = "pending"
    verification_url: str
    user_code: str
    expires_at_utc: str
    interval_seconds: int = Field(ge=1)


class CodexDeviceFailure(BaseModel):
    """Failed ChatGPT Codex OAuth device-code flow state."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    state: Literal["failed"] = "failed"
    reason: Literal["expired", "rejected", "error"]
    message: str


class CodexSignedInInfo(BaseModel):
    """Non-secret summary of the active Codex ChatGPT sign-in."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    account: str | None = None
    expires_at_utc: str | None = None


class CodexDeviceStatus(BaseModel):
    """Current Codex OAuth sign-in and pending device-code flow status."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    signed_in: CodexSignedInInfo | None = None
    flow: CodexDevicePending | CodexDeviceFailure | None = None
