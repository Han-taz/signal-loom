# Agent Note: Strategy DNA Compiler, Deterministic Robustness Guard, and Natural-Language Refinement

Status: implemented

## Problem

Retail users struggle to translate natural-language trading ideas ("buy NVIDIA in 10% tranches on a -5% dip only when S&P500 is above its 200-day moving average, with -7% stop-loss and +15% take-profit") into validated multi-node `WorkflowGraph` DAGs without manually wiring nodes or inadvertently building overfitted rules that collapse out-of-sample. Letting an LLM directly output arbitrary executable graphs or order parameters would violate SignalLoom's trading safety invariants ([B.1](../../../../docs/core-guidelines/backend.md#b1), [G.5](../../../../docs/core-guidelines/general.md#g5), [G.8](../../../../docs/core-guidelines/general.md#g8)).

## Decision

SignalLoom introduces **Strategy DNA** as a deterministic three-stage pipeline isolated behind standalone backend modules, a standalone FastAPI router, and Astryx-based frontend components:

1. **Deterministic Compiler (`backend/app/workflow/compiler.py`):**
   - `compile_strategy_spec(spec)` deterministically compiles a schema-bounded `StrategySpec` into a validated `WorkflowGraph` (including `ohlcv_data`, `indicator`, `condition_filter`, optional benchmark `regime_filter` + `logic_gate`, optional non-inverting `ai_signal`, optional `position_guard`, `position_sizer` supporting `percent_of_equity`/`tranche_of_equity`/`fixed_qty`, and `order_intent`) with deterministic React Flow `ui_position` coordinates and `validate_graph_nodes` verification.
   - `decompile_workflow_to_spec(graph)` provides a deterministic inverse so manual edits to compiled graphs round-trip back into `StrategySpec`.
   - `compute_required_warmup(spec)` computes exact indicator warmup bars (e.g., 200 for `SMA(200)` regime filter, +1 for crossings, RSI, ATR, Donchian), and `perturb_strategy_spec(spec)` generates up to 6 bounded ±20% neighbor variants.

2. **Natural-Language Parser & Refiner (`backend/app/workflow/dna_parser.py`):**
   - `StrategyDNAService` optionally invokes an OpenAI/LiteLLM JSON completion endpoint and validates the output strictly through `StrategySpec`, clamping any prompt-injected `execution_policy="AUTO"` down to `APPROVAL_REQUIRED` with an explicit warning.
   - When no LLM is configured, unreachable, or returns invalid JSON, compilation fails soft cleanly to `parse_korean_rule_fallback(prompt)` (resolving KR/US tickers via `search_symbol_catalog_page`, rejecting leverage/shorting, unsupported indicators, and US market orders with HTTP `422`, and returning clickable starter suggestions on unparseable prose).
   - `refine_strategy_spec` applies structured Korean follow-up edits (regime filter, stop-loss, take-profit, trailing stop, tranche buying) and returns exact `StrategyDnaDiffItem` before/after pills.

3. **Deterministic 120-Day Verification & Overfitting Guard (`backend/app/backtest/robustness.py`):**
   - `evaluate_strategy_robustness` runs exact `Decimal` backtests via `BacktestEngine`: full evaluation window, 60% In-Sample vs 40% Out-of-Sample split (using `BacktestConfig.evaluation_start_utc` to preserve full indicator warmup), up to 6 ±20% parameter perturbations, and an identical-`FeeModel` Buy-and-Hold benchmark.
   - Classifies every strategy transparently into `robust`, `caution`, or `overfit_risk` with zero LLM-as-judge logic, plus deterministic Korean diagnostics and 1-click `SuggestedRefinement` chips.

4. **Standalone API & Frontend Studio Modules:**
   - `backend/app/api/dna_routes.py` exposes `POST /api/v1/strategy-dna/compile`, `/refine`, and `/verify` (auto-fetching `min(365, 120 + warmup)` bars from `container.market_data` with fail-soft `data_source="sample"` degradation when broker bars are unavailable).
   - `frontend/src/lib/strategy-dna-schemas.ts`, `frontend/src/lib/strategy-dna-api.ts`, `frontend/src/components/studio/StrategyDnaBar.tsx`, and `frontend/src/components/studio/RobustnessCard.tsx` validate all payloads with Zod (`DecimalStringSchema`) and render strictly using `@astryxdesign/core/*` and SignalLoom semantic CSS tokens ([F.3](../../../../docs/core-guidelines/frontend.md#f3)).

## Alternatives considered

- **Direct LLM-to-WorkflowGraph JSON generation:** Rejected because LLMs frequently emit dangling edges, cycles, uncalibrated lookbacks, invalid indicator configs, or `execution_policy="AUTO"`. Compiling through `StrategySpec` makes invalid graphs unrepresentable ([G.5](../../../../docs/core-guidelines/general.md#g5)) and guarantees lossless round-tripping and bounded perturbations.
- **LLM-as-judge overfitting grading:** Rejected as a direct violation of [G.8](../../../../docs/core-guidelines/general.md#g8). Deterministic IS/OOS splits, ±20% neighbor stability ratios, and exact `Decimal` Buy-and-Hold comparisons are reproducible, auditable, and testable.
- **Hard-failing `/compile` or `/verify` when LiteLLM or KIS historical bars are offline:** Rejected because local self-hosted setups often start without an LLM proxy or live KIS credentials. Failing soft to `rule_fallback` and clearly labeled `data_source="sample"` preserves usability while keeping provenance explicit.

## Consequences

- Users can author, refine, and robustness-check multi-node strategies in plain Korean with zero manual DAG wiring while preserving `APPROVAL_REQUIRED` and `OrderIntent`-only safety boundaries.
- Every Strategy DNA feature is isolated into standalone modules ready for Wave 3 wiring into `main.py` and `StudioClient.tsx` with zero merge conflicts.
- Any future indicator or guard added to `StrategySpec` must also be handled in `compiler.py` (`compile_strategy_spec`, `decompile_workflow_to_spec`, `compute_required_warmup`) and covered in `backend/tests/test_strategy_dna.py`.
