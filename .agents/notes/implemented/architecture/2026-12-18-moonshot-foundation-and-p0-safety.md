# Agent Note: Moonshot shared foundations and P0 execution safety core

Status: implemented

## Problem

Pre-live codebase auditing reproduced critical real-money safety and replay accuracy gaps while designing SignalLoom's seven Moonshot capabilities (Market Radar, Parallel Universe, Strategy DNA, Shadow Arena, Risk X-Ray, Sleep Mode, and Smart Money Time Machine):

1. KIS account snapshots reported `daily_pnl = 0` and `peak_equity = total_equity` on every poll, disabling `RiskManager` daily-loss and max-drawdown circuit breakers.
2. `RiskManager` ignored in-flight open orders and unchecked market `reference_price` values, allowing concurrent buys to exceed symbol weight/cash caps or mispriced market orders to bypass notional limits.
3. Execution reconciliation missed `pending_submit` rows, misclassified partial-fill-plus-cancel KIS rows as `FILLED`, truncated fractional wire quantities (`1.9` -> `1`), allowed `AUTO` schedules to bypass `APPROVAL_REQUIRED` graphs, and let retried failed approvals mark `APPROVED` against a `REJECTED` order.
4. `AISignalNode` inverted bullish entries into full-position liquidations when an AI guard disagreed, and `BacktestEngine` excluded buy-side commission from round-trip realized PnL, allowed limit slippage past limit prices, re-evaluated stale symbols on cross-market timestamps, and silently dropped 64-char `run_id` suffixes.
5. Without shared `DecisionReceipt`, `EvidenceSnapshot`, `StrategySpec`, `logic_gate`, and `position_guard` contracts, parallel Moonshot features would fork SQLite schemas and UI components.

## Decision

Introduce a unified Wave 0 foundation before parallel Moonshot feature delivery:

- **Persisted risk state (`backend/app/engine/risk_state.py`, `backend/app/db/store.py`):** Persist `equity_high_water_marks` per `(mode, currency)` with exchange-local date rollover (KST/ET) and hydrate `daily_pnl` / `peak_equity` before `RiskManager` evaluation; reserve open-order exposure under `ExecutionEngine._submit_lock`; verify market order `reference_price` against broker quotes when live quotes are available.
- **Order & scheduler hardening (`backend/app/domain/models.py`, `backend/app/brokers/kis/adapter.py`, `backend/app/engine/execution.py`, `backend/app/scheduler/service.py`):** Enforce integer share quantities on KRX/US spot orders, classify cancelled partial fills as `CANCELLED`, include `pending_submit` in reconciliation, prevent over-fill reconciliation corruption, reject approval retries on already-rejected orders, and take the stricter of graph and schedule `ExecutionPolicy`.
- **Backtest parity fixes (`backend/app/backtest/`):** Allocate proportional buy-side commission into `realized_pnl`, clamp limit fill prices strictly within `limit_price`, skip workflow evaluation on timestamps where no referenced symbol has a new bar, keep step `run_id` within 64 chars, track `Position.high_watermark` and stop-loss cooldowns, and add `BacktestBroker.from_persisted_state()` and `BacktestConfig.evaluation_start_utc`.
- **Canonical Moonshot primitives (`backend/app/domain/receipts.py`, `backend/app/workflow/strategy_spec.py`, `backend/app/workflow/nodes.py`, `backend/app/market/symbols.py`):** Define frozen Pydantic v2 `DecisionReceipt`, `EvidenceSnapshot`, and `StrategySpec` IR; register deterministic `logic_gate` (AND/OR) and `position_guard` (stop-loss, take-profit, trailing stop, cooldown) nodes; default `AISignalConfig.non_inverting = True`; add `tranche_of_equity` sizing; enrich `SYMBOL_CATALOG` with cross-border `theme_id`, `leverage_factor`, and `underlying_currency`.

## Alternatives considered

- **Fix P0 bugs separately after building Moonshot features:** Rejected because Risk X-Ray, Strategy DNA, Shadow Arena, Parallel Universe, and Sleep Mode all build directly on accurate high-water marks, non-inverting AI guards, `position_guard`, `DecisionReceipt`, and accurate backtest PnL.
- **Let each Moonshot own its own SQLite receipt and evidence tables:** Rejected because duplicate schemas fragment audit queries and force multiple UI drawers instead of one shared `DecisionReceiptDrawer`.
- **Allow LLM or UI workflows to emit raw Python or arbitrary graph JSON instead of `StrategySpec`:** Rejected because typed bounded Pydantic IR guarantees deterministic compilation, parameter perturbation, and domain-bound rejection proofs.

## Consequences

- Every broker order and backtest now enforces persisted daily-loss/MDD limits, open-order exposure reservations, integer wire quantities, and exact fee-inclusive PnL.
- Seven parallel Moonshot feature tracks can build against stable, conflict-free shared contracts without duplicating SQLite tables or workflow node semantics.
- Existing tests and API clients remain backward-compatible because all new model fields and SQLite columns carry safe defaults.
