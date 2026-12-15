# Agent Note: Market-aware scheduler and paper auto-trading execution loop

Status: implemented

## Problem

Phase 2A and 2B delivered the Workflow DAG runtime, deterministic backtester, and React Flow studio, but workflows could only be simulated against supplied historical bars. Automated paper/live trading requires a structured async scheduler owned by the FastAPI lifespan ([B.3](../../../../docs/core-guidelines/backend.md#b3)) that evaluates saved workflows on a cadence during KR/US regular market hours ([B.2](../../../../docs/core-guidelines/backend.md#b2)), persists rolling live OHLCV bar snapshots, honors `ExecutionPolicy` (`DRY_RUN` / `APPROVAL_REQUIRED` / `AUTO`), routes all orders strictly through `RiskManager` -> `ExecutionEngine` ([B.1](../../../../docs/core-guidelines/backend.md#b1)), and notifies Mattermost.

## Decision

1. **Lifespan-owned `StrategyScheduler` (`backend/app/scheduler/`):**
   - Owns a single background tick loop (`_stop_event` + `_task`) started and cancelled cleanly inside FastAPI's `lifespan` context ([B.3](../../../../docs/core-guidelines/backend.md#b3)).
   - Guards each schedule with a per-schedule `asyncio.Lock` so slow broker quote fetches never overlap duplicate runs of the same strategy.
   - Enforces regular trading hours via `is_regular_market_open` (`Asia/Seoul` for KRX/NXT, `America/New_York` for US exchanges) when `market_hours_only=True`, skipping off-hours ticks without wasting KIS TPS quota.
2. **Durable live quote bar cache (`market_bars` table + `LiveBrokerMarketDataProvider`):**
   - On each run, `LiveBrokerMarketDataProvider` loads prior cached bars `<= as_of_utc` from SQLite WAL, fetches the current `Quote` via `BrokerAdapter.get_quote`, persists a timestamped `OHLCVBar`, and exposes the chronological window to workflow indicator nodes.
3. **Strict `ExecutionPolicy` & Kill Switch gating:**
   - `DRY_RUN`: evaluates DAG and records emitted intents without ever invoking `ExecutionEngine`.
   - `APPROVAL_REQUIRED`: records emitted intents and sends a Mattermost approval alert without auto-submitting.
   - `AUTO`: re-checks persisted Kill Switch fail-closed and passes each `OrderIntent` to `ExecutionEngine.process_intent` (never calling `BrokerAdapter.submit_order` directly).
4. **Static gate extension:** Added `"scheduler"` to `FINANCIAL_DIRS` in `scripts/verify_invariants.py`.

## Alternatives considered

- **External OS cron / launchd calling HTTP endpoints:** Rejected because external cron jobs lose per-schedule overlap locking, lack unified audit logging in `workflow_runs`, and complicate Docker deployment portability.
- **Third-party Celery/Redis or APScheduler dependency:** Rejected for Phase 2C because SignalLoom runs as a single self-hosted container with SQLite WAL; a structured `asyncio` lifespan loop with persisted `strategy_schedules` avoids an extra broker/database operational dependency while remaining 100% deterministic in tests.
- **Auto-executing `APPROVAL_REQUIRED` after a timeout:** Rejected because silent fallback from human approval to autonomous order submission violates capital safety.

## Consequences

- **Bought:** Zero extra infrastructure dependencies, clean shutdown without leaked tasks, DST-safe KR/US market-hours gating, durable quote history accumulation for indicators, and safe `DRY_RUN` / `APPROVAL_REQUIRED` / `AUTO` operator controls.
- **Cost:** Single-process scheduling assumes one backend container instance per SQLite database (matching our Docker Compose deployment model).
