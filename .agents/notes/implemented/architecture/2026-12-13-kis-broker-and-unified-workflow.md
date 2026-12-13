# Agent Note: KIS primary broker and unified 4-in-1 workflow architecture

Status: implemented

## Problem

SignalLoom must support Korean and US stock auto-trading reliably over multi-year operation while accommodating four distinct strategy styles (quantitative indicators, multi-agent AI research, DCA/portfolio rebalancing, and hybrid strategies) plus both visual node editing and Python code extensibility. Choosing the wrong primary broker or coupling strategies directly to broker APIs or LLM outputs creates high operational and financial risk.

## Decision

1. **Primary broker adapter: Korea Investment & Securities (KIS Developers).** SignalLoom implements `KISAdapter` first for KR and US equities across both `PAPER` and `LIVE` modes, isolated behind a broker-agnostic `BrokerAdapter` protocol.
2. **Unified DAG workflow + deterministic risk wall.** All four strategy styles compile to a versioned `WorkflowGraph` JSON DAG executed by `WorkflowRunner` (with `CodeNode` for Python extensions). Strategies and AI nodes emit `Signal` or `OrderIntent` only; every order passes through `RiskManager` -> `ExecutionEngine` -> `BrokerAdapter`.
3. **Tech stack:** Python 3.12+ (FastAPI, Pydantic v2, SQLAlchemy async, SQLite WAL -> PostgreSQL) for the trading core and Next.js (App Router, TypeScript, `@xyflow/react`) for the monitoring dashboard and visual strategy studio.
4. **Harness-first documentation:** Repository conventions live under `AGENTS.md`, numbered `docs/core-guidelines/`, artifact-scoped `docs/defensive-patterns/`, `docs/subsystems/`, and `.agents/notes/`, mechanically verified by `scripts/verify_docs.py`.

## Alternatives considered

- **Mirae Asset Securities as primary broker:** Rejected because Mirae Asset does not provide an official public retail stock Open API / REST API (legacy `AnyLink` ended new sign-ups in 2017; `DIGITAL X` is crypto-only).
- **Meritz Securities as primary broker:** Rejected for Phase 1 despite competitive US equity fees because Meritz Open API provides no paper-trading environment (connecting directly to live capital) and requires extra 2-step `confirm_token` / `mac_address` handling. Meritz remains a candidate secondary adapter once strategies are mature.
- **Kiwoom REST API or LS Open API as primary broker:** Rejected for Phase 1 because Kiwoom REST has stricter live/paper rate limits (5 TPS live / 1 TPS paper vs KIS 20 TPS live / 2 TPS paper) and LS has a smaller general-equities open-source ecosystem than KIS. Both remain straightforward future `BrokerAdapter` implementations.
- **IBKR or Alpaca as sole US broker:** Rejected for Phase 1 because Alpaca has practical onboarding constraints for Korean residents, while IBKR requires manual Korean overseas capital-gains tax filing and international wire transfers. IBKR is planned as an optional Phase 4 adapter for high-frequency or global users.
- **Allowing AI agents to call broker order tools directly:** Rejected because LLM hallucinations or prompt injection from market news could submit unintended live orders.

## Consequences

- **Bought:** Safe paper-trading validation for both KR and US stocks from Day 1, high live TPS headroom (20 TPS), Korean tax-filing convenience, strong KIS ecosystem documentation, and clean portability to future brokers.
- **Cost:** KIS paper trading is capped at 2 TPS (requiring an internal async Token-Bucket limiter from Day 1), KIS OAuth tokens require persistent caching to avoid daily issuance bans, and US equity default commissions on KIS require applying a fee-discount account event for frequent trading.
