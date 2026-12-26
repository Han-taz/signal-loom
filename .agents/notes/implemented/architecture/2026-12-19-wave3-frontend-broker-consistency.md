# Agent Note: Wave 3 Frontend Resilience and Backend/Broker Consistency

Status: implemented

## Problem

Following Wave 1 (native ARM64 CD, Docker bounds, proxy timeouts, ErrorBoundary) and Wave 2 (P0 trading safety invariants), the operational hardening audit identified frontend retry/stale-state hazards (`P0-04`, `P0-13`, `P1-18`..`P1-21`) and backend/broker scaling and concurrency edge cases (`P1-01`..`P1-10`) that can still produce duplicate manual orders, cross-venue concentration drift, or stale UI authorization.

## Decision

1. **Logical order `run_id` lock (`P0-04`)**: `OrderDesk` ([order-desk.ts](../../../../frontend/src/lib/trading/order-desk.ts)) keeps a stable `run_id` per logical order draft across uncertain transport/5xx retries and only rotate `run_id` when order fields change or after confirmed submission.
2. **Price pollution & stale quote isolation (`P1-20`)**: Both manual order forms clear stale prices unconditionally on symbol/Copilot draft changes and drop late quote responses whenever a monotonic edit revision advances.
3. **Sequential status polling, TTL expiry, and Kill Switch mutation timeout (`P0-13`, `P1-18`)**: `useTradingStatus` schedules the next poll after completion, reverts to `unverified=true` after a 45s TTL without fresh status, bounds `setKillSwitch` with an 8s abort timeout, and `KillSwitchControl` refuses to disarm while `unverified=true`.
4. **Unified Expert Studio & Dashboard safety (`P1-19`, `P1-21`)**: Expert Studio schedule actions verify `safety.paperReady` / `verifyPaper()` and pass `force_market_hours=false` by default. `DashboardClient` decouples non-critical radar/sleep briefings from core account/order polling and guards order cancellation with a per-key `Set<string>` lock.
5. **Backend & KIS consistency (`P1-01`..`P1-10`)**:
   - Unbounded non-terminal order queries (`limit=None`) for risk exposure and reconciliation.
   - CAS `only_if_non_terminal=True` guard on reconciliation updates and original `broker_order_id` preservation on cancellation.
   - `KISTokenManager` single-flight refresh dedup comparing `failed_token` inside `asyncio.Lock`.
   - `KISAdapter` `tr_cont` (`M`/`F`) continuation pagination for KR/US balances and order fills.
   - Cross-venue underlying symbol weight aggregation (`KRX`+`NXT`) in `AccountSnapshot` / `OpenOrderExposure` / `RiskManager`.
   - Atomic `BEGIN IMMEDIATE` `StateStore.hydrate_equity_hwm` monotonic HWM updates, `WHERE enabled = 1` schedule loading with per-schedule error isolation, and post-broker decision receipt outcome updates (`BROKER_REJECTED`, `BLOCKED_KILL_SWITCH`, `HALTED_ERROR`).

## Alternatives considered

- **Client-side idempotency UUID stored in `localStorage`**: Rejected because cross-tab persistence complicates legitimate repeated orders after confirmation; an in-memory logical draft signature with retry retention prevents accidental double clicks while staying deterministic.
- **Polling `setInterval` with shorter abort timeouts**: Rejected because high-latency backends cause perpetual abort loops where `unverified` never settles cleanly; sequential `setTimeout` plus an independent TTL watchdog handles both slow responses and dead backends cleanly.

## Consequences

- Manual order retries after network/5xx timeouts reuse the same deterministic `run_id`, preventing duplicate broker submissions.
- Late-arriving quotes and symbol switches can no longer leak or overwrite user-entered prices.
- `KISAdapter` supports multi-page accounts/fills and deduplicates concurrent OAuth refreshes without hitting KIS daily issuance limits.
- Backend and frontend suites enforce all Wave 3 invariants via `backend/tests/test_wave3_consistency.py` and `frontend/src/components/Wave3Resilience.test.tsx`.
