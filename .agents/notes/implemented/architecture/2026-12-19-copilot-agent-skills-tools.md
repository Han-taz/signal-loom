# Agent Note: Copilot Agent Skills, Read-Only Tools & Multi-Step ReAct Loop

Status: implemented

## Problem

SignalLoom's Copilot previously answered free-form questions (such as `"고려아연 좀 봐줘봐"` or `"내 계좌 어때?"`) via a single-shot LLM text completion without tool access. Models therefore replied that they could not check live quotes, technical indicators, portfolio balances, or guru holdings even though SignalLoom already owns all of those data sources.

## Decision

Upgrade `backend/app/copilot/` into a true **Skills + Tools ReAct Agent** while strictly preserving trading safety invariants (`B.1`, `G.6`, `P.1`):

- **Modular Skill Registry (`backend/app/copilot/skills.py`):** Four inspectable skills (`stock_analysis`, `portfolio_audit`, `strategy_workbench`, `market_radar_and_gurus`) with explicit trigger hints, allowed read-only tools, and step-by-step analysis instructions dynamically injected into the agent prompt.
- **Typed Read-Only Tool Registry (`backend/app/copilot/tools.py`):** Nine Pydantic-validated, read-only tools backed by dependency-injected async callbacks (`CopilotDataPorts` wired in `app/main.py` — zero `app.brokers.*`, `app.engine.execution`, or `app.scheduler` imports inside `backend/app/copilot/`):
  - `search_symbol` (local catalog + `SymbolNLResolver` fallback so arbitrary KRX/US stocks like `고려아연` → `KRX:010130` resolve accurately)
  - `get_live_quote` (live KIS paper/live quote)
  - `get_technical_analysis` (exact `Decimal` RSI-14, SMA-5/20/60, 1d/5d/20d/60d returns, 60d high/low position, volume ratio from cached/live daily OHLCV bars)
  - `get_portfolio_summary` (account equity, cash, positions, unrealized PnL, weights)
  - `get_risk_limits` (active risk guardrails)
  - `list_workflows_and_schedules` (saved workflows and schedule states)
  - `get_recent_receipts` (recent Decision Receipts)
  - `get_market_radar` (latest Market Radar briefing)
  - `get_guru_holdings` (curated SEC 13F guru list & holdings)
- **Provider-Agnostic Multi-Step Agent Loop (`backend/app/copilot/agent.py`):** Runs up to 4 ReAct iterations using strict JSON tool-call envelopes (`complete_json`) + concurrent `asyncio.gather` tool execution + final Markdown synthesis (`complete_text`), so every connected provider (Codex OAuth, OpenAI, Gemini, Claude, DeepSeek, GLM, Ollama, Self-Hosted, LiteLLM) can invoke live tools reliably regardless of vendor-specific function-calling wire differences.
- **UI Transparency & Persistence:** Every tool call is recorded as a `ToolCallTrace` (`tool`, `label`, `arguments`, `ok`, `summary`, `latency_ms`), persisted in SQLite `copilot_messages` (`tool_calls_json`, `skills_used_json`), exposed via `GET /api/v1/copilot/capabilities`, and displayed in a collapsible execution trace bar above each assistant Markdown answer card.

## Alternatives considered

1. **Vendor-specific native function calling per provider adapter:** Rejected for the initial architecture because SignalLoom supports 9 heterogeneous providers (including Codex Responses API, Anthropic `tool_use`, Gemini `functionDeclarations`, Ollama, and LiteLLM proxies like `solar-pro4` with inconsistent native tool schemas); a strict JSON tool-call protocol over `complete_json` works uniformly across all 9 providers today.
2. **Pre-fetching fixed context in Python without letting the model choose tools:** Rejected because users want a genuine agent that dynamically resolves symbols, inspects indicators, checks portfolio overlap, and pulls guru/radar data on demand in multiple steps.
3. **Allowing agent tools to submit orders or toggle schedules:** Rejected as a non-negotiable violation of `B.1` and `P.1`; all agent tools remain strictly read-only while state mutations continue through human-confirmed A2UI cards.

## Consequences

- `scripts/verify_invariants.py` (`B.1`) continues to enforce zero broker/execution/scheduler imports inside `backend/app/copilot/`.
- All financial calculations inside `get_technical_analysis` use exact `Decimal` (`G.6`).
- Additive SQLite columns (`tool_calls_json`, `skills_used_json`) migrate existing databases idempotently on startup.
