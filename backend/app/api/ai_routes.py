"""FastAPI routes for multi-provider AI auth, Codex OAuth device sign-in, and connection tests."""

from __future__ import annotations

from fastapi import APIRouter, Request

from app.ai.hub import MultiProviderLLMHub
from app.ai.models import (
    AIProviderError,
    AIProviderId,
    AIProvidersOverview,
    AISettingsPatch,
    AISettingsPublic,
    CodexDevicePending,
    CodexDeviceStatus,
    ProviderConnectionTestResult,
    ProviderCredentialsPatch,
    ProviderStatusPublic,
)

ai_router = APIRouter(prefix="/api/v1/ai", tags=["ai-providers"])


def _get_hub(request: Request) -> MultiProviderLLMHub:
    hub: MultiProviderLLMHub | None = getattr(request.app.state, "ai_hub", None)
    if hub is None:
        raise AIProviderError(
            "provider_error",
            "AI provider hub is not initialized.",
            status_code=503,
        )
    return hub


@ai_router.get("/providers", response_model=AIProvidersOverview)
async def list_ai_providers(request: Request, refresh: bool = False) -> AIProvidersOverview:
    hub = _get_hub(request)
    return await hub.get_overview(refresh=refresh)


@ai_router.put("/providers/{provider_id}/credentials", response_model=ProviderStatusPublic)
async def update_provider_credentials(
    provider_id: AIProviderId,
    body: ProviderCredentialsPatch,
    request: Request,
) -> ProviderStatusPublic:
    hub = _get_hub(request)
    hub.update_credentials(provider_id, body)
    return await hub.get_provider_status(provider_id, refresh=True)


@ai_router.post("/providers/{provider_id}/test", response_model=ProviderConnectionTestResult)
async def test_provider_connection(
    provider_id: AIProviderId,
    request: Request,
    body: ProviderCredentialsPatch | None = None,
) -> ProviderConnectionTestResult:
    hub = _get_hub(request)
    return await hub.test_connection(provider_id, candidate=body)


@ai_router.put("/settings", response_model=AISettingsPublic)
async def update_ai_settings(body: AISettingsPatch, request: Request) -> AISettingsPublic:
    hub = _get_hub(request)
    return hub.update_settings(body)


@ai_router.get("/providers/codex/device", response_model=CodexDeviceStatus)
async def get_codex_device_status(request: Request) -> CodexDeviceStatus:
    hub = _get_hub(request)
    return await hub.codex_device.status()


@ai_router.post("/providers/codex/device/start", response_model=CodexDevicePending)
async def start_codex_device_signin(request: Request) -> CodexDevicePending:
    hub = _get_hub(request)
    return await hub.codex_device.start()


@ai_router.post("/providers/codex/device/cancel", response_model=CodexDeviceStatus)
async def cancel_codex_device_signin(request: Request) -> CodexDeviceStatus:
    hub = _get_hub(request)
    return await hub.codex_device.cancel()


@ai_router.delete("/providers/codex/device", response_model=CodexDeviceStatus)
async def sign_out_codex_device(request: Request) -> CodexDeviceStatus:
    hub = _get_hub(request)
    return await hub.codex_device.sign_out()
