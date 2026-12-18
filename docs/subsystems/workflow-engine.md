# Subsystem: Workflow DAG Engine

Reference contract for `backend/app/workflow/`, executing visual and code-defined trading strategies identically across `BACKTEST`, `PAPER`, and `LIVE` modes.

## Graph schema contract

Every persisted strategy is a `WorkflowGraph` JSON object validated by Pydantic v2 (`extra="forbid"` on node configs, [D.2](../core-guidelines/data-exchange.md#d2)):

- `schema_version`: positive integer (initial version `1`).
- `id`, `name`, `execution_policy` (`AUTO` | `APPROVAL_REQUIRED` | `DRY_RUN`).
- `nodes[]`: `{ id, type, config, ui_position }` where `type` must exist in `NODE_REGISTRY` ([B.4](../core-guidelines/backend.md#b4)).
- `edges[]`: `{ id, source, source_handle, target, target_handle }`.

Load-time validation rejects cyclic graphs, missing node types, disconnected required inputs, and unknown config keys.

## Strategy Studio

The guided builder and React Flow canvas edit one graph. Structured node fields update `config` immediately; the advanced JSON view is read-only. Saving and replaying serialize the same nodes, handles and edges.

The Studio's [sample resolver](../../frontend/src/lib/workflow-graph.ts) matches `ohlcv_data.symbol` and `rebalance_allocator.target_weights` by exchange and ticker. Missing samples, no symbols or mixed currencies disable replay. The chart and fills belong to the submitted graph and simulation settings; editing those inputs or loading another graph hides stale results, including responses that arrive after an edit. Scheduler runs use saved workflows, not unsaved edits or Studio samples.

## Execution semantics

1. `WorkflowRunner` computes a deterministic topological order of `nodes`.
2. Each node receives an immutable `NodeContext` containing `run_id`, `mode`, `as_of_utc`, resolved upstream outputs, read-only market/portfolio accessors, and a node timeout budget.
3. Nodes emit typed `NodeOutput(data, signals, intents, telemetry)` and never invoke `BrokerAdapter.submit_order` directly ([B.1](../core-guidelines/backend.md#b1)).
4. Every node invocation writes a `NodeRunRecord` (inputs hash, outputs, latency, LLM token usage if applicable, errors) to the audit trail.
5. Collected `OrderIntent` values pass to `RiskManager` -> `ExecutionEngine` after graph evaluation (or at an explicit `risk_gate` / `order_intent` terminal node).

## Supported strategy families

- **Quantitative / Indicator:** `ohlcv_data` -> `indicator` (pure-`Decimal` SMA, EMA, RSI, momentum, Bollinger upper/lower/%B, MACD histogram, prior-bar Donchian high/low, rolling drawdown %, SMA disparity %, and ATR %) -> `condition_filter` -> `position_sizer` -> `order_intent`.
- **AI Research & Hybrid:** `ohlcv_data` -> (`indicator` -> `condition_filter` ->) `ai_signal` (OpenAI/LiteLLM-compatible `LLMClient`, deterministic in `BACKTEST`, fail-closed `neutral` on errors/low confidence, emits `NodeSignal` only per [B.1](../core-guidelines/backend.md#b1)) -> deterministic `position_sizer` -> `order_intent`. Selectable proxy models are discovered dynamically via `GET /api/v1/llm/models` (60s TTL cache, non-chat models filtered, fail-soft fallback) and exposed in both Easy Mode and the Expert `NodeInspector`. Natural-language stock/ETF discovery (`GET /api/v1/market/symbols/search`) combines a curated KR/US catalog with Korean chosung/theme matching and an optional fail-soft AI resolver strictly validated against `Symbol` schemas.
- **DCA / Portfolio Rebalancing:** `ohlcv_data` (multi-symbol) -> `rebalance_allocator` (sell-before-buy target-weight drift rebalancing). Institutional SEC 13F-HR holdings tracking (`GET /api/v1/gurus`, `GET /api/v1/gurus/{guru_id}/holdings`) feeds `/gurus` copy-buys through standard `OrderIntent` submission and Top-5 portfolio copies through `rebalance_allocator` workflows ([13F Guru Tracker Agent Note](../../.agents/notes/implemented/feature/2026-12-18-sec-13f-guru-tracker.md)).
- **Hybrid & Custom:** Any combination above, optionally extended via future sandboxed `python_code` (`CodeNode`).

## Backtest replay parity (`backend/app/backtest/`)

- `BacktestBroker` implements `BrokerAdapter` with exact `Decimal` KR/US commission, sell transaction tax, and directional slippage.
- `BacktestEngine` replays bars chronologically through a point-in-time `HistoricalMarketDataProvider` (`bar.timestamp_utc <= as_of_utc`) and sends every emitted `OrderIntent` through `RiskManager` -> `ExecutionEngine`.
- Default fill timing is `next_open` (signal on bar `t` fills on bar `t+1` open) to prevent look-ahead bias; `same_close` requires explicit opt-in.
- Identical `(WorkflowGraph, bars, BacktestConfig)` inputs produce identical `fills`, `equity_curve`, and `BacktestMetrics`.

## Scheduled paper/live execution (`backend/app/scheduler/`)

- `StrategyScheduler` is owned by the FastAPI `lifespan` context ([B.3](../core-guidelines/backend.md#b3)) with per-schedule locks preventing overlapping ticks.
- `market_hours_only=True` checks `is_regular_market_open` in `Asia/Seoul` / `America/New_York` ([B.2](../core-guidelines/backend.md#b2)) before fetching quotes or running the DAG.
- `LiveBrokerMarketDataProvider` combines persisted `market_bars` history with live `BrokerAdapter.get_quote` snapshots.
- `ExecutionPolicy` strictly gates dispatch: `DRY_RUN` logs only, `APPROVAL_REQUIRED` alerts via `Notifier` without auto-submitting, and `AUTO` routes every `OrderIntent` through `ExecutionEngine.process_intent` ([B.1](../core-guidelines/backend.md#b1)).
