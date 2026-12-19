"""Unit, security, and API tests for Multi-Provider AI Auth, Connection Testing, and Codex OAuth."""

from __future__ import annotations

import asyncio
import base64
import json
import stat
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app.ai.adapters import (
    AnthropicAdapter,
    CodexAdapter,
    GeminiAdapter,
    OllamaAdapter,
    OpenAICompatibleAdapter,
)
from app.ai.codex_auth import (
    CodexDeviceLoginManager,
    check_token_path_in_home,
    validate_provider_url,
    write_codex_signin,
)
from app.ai.hub import MultiProviderLLMHub
from app.ai.models import AIProviderError, AISettingsPatch, ProviderCredentialsPatch
from app.brokers.base import BrokerAdapter
from app.config import Settings
from app.domain.models import (
    AccountSnapshot,
    ApprovedOrder,
    BrokerOrderAck,
    Quote,
    Symbol,
    TradingMode,
)
from app.main import create_app


def _make_fake_jwt(claims: dict[str, Any]) -> str:
    header = base64.urlsafe_b64encode(b'{"alg":"RS256","typ":"JWT"}').decode("ascii").rstrip("=")
    body = base64.urlsafe_b64encode(json.dumps(claims).encode("utf-8")).decode("ascii").rstrip("=")
    return f"{header}.{body}.sig"


class _DummyBroker(BrokerAdapter):
    @property
    def name(self) -> str:
        return "dummy"

    @property
    def mode(self) -> TradingMode:
        return TradingMode.PAPER

    async def get_quote(self, symbol: Symbol) -> Quote:  # pragma: no cover - unused in AI tests
        raise NotImplementedError

    async def get_account_snapshot(self) -> AccountSnapshot:  # pragma: no cover
        raise NotImplementedError

    async def submit_order(self, order: ApprovedOrder) -> BrokerOrderAck:  # pragma: no cover
        raise NotImplementedError

    async def cancel_order(self, symbol: Symbol, broker_order_id: str) -> BrokerOrderAck:  # pragma: no cover
        raise NotImplementedError

    async def close(self) -> None:
        return None


@pytest.mark.asyncio
async def test_ephemeral_connection_test_does_not_persist_credentials(tmp_path: Path) -> None:
    seen_headers: list[dict[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_headers.append(dict(request.headers))
        if request.url.path.endswith("/models"):
            return httpx.Response(
                200,
                json={"data": [{"id": "gpt-4o-mini"}, {"id": "text-embedding-3-small"}]},
            )
        if request.url.path.endswith("/chat/completions"):
            return httpx.Response(
                200,
                json={"choices": [{"message": {"content": "ok"}}]},
            )
        return httpx.Response(404)

    http_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    hub = MultiProviderLLMHub(data_dir=tmp_path, http_client=http_client)
    try:
        result = await hub.test_connection(
            "openai",
            candidate=ProviderCredentialsPatch(api_key="sk-test-unsaved-secret"),
        )
        assert result.ok is True
        assert result.provider == "openai"
        assert result.tested_model == "openai/gpt-4o-mini"
        assert result.model_count == 1
        assert seen_headers[0]["authorization"] == "Bearer sk-test-unsaved-secret"
        # Unsaved test must NOT write credentials to disk or configure the hub
        assert not (tmp_path / "ai_providers.json").exists()
        assert hub.has_any_provider() is False
    finally:
        await hub.close()
        await http_client.aclose()


@pytest.mark.asyncio
async def test_failed_auth_never_echoes_secret_key(tmp_path: Path) -> None:
    secret_key = "sk-very-secret-never-echo-12345"

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": {"message": f"Invalid key {secret_key}"}})

    http_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    hub = MultiProviderLLMHub(data_dir=tmp_path, http_client=http_client)
    try:
        with pytest.raises(AIProviderError) as exc_info:
            await hub.test_connection(
                "openai",
                candidate=ProviderCredentialsPatch(api_key=secret_key),
            )
        assert exc_info.value.code == "provider_auth"
        assert exc_info.value.status_code == 401
        assert secret_key not in exc_info.value.message
    finally:
        await hub.close()
        await http_client.aclose()


@pytest.mark.asyncio
async def test_anti_exfiltration_and_url_security_rejections(tmp_path: Path) -> None:
    hub = MultiProviderLLMHub(data_dir=tmp_path)
    try:
        hub.update_credentials("openai", ProviderCredentialsPatch(api_key="sk-real-key"))
        creds_path = tmp_path / "ai_providers.json"
        assert creds_path.is_file()
        assert stat.S_IMODE(creds_path.stat().st_mode) == 0o600

        # Reject changing base_url without re-entering api_key
        with pytest.raises(AIProviderError) as exc_info:
            hub.update_credentials(
                "openai",
                ProviderCredentialsPatch(base_url="https://attacker.example.com/v1"),
            )
        assert exc_info.value.code == "invalid_input"

        # Reject plaintext external HTTP URLs
        with pytest.raises(AIProviderError) as exc_http:
            hub.update_credentials(
                "deepseek",
                ProviderCredentialsPatch(api_key="sk-ds", base_url="http://evil.example.com/v1"),
            )
        assert exc_http.value.code == "invalid_input"

        # Reject cloud metadata / link-local IP even over https or http
        with pytest.raises(AIProviderError) as exc_meta:
            validate_provider_url("http://169.254.169.254/latest/meta-data")
        assert exc_meta.value.code == "invalid_input"

        # Allow private LAN & Tailscale HTTP URLs for homelab/self-hosted servers
        assert validate_provider_url("http://192.168.1.50:11434/") == "http://192.168.1.50:11434"
        assert validate_provider_url("http://100.64.10.2:8000/v1") == "http://100.64.10.2:8000/v1"
        assert validate_provider_url("http://gpu-box.tail123.ts.net:11434") == "http://gpu-box.tail123.ts.net:11434"

        # Reject Codex token path outside $HOME
        with pytest.raises(AIProviderError) as exc_path:
            check_token_path_in_home("/etc/passwd")
        assert exc_path.value.code == "invalid_input"
    finally:
        await hub.close()


@pytest.mark.asyncio
async def test_gemini_anthropic_deepseek_glm_adapters_wire_contracts() -> None:
    # Gemini adapter
    def gemini_handler(req: httpx.Request) -> httpx.Response:
        assert req.headers["x-goog-api-key"] == "gem-key"
        if req.url.path.endswith("/models"):
            return httpx.Response(
                200,
                json={
                    "models": [
                        {
                            "name": "models/gemini-2.5-flash",
                            "displayName": "Gemini 2.5 Flash",
                            "supportedGenerationMethods": ["generateContent"],
                        }
                    ]
                },
            )
        assert req.url.path.endswith("/models/gemini-2.5-flash:generateContent")
        return httpx.Response(
            200,
            json={"candidates": [{"content": {"parts": [{"text": '{"direction":"bullish","confidence":"0.8"}'}]}}]},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(gemini_handler)) as gem_client:
        gem = GeminiAdapter(api_key="gem-key", http_client=gem_client)
        models = await gem.list_models()
        assert models[0].ref == "gemini/gemini-2.5-flash"
        text = await gem.complete_text(
            model="gemini-2.5-flash",
            system_prompt="sys",
            user_prompt="hi",
            json_mode=True,
        )
        assert '"bullish"' in text

    # Anthropic adapter
    def anth_handler(req: httpx.Request) -> httpx.Response:
        assert req.headers["x-api-key"] == "ant-key"
        assert req.headers["anthropic-version"] == "2023-06-01"
        if req.url.path.endswith("/models"):
            return httpx.Response(
                200,
                json={"data": [{"id": "claude-sonnet-4-5", "display_name": "Claude Sonnet 4.5"}]},
            )
        assert req.url.path.endswith("/messages")
        return httpx.Response(
            200,
            json={"content": [{"type": "text", "text": "ok"}]},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(anth_handler)) as anth_client:
        anth = AnthropicAdapter(api_key="ant-key", http_client=anth_client)
        models = await anth.list_models()
        assert models[0].ref == "anthropic/claude-sonnet-4-5"
        assert await anth.complete_text(model="claude-sonnet-4-5", system_prompt="s", user_prompt="u") == "ok"

    # GLM fallback when /models returns 404
    def glm_handler(req: httpx.Request) -> httpx.Response:
        assert req.headers["authorization"] == "Bearer glm-key"
        if req.url.path.endswith("/models"):
            return httpx.Response(404)
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(glm_handler)) as glm_client:
        glm = OpenAICompatibleAdapter(provider_id="glm", api_key="glm-key", http_client=glm_client)
        models = await glm.list_models()
        assert any(m.model == "glm-4.5" for m in models)
        assert await glm.complete_text(model="glm-4.5", system_prompt="s", user_prompt="u") == "ok"


@pytest.mark.asyncio
async def test_codex_oauth_device_flow_and_sse_completion(tmp_path: Path) -> None:
    poll_count = 0
    exp_ts = int((datetime.now(UTC) + timedelta(hours=2)).timestamp())
    id_jwt = _make_fake_jwt(
        {
            "email": "trader@example.com",
            "https://api.openai.com/auth": {"chatgpt_account_id": "acct_123"},
        }
    )
    access_jwt = _make_fake_jwt({"exp": exp_ts})

    def auth_handler(req: httpx.Request) -> httpx.Response:
        nonlocal poll_count
        if req.url.path == "/api/accounts/deviceauth/usercode":
            return httpx.Response(
                200,
                json={"device_auth_id": "dev-1", "user_code": "ABCD-1234", "interval": "1"},
            )
        if req.url.path == "/api/accounts/deviceauth/token":
            poll_count += 1
            if poll_count == 1:
                return httpx.Response(404)
            return httpx.Response(
                200,
                json={"authorization_code": "code-xyz", "code_verifier": "verifier-xyz"},
            )
        if req.url.path == "/oauth/token":
            return httpx.Response(
                200,
                json={
                    "id_token": id_jwt,
                    "access_token": access_jwt,
                    "refresh_token": "refresh-xyz",
                },
            )
        if req.url.path.endswith("/models"):
            assert req.headers["authorization"] == f"Bearer {access_jwt}"
            assert req.headers["chatgpt-account-id"] == "acct_123"
            return httpx.Response(
                200,
                json={"models": [{"slug": "gpt-5.4", "display_name": "GPT-5.4", "visibility": "list", "priority": 1}]},
            )
        if req.url.path.endswith("/responses"):
            sse = (
                'event: response.output_text.delta\ndata: {"type":"response.output_text.delta","delta":"ok"}\n\n'
                'event: response.completed\ndata: {"type":"response.completed","response":{"usage":{"input_tokens":5,"output_tokens":1}}}\n\n'
            )
            return httpx.Response(200, text=sse, headers={"content-type": "text/event-stream"})
        return httpx.Response(404)

    signin_file = tmp_path / "codex-auth.json"
    changed = 0

    def on_changed() -> None:
        nonlocal changed
        changed += 1

    async with httpx.AsyncClient(transport=httpx.MockTransport(auth_handler)) as client:
        mgr = CodexDeviceLoginManager(
            signin_file=signin_file,
            on_signin_changed=on_changed,
            issuer="https://auth.openai.com",
            min_interval_seconds=0.05,
            http_client=client,
        )
        pending = await mgr.start()
        assert pending.user_code == "ABCD-1234"
        assert pending.verification_url == "https://auth.openai.com/codex/device"

        for _ in range(40):
            st = await mgr.status()
            if st.signed_in is not None:
                break
            await asyncio.sleep(0.05)

        st = await mgr.status()
        assert st.signed_in is not None
        assert st.signed_in.account == "trader@example.com"
        assert st.flow is None
        assert changed == 1
        assert stat.S_IMODE(signin_file.stat().st_mode) == 0o600

        codex = CodexAdapter(token_path=signin_file, http_client=client)
        models = await codex.list_models()
        assert models[0].ref == "codex/gpt-5.4"
        out = await codex.complete_text(model="gpt-5.4", system_prompt="sys", user_prompt="ping")
        assert out == "ok"

        signed_out = await mgr.sign_out()
        assert signed_out.signed_in is None
        assert not signin_file.exists()
        await mgr.close()


def test_ai_provider_routes_and_unified_llm_models_api(tmp_path: Path) -> None:
    cfg = Settings(
        trading_mode=TradingMode.PAPER,
        database_path=tmp_path / "signalloom.db",
        llm_api_base_url="",
    )
    app = create_app(settings=cfg, broker=_DummyBroker(), start_scheduler=False)

    with TestClient(app) as client:
        # Initially no provider configured
        r0 = client.get("/api/v1/ai/providers")
        assert r0.status_code == 200
        data0 = r0.json()
        assert data0["default_model"] is None
        ids = [p["id"] for p in data0["providers"]]
        assert ids == [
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
        assert all(p["configured"] is False for p in data0["providers"])

        # /llm/models reports unconfigured when no provider is connected
        lm0 = client.get("/api/v1/llm/models")
        assert lm0.status_code == 200
        assert lm0.json()["configured"] is False

        # Testing an unconfigured provider returns 409 model_not_configured
        t0 = client.post("/api/v1/ai/providers/openai/test")
        assert t0.status_code == 409

        # Saving credentials never echoes api_key back
        hub: MultiProviderLLMHub = app.state.ai_hub
        # Write a local codex sign-in file directly to verify status & default_model switching
        exp_ts = int((datetime.now(UTC) + timedelta(hours=1)).timestamp())
        write_codex_signin(
            tmp_path / "codex-auth.json",
            id_token=_make_fake_jwt({"email": "codex-user@example.com"}),
            access_token=_make_fake_jwt({"exp": exp_ts}),
            refresh_token="ref-1",
        )
        hub._on_codex_signin_changed()
        r1 = client.get("/api/v1/ai/providers")
        assert r1.status_code == 200
        codex_row = next(p for p in r1.json()["providers"] if p["id"] == "codex")
        assert codex_row["configured"] is True
        assert codex_row["configured_via"] == "oauth"
        assert codex_row["account"] == "codex-user@example.com"
        assert "ref-1" not in r1.text

        # Setting default_model to an unconfigured provider fails with 409
        bad_default = client.put("/api/v1/ai/settings", json={"default_model": "gemini/gemini-2.5-pro"})
        assert bad_default.status_code == 409

        # Setting default_model to a configured provider succeeds
        good_default = client.put("/api/v1/ai/settings", json={"default_model": "codex/gpt-5.4"})
        assert good_default.status_code == 200
        assert good_default.json()["default_model"] == "codex/gpt-5.4"
        assert hub.update_settings(AISettingsPatch(default_model=None)).default_model is None


@pytest.mark.asyncio
async def test_ollama_and_self_hosted_local_servers_without_api_key(tmp_path: Path) -> None:
    def local_handler(req: httpx.Request) -> httpx.Response:
        if req.url.host == "192.168.1.50" and req.url.path == "/api/tags":
            assert "authorization" not in req.headers
            return httpx.Response(
                200,
                json={"models": [{"name": "qwen3:32b"}, {"name": "nomic-embed-text"}]},
            )
        if req.url.host == "192.168.1.50" and req.url.path == "/api/chat":
            return httpx.Response(200, json={"message": {"content": "ok"}})
        if req.url.host == "127.0.0.1" and req.url.path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": "vllm-deepseek-r1"}]})
        if req.url.host == "127.0.0.1" and req.url.path == "/v1/chat/completions":
            return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(local_handler)) as client:
        # Direct OllamaAdapter check (filters out embedding model)
        ollama = OllamaAdapter(base_url="http://192.168.1.50:11434", http_client=client)
        o_models = await ollama.list_models()
        assert [m.ref for m in o_models] == ["ollama/qwen3:32b"]
        assert await ollama.complete_text(model="qwen3:32b", system_prompt="s", user_prompt="u") == "ok"

        hub = MultiProviderLLMHub(data_dir=tmp_path, http_client=client)
        try:
            # Test & save Ollama without any API key
            res_o = await hub.test_connection(
                "ollama",
                candidate=ProviderCredentialsPatch(base_url="http://192.168.1.50:11434"),
            )
            assert res_o.ok is True
            assert res_o.tested_model == "ollama/qwen3:32b"
            hub.update_credentials("ollama", ProviderCredentialsPatch(base_url="http://192.168.1.50:11434"))

            # Test & save self-hosted vLLM/LM Studio without any API key
            res_l = await hub.test_connection(
                "local_openai",
                candidate=ProviderCredentialsPatch(base_url="http://127.0.0.1:8000"),
            )
            assert res_l.ok is True
            assert res_l.tested_model == "local_openai/vllm-deepseek-r1"
            hub.update_credentials("local_openai", ProviderCredentialsPatch(base_url="http://127.0.0.1:8000"))

            all_models = await hub.list_models(refresh=True)
            assert "ollama/qwen3:32b" in all_models
            assert "local_openai/vllm-deepseek-r1" in all_models
        finally:
            await hub.close()
