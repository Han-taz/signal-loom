# Agent Note: Shadow Arena Isolated Virtual Ledger and Graduation Gates

Status: implemented

## Problem

Operators designing multiple strategies in SignalLoom's Visual Strategy Studio need a realistic, forward-running proving ground on live market prices before committing paper or live broker accounts to automated schedules. Running untested strategies directly against `KISAdapter` (even in paper mode) risks commingled position lots, account-level cash contention across competing strategies, and unverified promotion from historical backtests that suffer from look-ahead bias or overfitting. Furthermore, editing a strategy's logic mid-trial invalidates prior performance history and must not silently inherit accumulated trading days toward promotion.

## Decision

SignalLoom implements **Shadow Arena** (`backend/app/shadow/`, `backend/app/api/shadow_routes.py`, and `frontend/src/components/shadow/`) as a structurally isolated virtual competition and graduation-gate subsystem:

1. **Structural broker isolation (B.1):** `ShadowArenaService` accepts only a narrow `ReadOnlyMarketDataSource` protocol (`get_bars`) and never imports `app.brokers.kis` or `KISAdapter`. Every virtual tick hydrates a fresh `BacktestBroker.from_persisted_state(...)` paired with an ephemeral in-memory `StateStore(Path(":memory:"))`, `RiskManager`, and `ExecutionEngine`, persisting results exclusively to `shadow_*` SQLite tables (`shadow_arenas`, `shadow_entries`, `shadow_positions`, `shadow_fills`, `shadow_evidence_snapshots`, `shadow_equity_snapshots`) while leaving the real `orders` table untouched.
2. **Fair frozen evidence ticks and idempotency:** Each `tick_arena` run is serialized by a per-arena `asyncio.Lock` and keyed by a deterministic bucket `tick_id = tick-{arena_id}-{bucket_epoch}`. The service fetches each unique symbol once into a frozen `ShadowEvidenceSnapshot` (and canonical `EvidenceSnapshot` with `source_kind="shadow_tick"`), and executes all contestants plus the auto-enrolled, locked `__benchmark_buy_and_hold__` baseline against identical bars and realistic KR/US commission, sell-tax, and slippage models. Every strategy decision writes a canonical `DecisionReceipt` under `ExecutionChannel.SHADOW_ARENA`.
3. **Canonical semantic version hashing:** `compute_workflow_version_hash` hashes `schema_version`, sorted nodes `(id, type, config)`, and sorted edges `(source, source_handle, target, target_handle)` while excluding cosmetic `ui_position`, `name`, `description`, and edge `id`. Cosmetic canvas edits preserve graduation clocks; semantic edits transition the entry to `invalidated_edited`, emit a one-time `shadow_version_drift` alert, lock promotion (`409 Conflict`), and require explicit `fork_entry` to restart at day 0.
4. **Deterministic 5-gate graduation and human-confirmed promotion:** `evaluate_graduation_gates` enforces five required checks using exact `Decimal` ratios (G.6) and distinct exchange trading dates (B.2): `min_trading_days >= 45` (intraday ticks on the same exchange calendar date count as 1 day), `max_drawdown_pct <= 0.10`, `min_closed_trades >= 5`, `net_return_pct > 0`, and `version_intact and halt_count == 0`, plus advisory benchmark alpha. `promote_entry` requires `confirm=True` (`422` otherwise), re-verifies live graph hash and gates (`409` on failure), blocks `AUTO` promotion while Kill Switch is active (`423`), defaults to `ExecutionPolicy.APPROVAL_REQUIRED`, and never mutates `trading_mode`.
5. **Astryx & semantic-token UI (F.2, F.3):** `ShadowArenaPanel`, `ShadowEquityChart`, and `PromotionReviewCard` render the multi-strategy + dashed Buy & Hold SVG curve (using exact `BigInt` scaling), `ProgressBar` day counters, drift lock banners, and the 5-gate Korean promotion confirmation dialog without raw palette classes or hex literals.

## Alternatives considered

- **Running shadow strategies against KIS paper accounts directly:** Rejected because a single KIS paper account cannot isolate virtual cash, positions, or drawdowns across up to five competing strategies, and broker order submission errors or rate limits would distort strategy comparison.
- **Reusing the main `orders` table with a `is_shadow` flag:** Rejected because mixing virtual competition fills into the production order ledger increases reconciliation blast radius and weakens the B.1 separation between real-account execution and simulation.
- **Auto-promoting graduated strategies to live `AUTO` schedules:** Rejected because automated transition into live capital violates SignalLoom's paper-first invariant and removes operator oversight on Kill Switch and execution policy.
- **Hashing raw `WorkflowGraph` JSON verbatim:** Rejected because dragging nodes (`ui_position`) or renaming a workflow in Visual Strategy Studio would falsely wipe out weeks of valid shadow trading days.

## Consequences

- Up to five strategies per arena compete fairly against each other and a locked Buy & Hold baseline with zero impact on real broker accounts or the main `orders` table.
- Standalone mounting (`backend/app/api/shadow_routes.py` and `frontend/src/components/shadow/ShadowArenaPanel.tsx`) enables clean Wave 3 integration into the main FastAPI router, scheduler loop, and workspace navigation without merge conflicts.
- Graduation and promotion remain strictly deterministic and human-gated, verifiable via `backend/tests/test_shadow_arena.py`, `frontend/src/components/shadow/ShadowArenaPanel.test.tsx`, `scripts/verify_invariants.py`, and `scripts/verify_docs.py`.
