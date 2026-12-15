# Agent Note: Workflow DAG runtime and deterministic replay backtester

Status: implemented

## Problem

Phase 1 delivered the deterministic `RiskManager`, idempotent `ExecutionEngine`, KIS Paper/Live broker adapter, Mattermost alerts, and monitoring dashboard, but had no strategy execution engine or historical backtester. Running visual node graphs (`@xyflow/react`), quantitative indicators, and portfolio rebalancing identically across `BACKTEST`, `PAPER`, and `LIVE` requires a unified DAG runtime plus a broker-parity historical simulator free of look-ahead bias and binary float drift.

## Decision

1. **Unified `WorkflowGraph` DAG runtime (`backend/app/workflow/`):**
   - `WorkflowGraph` validates unique IDs, no dangling edges or self-loops, max node count (`<= 64`), and DAG acyclicity via deterministic lexicographically tie-broken Kahn topological sort.
   - All nodes register via `@register_node` in `NODE_REGISTRY` ([B.4](../../../../docs/core-guidelines/backend.md#b4)) with strict Pydantic v2 `extra="forbid"` config models (`ohlcv_data`, `indicator`, `condition_filter`, `position_sizer`, `order_intent`, `rebalance_allocator`).
   - `WorkflowRunner` enforces per-node `asyncio.timeout`, hashes inputs deterministically, records `NodeRunRecord` traces, and emits `OrderIntent` values without ever calling `BrokerAdapter` directly ([B.1](../../../../docs/core-guidelines/backend.md#b1)).
2. **True Backtest / Paper / Live parity (`backend/app/backtest/`):**
   - `BacktestBroker` implements `BrokerAdapter` (registered as `"backtest"`) with exact `Decimal` KR/US commission, sell-side transaction tax, and directional slippage.
   - `BacktestEngine` replays chronological OHLCV bars through a point-in-time `HistoricalMarketDataProvider` (strictly rejecting bars with `timestamp_utc > as_of_utc`) and routes every workflow-emitted `OrderIntent` through the real `RiskManager` and `ExecutionEngine` backed by an isolated in-memory `StateStore`.
   - Default fill timing is `next_open` (bar `t` signal executes at bar `t+1` open) to prevent look-ahead bias; `same_close` is available only via explicit config opt-in.
3. **Persistence & API surface:**
   - Extend `StateStore` with `workflows` and `workflow_runs` tables and expose `/api/v1/workflows`, `/api/v1/workflows/node-types`, and `/api/v1/backtests/run`.
   - Extend `scripts/verify_invariants.py` (`FINANCIAL_DIRS`) to enforce `Decimal`-only financial fields ([G.6](../../../../docs/core-guidelines/general.md#g6)) across `workflow/` and `backtest/`.

## Alternatives considered

- **Separate vectorized pandas/numpy backtester:** Rejected because vectorized array scripts diverge from live order-by-order `RiskManager` rules (position weight limits, daily loss, drawdown, Kill Switch, cash accounting) and introduce binary `float64` rounding drift prohibited by [G.6](../../../../docs/core-guidelines/general.md#g6).
- **Executing `OrderIntent` directly inside `BacktestEngine` without `ExecutionEngine`:** Rejected because skipping `ExecutionEngine` leaves idempotency keys, rejection audit records, and `RiskManager` interactions untested during backtests.
- **Allowing `same_close` as the default fill model:** Rejected because filling on the same bar close that generated an indicator signal introduces look-ahead bias and inflates backtest returns.

## Consequences

- **Bought:** Bit-for-bit deterministic replay across repeated runs, zero look-ahead bias by construction, shared `RiskManager` + `ExecutionEngine` behavior across `BACKTEST`/`PAPER`/`LIVE`, and JSON-schema node introspection ready for the Phase 2B React Flow strategy studio.
- **Cost:** Event-driven `Decimal` replay is slower than vectorized numpy over millions of tick bars (acceptable for daily/intraday multi-year equity strategies; heavy parameter sweeps can fan out across worker processes later).
