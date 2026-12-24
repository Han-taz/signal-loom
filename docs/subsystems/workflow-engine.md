# Subsystem: Workflow DAG Engine

Reference contract for `backend/app/workflow/`, executing visual and code-defined trading strategies identically across `BACKTEST`, `PAPER`, and `LIVE` modes.

## Graph schema contract

Every persisted strategy is a `WorkflowGraph` JSON object validated by Pydantic v2 (`extra="forbid"` on node configs, [D.2](../core-guidelines/data-exchange.md#d2)):

- `schema_version`: positive integer (initial version `1`).
- `id`, `name`, `execution_policy` (`AUTO` | `APPROVAL_REQUIRED` | `DRY_RUN`).
- `nodes[]`: `{ id, type, config, ui_position }` where `type` must exist in `NODE_REGISTRY` ([B.4](../core-guidelines/backend.md#b4)).
- `edges[]`: `{ id, source, source_handle, target, target_handle }`.

Every load rejects cyclic graphs and edges to missing nodes. Saving and patching also run the input checks below, so an incomplete workflow stored earlier can still be opened, but cannot be saved until it is complete.

## Input ports

Each node class declares `inputs` next to its config model. `port` is the config field that stores the upstream node ID, or a list of IDs when `many` is true. `GET /api/v1/workflows/node-types` serves them as `inputs: [{port, accepts, required, many}]` with `label_ko` and `label_en`.

`validate_workflow_semantics` requires that:

- every required input is connected to a node of an accepted type;
- every config reference has a matching edge, and every edge is used by an input;
- a condition reads an output its source provides (`value` from an indicator, `latest_close` from price data).

A required input whose config field is optional may stay unset when exactly one edge enters the node. A logic gate's `primary_node_id` is a choice among `source_node_ids`, not an input.

`WorkflowValidationError` responses keep `detail` as a list of English strings and add `errors: [{op_index, node_id, field, code, message_ko, message_en}]`. `op_index` is null when no patch operation caused the issue.

## Patch operations

`POST /api/v1/workflows/validate-patch` and the Copilot apply operations through `apply_workflow_patch` ([decision](../../.agents/notes/implemented/architecture/2026-12-24-workflow-editor-agent-tools.md)). A batch returns a valid candidate or raises; it never returns a partial result.

- `add_node`, `update_node_config`, `connect`, and `disconnect` write the reference and its edge together. A condition's `threshold` and `right_node_id` replace each other.
- `remove_node` reconnects consumers of a signal node to its own signal source. Conditions that read a removed indicator are removed too. A logic gate left with one source is replaced by it.
- Removal never changes what a logic gate trades. If the gate loses its main signal, another signal takes over only when it can buy, reads the same price data, and `bearish_policy` is not `primary_only`; a signal connected in the same batch needs the same symbol. A gate with `bearish_policy: none` is not replaced by a source that can sell. Otherwise the batch is rejected with `removal_changes_strategy`. The Studio refuses the same removals; both run [`gate_removal_cases.json`](../../backend/tests/fixtures/gate_removal_cases.json).
- Removal that leaves a sizer or order node without input is rejected with `removal_breaks_orders`, unless the batch reconnects or removes that node.
- `set_policy` only tightens unless the API caller sets `allow_policy_escalation`. The Copilot never sets it.
- `add_edge`, `remove_edge`, and `rewire_input` remain accepted with the same request shape.

## Strategy Studio

The guided builder and React Flow canvas edit one graph. Structured node fields update `config` immediately; the advanced JSON view is read-only. Saving and replaying serialize the same nodes, handles and edges.

The Studio's [sample resolver](../../frontend/src/lib/workflow-graph.ts) matches `ohlcv_data.symbol` and `rebalance_allocator.target_weights` by exchange and ticker. Missing samples, no symbols or mixed currencies disable replay. The chart and fills belong to the submitted graph and simulation settings; editing those inputs or loading another graph hides stale results, including responses that arrive after an edit. Scheduler runs use saved workflows, not unsaved edits or Studio samples.

### Shipped strategies

[`strategy-library.ts`](../../frontend/src/lib/strategy-library.ts) holds the preset library and [`recipes.ts`](../../frontend/src/lib/recipes.ts) the Easy Mode techniques. The preset picker groups them by category and searches names, summaries, markets and tickers. The original presets stay in `workflow-graph.ts`.

- Library presets start as `APPROVAL_REQUIRED` and use limit orders for US stocks. Their sizes fit the default risk limits on a 10,000,000 KRW / 10,000 USD account. `max_order_notional` also applies to sells, so a preset must leave room for its position to grow before the exit.
- Each summary states every period, threshold, exit and size in the graph.
- Easy Mode names a technique only while the rule matches it exactly. An edited rule shows as custom.
- Library stocks have generated sample prices for replay. Only the original presets' stocks replay on samples by default; other stocks use real daily bars. Real replay requests 120 days, or the longest lookback plus 60 up to 365.

The frontend tests write the shipped graphs and samples to `backend/tests/fixtures/`, and fail when those copies are stale. [`test_shipped_strategies.py`](../../backend/tests/test_shipped_strategies.py) replays them and checks buys, every promised exit and the default limits. After a deliberate change, run `pnpm --dir frontend test -u strategy-library`.

## Execution semantics

1. `WorkflowRunner` computes a deterministic topological order of `nodes`.
2. Each node receives an immutable `NodeContext` containing `run_id`, `mode`, `as_of_utc`, resolved upstream outputs, read-only market/portfolio accessors, and a node timeout budget.
3. Nodes emit typed `NodeOutput(data, signals, intents, telemetry)` and never invoke `BrokerAdapter.submit_order` directly ([B.1](../core-guidelines/backend.md#b1)).
4. Every node invocation writes a `NodeRunRecord` (inputs hash, outputs, latency, LLM token usage if applicable, errors) to the audit trail.
5. Collected `OrderIntent` values pass to `RiskManager` -> `ExecutionEngine` after graph evaluation (or at an explicit `risk_gate` / `order_intent` terminal node).

## Supported strategy families

- **Quantitative / Indicator:** `ohlcv_data` -> `indicator` (pure-`Decimal` SMA, EMA, RSI, momentum, Bollinger upper/lower/%B, MACD histogram, prior-bar Donchian high/low, rolling drawdown %, SMA disparity %, and ATR %) -> `condition_filter` -> `position_sizer` -> `order_intent`.
- **AI Research & Hybrid:** `ohlcv_data` -> (`indicator` -> `condition_filter` ->) `ai_signal` (OpenAI/LiteLLM-compatible `LLMClient`, deterministic in `BACKTEST`, fail-closed `neutral` on errors/low confidence, emits `NodeSignal` only per [B.1](../core-guidelines/backend.md#b1)) -> deterministic `position_sizer` -> `order_intent`. Selectable proxy models are discovered dynamically via `GET /api/v1/llm/models` (60s TTL cache, non-chat models filtered, fail-soft fallback) and exposed in both Easy Mode and the Expert `NodeInspector`. Natural-language stock/ETF discovery (`GET /api/v1/market/symbols/search`) combines a curated KR/US catalog with Korean chosung/theme matching and an optional fail-soft AI resolver strictly validated against `Symbol` schemas.
- **DCA / Portfolio Rebalancing:** `rebalance_allocator` (sell-before-buy target-weight drift rebalancing; takes no input and reads its own prices). Institutional SEC 13F-HR holdings tracking (`GET /api/v1/gurus`, `GET /api/v1/gurus/{guru_id}/holdings`) feeds `/gurus` copy-buys through standard `OrderIntent` submission and Top-5 portfolio copies through `rebalance_allocator` workflows ([13F Guru Tracker Agent Note](../../.agents/notes/implemented/feature/2026-12-18-sec-13f-guru-tracker.md)).
- **Hybrid & Custom:** Any combination above, optionally extended via future sandboxed `python_code` (`CodeNode`).

## Backtest replay parity (`backend/app/backtest/`)

- `BacktestBroker` implements `BrokerAdapter` with exact `Decimal` KR/US commission, sell transaction tax, and directional slippage.
- `BacktestEngine` replays bars chronologically through a point-in-time `HistoricalMarketDataProvider` (`bar.timestamp_utc <= as_of_utc`) and sends every emitted `OrderIntent` through `RiskManager` -> `ExecutionEngine`.
- Default fill timing is `next_open` (signal on bar `t` fills on bar `t+1` open) to prevent look-ahead bias; `same_close` requires explicit opt-in. An order filled or rejected at the next open stops reserving cash and shares before that bar's risk checks.
- Identical `(WorkflowGraph, bars, BacktestConfig)` inputs produce identical `fills`, `equity_curve`, and `BacktestMetrics`.

## Scheduled paper/live execution (`backend/app/scheduler/`)

- `StrategyScheduler` is owned by the FastAPI `lifespan` context ([B.3](../core-guidelines/backend.md#b3)) with per-schedule locks preventing overlapping ticks.
- `market_hours_only=True` checks `is_regular_market_open` in `Asia/Seoul` / `America/New_York` ([B.2](../core-guidelines/backend.md#b2)) before fetching quotes or running the DAG.
- `LiveBrokerMarketDataProvider` combines persisted `market_bars` history with live `BrokerAdapter.get_quote` snapshots.
- `ExecutionPolicy` strictly gates dispatch: `DRY_RUN` logs only, `APPROVAL_REQUIRED` alerts via `Notifier` without auto-submitting, and `AUTO` routes every `OrderIntent` through `ExecutionEngine.process_intent` ([B.1](../core-guidelines/backend.md#b1)).
