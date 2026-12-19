# Agent Note: Wave 2 P0 Trading Safety Hardening

Status: implemented

## Problem

A 4-domain operational reliability audit (`develop` at `39c0b2a`) experimentally reproduced multiple P0 failure modes under restart, timeout, cache-lag, and mode-switch scenarios:
1. Restarting between KIS order acceptance and schedule checkpointing minted a new timestamp-based `run_id`, bypassing idempotency and submitting duplicate orders.
2. Opening a PAPER SQLite database under `TRADING_MODE=live` allowed existing enabled paper `AUTO` schedules to execute on a live account.
3. Radar "1-share practice orders" (`radar-practice-*`) were not blocked when `trading_mode=live`.
4. `UNKNOWN_SUBMIT` orders did not block subsequent BUY submissions for the same symbol; malformed HTTP 200 broker responses released risk reservations as `REJECTED`; rate-limit/auth errors left zombie `PENDING_SUBMIT` rows.
5. Final Kill Switch checks ran before KIS rate-limiter/token waits, allowing an order POST after Kill Switch activation during queue wait.
6. Market-order BUY risk checks fell back to caller-supplied `reference_price` when broker quotes failed.
7. Fill reconciliation did not invalidate KIS's 5-second account cache or verify ticker/side identity on ODNO matches.
8. LIVE startup defaults bypassed `validate_against_hard_bounds()`, and shared SQLite connections could commit a cancelled risk-limit update via an unrelated subsequent read/write.

## Decision

Introduce targeted, fail-closed safety guarantees across `db/store.py`, `brokers/kis/adapter.py`, `engine/execution.py`, `engine/risk_limits.py`, `scheduler/service.py`, `main.py`, and `DashboardClient.tsx`:

- **SQLite identity binding & atomic occurrence claims (`db/store.py`):**
  - `db_identity` single-row table binds each database to `(broker, trading_mode, account_fingerprint)` at startup and raises `LiveTradingDisabledError` on mode/account mismatch.
  - `schedule_claims (schedule_id, bucket_epoch)` atomically claims each non-forced scheduled occurrence before execution using a deterministic `<= 64`-char `run_id`, preventing duplicate orders after crashes/restarts.
  - `PRAGMA busy_timeout=5000` and a serialized `StateStore.transaction()` (`asyncio.Lock` + `BEGIN IMMEDIATE` + `ROLLBACK` on `BaseException`) isolate multi-statement risk mutations from concurrent reads and cancellation.
- **Pre-dispatch Kill Switch & strict failure classification (`kis/adapter.py`, `execution.py`):**
  - `KISAdapter._request(..., idempotent=False)` checks `store.get_kill_switch()` immediately before HTTP dispatch (after rate-limit permit & OAuth token acquisition).
  - Malformed HTTP 200 or missing `ODNO` on order POST raises `BrokerUnavailableError` (`UNKNOWN_SUBMIT`); `BrokerRateLimitError` / `BrokerAuthError` transition `PENDING_SUBMIT` cleanly to `REJECTED`.
  - Non-`BACKTEST` `MarketOrderSpec` BUY orders fail closed on broker quote failures (`market_order_quote_unavailable`).
  - Unresolved `UNKNOWN_SUBMIT` orders block new non-`BACKTEST` BUY intents for that symbol until reconciled.
  - Practice strategy IDs (`radar-practice*`) are rejected server-side in `LIVE` mode and gated by `safety.paperReady` in `DashboardClient.tsx`.
  - `reconcile_open_orders()` verifies symbol ticker and side on ODNO matches (quarantining mismatches to `UNKNOWN_SUBMIT`) and invalidates the broker's account cache on any fill/cancel transition.
- **Startup reconciliation, graceful drain & LIVE hard-bound checks (`scheduler/service.py`, `risk_limits.py`):**
  - `StrategyScheduler._loop()` runs `reconcile_open_orders()` before `tick_due_schedules()` and drains active ticks on `stop()`.
  - `RiskLimitsService.load_and_apply()` and `reset_defaults()` always validate defaults against hard bounds.

## Alternatives considered

1. **Require external Redis/Postgres for distributed locks and idempotency:** Rejected to keep SignalLoom's single-host Mac Mini SQLite WAL deployment simple, zero-ops, and fully deterministic in local tests.
2. **Disable all market orders globally in KIS:** Rejected because Korean equity market orders are a supported workflow/UI path; enforcing fail-closed live quote verification protects risk limits without breaking legitimate KRX market buys.
3. **Clear `UNKNOWN_SUBMIT` automatically on timeout:** Rejected as unsafe because an uncertain POST may have been accepted by the broker; blocking conflicting BUYs until reconciliation preserves capital safety.

## Consequences

- Existing PAPER databases bind to `paper` on first startup and cannot be accidentally reused against a `LIVE` account without creating a separate database file.
- Every new safety guard is verified with a deterministic rejection/fault-injection test in `backend/tests/test_wave2_p0_safety.py`.
