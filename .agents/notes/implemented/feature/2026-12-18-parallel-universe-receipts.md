# Agent Note: Parallel Universe — DecisionReceipts and Counterfactual Replay Engine

Status: implemented

## Problem

Automated trading users face two recurring trust gaps:

1. **Silent non-trades.** When a scheduled strategy runs and places no order, users cannot see whether indicators missed their threshold, an AI guard vetoed entry, position sizing rounded to zero, or `RiskManager` blocked the intent.
2. **Unmeasured human intervention cost.** When users pause schedules, decline approval requests, activate the Kill Switch, or place manual orders, they have no factual way to compare their observed account curve against an uninterrupted replay of the exact same strategy over the same historical bars.

## Decision

SignalLoom implements the **Parallel Universe** subsystem across four isolated layers that preserve all trading safety invariants ([B.1](../../../../docs/core-guidelines/backend.md#b1), [B.2](../../../../docs/core-guidelines/backend.md#b2), [G.6](../../../../docs/core-guidelines/general.md#g6), [F.3](../../../../docs/core-guidelines/frontend.md#f3)):

1. **Deterministic receipt builders** ([receipt_builder.py](../../../../backend/app/engine/receipt_builder.py)) convert `WorkflowRunResult`, `RiskManager.evaluate_with_checks`, `AccountSnapshot`, `OpenOrderExposure`, `OrderRecord`, and `PendingApproval` into content-addressed `(DecisionReceipt, EvidenceSnapshot)` pairs using canonical SHA-256 hashing (`compute_evidence_hash`, `compute_receipt_id`) and deterministic `InterventionEvent` records (`build_intervention_event`). Every `RiskManager` rejection maps to `DecisionOutcome.RISK_REJECTED` plus its exact violated `ReasonCode` and `RiskCheckItem`.
2. **Isolated counterfactual engine** ([counterfactual.py](../../../../backend/app/backtest/counterfactual.py)) compares two aligned mark-to-market tracks over cached `daily_bars` / `market_bars` read purely from `StateStore`:
   - **Track A (`pure_strategy` or `approve_all_only`)** replays the saved `WorkflowGraph` through `BacktestEngine` (or replays observed fills plus declined/expired approvals) using an ephemeral `BacktestBroker`, an ephemeral `:memory:` `StateStore`, and the real `RiskConfig` (with `enforce_market_hours=False` for daily EOD bars).
   - **Track B (`actual_observed`)** replays actual filled orders on an identical-starting-capital ephemeral `BacktestBroker` via `ExecutionEngine` so every order path obeys B.1 and zero writes touch the live `StateStore`.
   - `RecordedVerdictLLMClient` implements `LLMClient` strictly offline by replaying recorded `AIEvaluation` snapshots without network calls.
   - The comparison window starts at the latest of the requested start, the schedule's `created_at_utc`, and the workflow's `created_at_utc`, because the account could not have traded the strategy earlier. `StateStore.upsert_schedule` restarts `created_at_utc` when an existing `schedule_id` is bound to a different workflow. The workflow bound covers rows that were rebound before that rule existed.
   - When fewer than 2 bars exist in that window, `CounterfactualEngine.compare` returns `insufficient_data=True` without fabricating prices.
3. **Standalone read-only API router** ([receipt_routes.py](../../../../backend/app/api/receipt_routes.py)) exposes `GET /api/v1/receipts`, `GET /api/v1/receipts/{receipt_id}`, and `GET /api/v1/schedules/{schedule_id}/counterfactual` (clamping `window_days` to `[1, 365]`).
4. **Astryx-native receipt & comparison UI** ([DecisionReceiptDrawer.tsx](../../../../frontend/src/components/receipts/DecisionReceiptDrawer.tsx), [ParallelUniverseDialog.tsx](../../../../frontend/src/components/receipts/ParallelUniverseDialog.tsx), [ParallelEquityChart.tsx](../../../../frontend/src/components/receipts/ParallelEquityChart.tsx), [plain-receipt.ts](../../../../frontend/src/lib/plain-receipt.ts)) renders plain Korean/English reason headlines for every `ReasonCode`, outcome group filters, coalesced repeat badges, a 4-step evidence pipeline, dual-line BigInt-projected SVG curves using semantic CSS tokens only, clickable divergence-to-receipt navigation, and explicit fee/tax model disclosures.

## Alternatives considered

- **Calling live broker quote/history APIs inside `CounterfactualEngine`:** Rejected because counterfactual analysis must remain purely deterministic, replay-identical across repeated calls, and incapable of touching live broker credentials or mutating persisted state (B.1).
- **Direct `.submit_order()` calls on `BacktestBroker` inside Track B replay:** Rejected because static invariant B.1 restricts `.submit_order()` to `backend/app/engine/execution.py`; routing Track B replay through `ExecutionEngine` over an ephemeral `:memory:` store preserves the single-caller invariant mechanically.
- **Re-invoking live LLMs during counterfactual replay:** Rejected because live LLM outputs are non-deterministic, costly, and introduce look-ahead bias from newer model knowledge; `RecordedVerdictLLMClient` replays stored `AIEvaluation` records deterministically offline instead.
- **Synthesizing flat or interpolated bars when historical data is missing:** Rejected because fabricated prices mislead users about strategy return; returning `insufficient_data=True` when fewer than 2 bars exist keeps every rendered number grounded in real stored bars.

## Consequences

- Every trade and non-trade decision has a verifiable, content-addressed `DecisionReceipt` and `EvidenceSnapshot` with deterministic IDs suitable for coalescing and audit cross-references.
- Counterfactual comparison is strictly side-effect-free (verified by pre/post SQLite table row-count equality) and byte-for-byte deterministic across repeated invocations.
- Counterfactual curves rely on cached daily/market bars and modeled KRX/US fee, tax, and slippage schedules; UI dialogs disclose these assumptions alongside `capital_basis` and `ai_replay_fidelity`.
- Editing a workflow does not restart the window. The replay applies the current graph to every bar since creation, including bars from before the edit.
- Wave 3 integration can mount `receipt_routes.router` in `backend/app/main.py` and connect `DecisionReceiptDrawer` and `ParallelUniverseDialog` triggers in dashboard/autopilot views without merge conflicts.
