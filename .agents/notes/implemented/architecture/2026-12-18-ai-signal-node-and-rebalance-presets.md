# Agent Note: AI research signal node (LiteLLM/OpenAI-compatible) and rebalance presets

Status: implemented

## Problem

SignalLoom's architecture defines a unified workflow runtime supporting quantitative indicators, portfolio rebalancing, and AI-assisted research behind a single deterministic risk and execution wall (`docs/architecture.md`). Previously, the workflow runtime only had deterministic indicator/condition nodes and no AI research node, while the Studio presets did not expose an AI-hybrid workflow or a multi-symbol rebalancing workflow out of the box.

## Decision

1. **Typed `LLMClient` protocol & OpenAI-compatible client (`backend/app/workflow/llm.py`):**
   - Configure optional LLM connectivity via `LLM_API_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL`, and `LLM_TIMEOUT_SECONDS` in `Settings` (compatible with homelab LiteLLM gateways such as `https://litellm.devshow.me` as well as OpenAI-compatible providers).
   - Parse strict JSON (`direction`, exact-Decimal `confidence` in `[0, 1]`, and `rationale`) and close the owned `httpx.AsyncClient` cleanly inside FastAPI lifespan (`B.3`).
2. **Registered `ai_signal` workflow node (`backend/app/workflow/nodes.py`):**
   - Emits `NodeSignal` ONLY (never accesses `BrokerAdapter` or `ExecutionEngine`, preserving `B.1`). Downstream `position_sizer` -> `order_intent` -> `RiskManager` -> `ExecutionEngine` remain mandatory.
   - **Replay determinism in `TradingMode.BACKTEST`:** Never invokes external LLM APIs during backtests; follows explicit `backtest_behavior` (`pass_through` or `neutral`) so backtest replays remain bit-for-bit reproducible.
   - **Fail-closed in `PAPER` / `LIVE`:** When `require_upstream_bullish=True`, skips the LLM call unless the upstream technical condition is bullish (saving tokens and enforcing Quant+AI confirmation). If unconfigured, below `min_confidence`, timed out, or returning malformed JSON, emits `SignalDirection.NEUTRAL` instead of taking unintended exposure.
3. **Studio AI-hybrid & multi-symbol rebalance presets (`frontend/src/lib/workflow-graph.ts`, `NodeInspector.tsx`, `StrategyNodeCard.tsx`):**
   - Add `ai_signal` inspector fields and card summary in Studio.
   - Add ready-to-run `krx-samsung-ai-hybrid` (SMA + AI confirmation, `APPROVAL_REQUIRED`) and `us-bigtech-rebalance` (AAPL 50% + MSFT 50% drift rebalancing) presets backed by both built-in samples and real KIS 120-day daily bars.

## Alternatives considered

- **Allowing the LLM node to emit `OrderIntent` directly:** Rejected because hallucinated share counts or prices would bypass sizing controls (`B.1`); restricting AI output to bounded `NodeSignal` keeps position sizing and risk validation deterministic.
- **Calling live LLM APIs during historical backtests:** Rejected because LLM outputs are non-deterministic, slow, costly across 120+ bars, and leak future world knowledge (look-ahead bias) into historical dates.
- **Hardcoding a single vendor SDK (`openai` / `anthropic`):** Rejected because a minimal `httpx` client against `/v1/chat/completions` works with LiteLLM, OpenAI, vLLM, and Ollama with zero extra dependencies.

## Consequences

- **Bought:** Safe Quant+AI hybrid workflows compatible with homelab LiteLLM, deterministic backtest parity, and one-click multi-symbol portfolio rebalancing presets in Studio.
- **Cost:** Live `ai_signal` runs require `LLM_API_BASE_URL` (and key if required by the gateway) to be set in `backend/.env`; otherwise `ai_signal` fails closed to `neutral` cleanly.
