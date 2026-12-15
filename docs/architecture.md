# SignalLoom Architecture

SignalLoom is a modular stock auto-trading platform for KR and US equities. It unifies visual node workflows, Python code plugins, quantitative backtesting, multi-agent AI research, and portfolio rebalancing behind a single deterministic risk and execution pipeline.

For decision rationale and rejected alternatives (such as broker selection), see [.agents/notes/implemented/architecture/2026-12-13-kis-broker-and-unified-workflow.md](../.agents/notes/implemented/architecture/2026-12-13-kis-broker-and-unified-workflow.md). For per-subsystem contracts and data models, see [subsystems/](subsystems/README.md).

## System layers

```mermaid
flowchart TB
    subgraph UI["Frontend (Next.js App Router + TypeScript)"]
        DASH["Monitoring Dashboard<br/>(Positions, PnL, Orders, Kill Switch)"]
        EDITOR["Visual Strategy Studio<br/>(@xyflow/react)"]
        BTUI["Backtest & Audit Log Viewer<br/>(Lightweight Charts)"]
    end

    subgraph API["Backend API (Python 3.12+ / FastAPI)"]
        REST["REST API & WebSocket/SSE Push"]
        SCHED["Market-Aware Scheduler & Event Bus"]
    end

    subgraph ENGINE["Core Trading Engine"]
        DAG["Workflow DAG Executor<br/>(Quant / AI Agent / Rebalance / CodeNode)"]
        BT["Backtest Simulator<br/>(KR/US Fee, Tax, Slippage)"]
        RISK["Deterministic RiskManager<br/>(Limits, Whitelist, Kill Switch)"]
        EXEC["ExecutionEngine<br/>(Idempotency, Order State Machine)"]
    end

    subgraph BROKER["Broker Adapter Layer"]
        IFACE["BrokerAdapter Protocol"]
        KIS["KISAdapter (KR + US Paper/Live)"]
        SIM["BacktestBroker"]
    end

    subgraph STORE["Persistence & External Services"]
        DB["SQLite (WAL) / PostgreSQL"]
        MKT["OHLCV Cache (Parquet)"]
        LLM["LLM Providers"]
        NOTI["Telegram / Mattermost Notifier"]
    end

    UI <--> REST
    REST --> SCHED
    SCHED --> DAG
    DAG <--> LLM
    DAG --> BT
    DAG -->|"OrderIntent"| RISK
    RISK -->|"ApprovedOrder"| EXEC
    EXEC --> IFACE
    IFACE --> KIS
    IFACE --> SIM
    KIS -->|"Quotes / Fills"| SCHED
    EXEC --> DB
    DAG --> DB
    BT --> MKT
    EXEC --> NOTI
    RISK --> NOTI
```

## Core architectural seams

1. **Unified Workflow Runtime (`backend/app/workflow/`):** Executes a validated `WorkflowGraph` JSON DAG produced either by the Next.js `@xyflow/react` studio or checked-in strategy definitions. Every strategy paradigm (technical indicators, multi-agent AI debate, DCA/rebalancing, hybrid, or custom `CodeNode`) runs through the same node registry and produces typed outputs plus persistent execution traces. See [subsystems/workflow-engine.md](subsystems/workflow-engine.md).
2. **Deterministic Risk & Execution Core (`backend/app/engine/`):** Acts as an unbypassable barrier between strategy intent and real capital. Strategies emit `OrderIntent`; `RiskManager` validates hard limits, market hours, and Kill Switch state; `ExecutionEngine` assigns an idempotency key, persists order state, submits through `BrokerAdapter`, and reconciles fills. See [subsystems/risk-and-execution.md](subsystems/risk-and-execution.md).
3. **Broker Abstraction (`backend/app/brokers/`):** Defines a narrow `BrokerAdapter` protocol over domain types (`Symbol`, `Exchange`, `Quote`, `Balance`, `Position`, `OrderRequest`, `OrderResult`). The primary implementation is `KISAdapter` for Korea Investment & Securities (KR and US equities, Paper and Live). See [subsystems/broker-kis.md](subsystems/broker-kis.md).
4. **Backtest / Paper / Live Parity:** The workflow executor and risk manager run unmodified across three execution modes:
   - `backtest`: replays historical OHLCV bars into `BacktestBroker` with explicit KR/US fee, tax, and slippage models.
   - `kis_paper`: executes against KIS paper servers (`openapivts:29443`) under strict 2 TPS throttling.
   - `kis_live`: executes against KIS production servers (`openapi:9443`) only when explicit dual-opt-in configuration is enabled.
5. **Frontend & Operations (`frontend/` + `notifications/`):** Next.js provides the monitoring dashboard, Kill Switch controls, backtest visual reports, audit log inspection, and visual node editor. Telegram/Mattermost adapters deliver trade alerts, risk rejections, and optional human-in-the-loop order approvals.

## Target monorepo layout

```text
signal-loom/
├── AGENTS.md
├── CLAUDE.md -> AGENTS.md
├── CONTRIBUTING.md
├── docs/
│   ├── AGENTS.md
│   ├── architecture.md
│   ├── development.md
│   ├── testing.md
│   ├── glossary.md
│   ├── core-guidelines/
│   ├── defensive-patterns/
│   ├── subsystems/
│   ├── cookbook/
│   └── postmortem/
├── .agents/notes/
├── scripts/
├── backend/
│   ├── app/
│   │   ├── domain/
│   │   ├── brokers/
│   │   ├── engine/
│   │   ├── workflow/
│   │   ├── notifications/
│   │   ├── db/
│   │   └── api/
│   └── tests/
└── frontend/
    └── src/
```

## Extension points

- **Adding a workflow node:** Register a node class implementing the `WorkflowNode` protocol in the node registry and add its matching frontend node metadata ([cookbook/README.md](cookbook/README.md)).
- **Adding a broker adapter:** Implement `BrokerAdapter` under `backend/app/brokers/<broker>/`, translating all vendor codes and errors into domain types at the adapter boundary ([G.4](core-guidelines/general.md#g4), [B.4](core-guidelines/backend.md#b4)).
- **Adding a risk rule:** Implement a stateless `RiskRule` check in `backend/app/engine/risk.py` and add a rejection test proving unsafe orders fail closed ([docs/testing.md](testing.md)).
