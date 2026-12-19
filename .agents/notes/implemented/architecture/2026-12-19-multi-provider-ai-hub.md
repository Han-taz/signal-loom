# Agent Note: Multi-Provider AI Auth Hub & Pre-Save Connection Verification

Status: implemented

## Problem

SignalLoom previously hardcoded LLM calls to a single `.env`-configured OpenAI/LiteLLM gateway (`LLM_API_BASE_URL`, `LLM_API_KEY`). Users could not authenticate with ChatGPT Codex OAuth or switch between OpenAI, Google Gemini, Anthropic Claude, DeepSeek, Zhipu GLM, and LiteLLM from the UI, nor test credentials before registering them.

## Decision

Introduce a dedicated backend multi-provider hub under `backend/app/ai/` (`models.py`, `codex_auth.py`, `adapters.py`, `hub.py`) exposed via `/api/v1/ai/*` (`backend/app/api/ai_routes.py`) and a matching frontend settings UI (`AIProvidersPanel`, `CodexDeviceSignIn`, TopNav `AIProvidersButton`, and `/settings` route):

- **Supported providers (9):** `codex` (ChatGPT OAuth device-code sign-in + `$HOME`-validated `~/.codex/auth.json` fallback), `openai`, `gemini`, `anthropic`, `deepseek`, `glm`, `ollama` (local/homelab Ollama via `/api/tags` + `/api/chat`, optional auth token), `local_openai` (self-hosted vLLM / LM Studio / llama.cpp OpenAI-compatible servers, optional auth token), and `litellm` (retaining `.env` fallback compatibility).
- **Pre-save connection verification:** `POST /api/v1/ai/providers/{id}/test` accepts optional unsaved credentials, constructs an ephemeral adapter without touching disk, lists live models, and executes a real completion probe. The frontend disables API-key registration until the exact unsaved input passes the test and invalidates verification on any edit.
- **Write-only secret hygiene:** Credentials persist atomically with mode `0600` in `data/ai_providers.json` and `data/codex-auth.json`, never return in API responses, enforce fixed-string adapter error messages (zero vendor body echoing), validate `https://` or loopback/private-LAN/Tailscale `http://` while rejecting link-local/cloud-metadata IPs (`169.254.0.0/16`) and plaintext public internet URLs, and reject changing `base_url` without re-entering the API key to prevent host exfiltration.
- **Unified routing:** `MultiProviderLLMHub` implements `LLMClient`, `SymbolNLResolver`, and `StructuredJsonLLM.complete_json`, surfacing `<provider>/<model>` refs through `/api/v1/llm/models` so AI Guard nodes, Symbol NL Search, and Strategy DNA compile immediately across connected providers with no restart.

## Alternatives considered

1. **Require users to route all vendors through LiteLLM:** Rejected because users want direct OAuth (Codex) and direct vendor API keys (OpenAI/Gemini/Claude/DeepSeek/GLM) from the UI without maintaining an external proxy.
2. **Store raw API keys in SQLite `app_settings` alongside trading state:** Rejected to keep secret files isolated with strict `0600` POSIX permissions separate from the trading database.
3. **Allow saving API keys without pre-testing:** Rejected because broken keys or mismatched base URLs cause silent runtime fallbacks later during strategy compilation or research evaluation.

## Consequences

- `PUT` and `PATCH` methods are enabled in `backend/app/main.py` CORS and `frontend/src/app/api/v1/[...path]/route.ts`.
- All existing `.env` LiteLLM configurations continue working unchanged as the `litellm` provider (`configured_via: "env"`).
- AI providers remain strictly analytical (`B.1`, `P.1`) and never access broker adapters or order execution.
