# SignalLoom

**Weave quant indicators, AI agents, and deterministic risk guardrails into live stock trading workflows.**

SignalLoom is an open-source stock auto-trading platform that unifies **visual node-based workflows**, **Python code plugins**, **quantitative backtesting**, **multi-agent AI research**, and **portfolio rebalancing** behind a single deterministic execution & risk engine.

> Built-in **Korea Investment & Securities (KIS Developers)** adapter for **KR & US equities** (Paper & Live), with a broker-agnostic adapter architecture designed to extend to IBKR, Meritz, Kiwoom, LS, and more.

---

## Core Design Principles

1. **4-in-1 Strategy Paradigm** — Compose quantitative indicators, multi-agent AI analysis/debate, DCA & target-weight rebalancing, or hybrid strategies as a unified DAG workflow (`@xyflow/react` visual studio + Python `CodeNode`).
2. **Deterministic Risk Wall** — AI agents and strategy nodes only emit `OrderIntent`. Every order must pass through `RiskManager` (position limits, daily loss cap, MDD circuit breaker, idempotency key, kill switch, optional human approval) before hitting any broker.
3. **Backtest · Paper · Live Parity** — Run the exact same strategy graph across historical backtests, KIS paper trading, and KIS live trading by swapping only the broker adapter.
4. **Broker-Agnostic Architecture** — Starts with a production-grade KIS adapter (persistent OAuth token cache, 2/20 TPS async token-bucket rate limiter, KR/US exchange normalization, WebSocket real-time feed) while keeping strategy logic cleanly decoupled.

---

## Tech Stack

- **Backend:** Python 3.12+, FastAPI, Pydantic v2, SQLAlchemy (Async, SQLite WAL / PostgreSQL), httpx, WebSockets
- **Frontend:** Next.js (App Router), TypeScript, Tailwind CSS, `@xyflow/react`, TradingView Lightweight Charts
- **Broker (Phase 1):** Korea Investment & Securities (KIS Developers) — KR & US stocks (Paper + Live)
- **Notifications:** Telegram / Mattermost

---

## Roadmap

- [x] **Phase 0:** System Architecture & Agent Harness ([docs/architecture.md](./docs/architecture.md), [AGENTS.md](./AGENTS.md))
- [x] **Phase 1 (MVP):** Monorepo scaffold, `KISAdapter` (KR/US Paper & Live), `RiskManager` + Kill Switch, Telegram/Mattermost alerts, SignalLoom Design System & monitoring dashboard
- [ ] **Phase 2:** DAG Workflow Engine + Visual Node Strategy Editor (`@xyflow/react`) + `CodeNode`
- [ ] **Phase 3:** Event-driven Backtest Engine (KR/US fee, tax & slippage models) + performance reports
- [ ] **Phase 4:** Multi-Agent AI Nodes (analyst debate, news/fundamental tools), Human-in-the-Loop approval, additional broker adapters (IBKR, etc.)

---

## Documentation

- [AGENTS.md](./AGENTS.md) — Agent standing orders & trading safety invariants
- [Architecture Overview](./docs/architecture.md)
- [Deployment Guide (Docker / GHCR / Tailscale)](./docs/deployment.md)
- [Deterministic Verification Policy](./docs/verification.md)
- [Core Coding Guidelines](./docs/core-guidelines/README.md)
- [Defensive Patterns (Review Checklist)](./docs/defensive-patterns/README.md)
- [Documentation Standard](./docs/AGENTS.md)

---

## Disclaimer

This software is for educational, research, and personal automation purposes only. It is **not** financial advice. Automated trading involves substantial risk of financial loss. Always validate strategies thoroughly in backtesting and paper trading before enabling live execution.

## License

[MIT](./LICENSE)
