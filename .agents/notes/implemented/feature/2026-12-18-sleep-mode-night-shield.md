# Agent Note: Sleep Mode Night Shield, Macro Blackout Calendar, and Morning Digest

Status: implemented

## Problem

Korean retail investors trading US equities face regular market hours overnight (`22:30–05:00 KST` during EDT and `23:30–06:00 KST` during EST, including Saturday early morning KST for the US Friday session) as well as high-volatility macroeconomic releases (FOMC at 14:00 ET, CPI and NFP at 08:30 ET). Without a dedicated overnight risk shield, automated strategies can either size full new `BUY` orders while the operator is asleep or force the operator to flip the global Kill Switch—which also blocks protective stop-loss and take-profit `SELL` exits. Operators also need a morning comparison report quantifying what the overnight shield blocked or capped without exaggerated claims.

## Decision

Sleep Mode is implemented as a standalone deterministic guard, offline-first macro calendar, morning digest service, FastAPI router, and Astryx UI control panel designed for clean integration without modifying shared entrypoints:

1. **Offline-first deterministic macro calendar ([macro_calendar.py](../../../../backend/app/engine/macro_calendar.py)):** Embeds a versioned 2025–2027 schedule of FOMC (14:00 ET), CPI (08:30 ET), and NFP (08:30 ET) announcements converted strictly via `ZoneInfo("America/New_York").astimezone(UTC)` (enforcing [B.2](../../../../docs/core-guidelines/backend.md#b2) with zero hardcoded UTC offsets). `compute_calendar_health()` classifies coverage into `ok`, `expiring_soon` (<= 30 days left), or `stale_or_empty`, allowing graceful degradation when the table ages out.
2. **Unbreakable Protective Exit Invariant and deterministic guard ([sleep_mode.py](../../../../backend/app/engine/sleep_mode.py)):**
   - **Rule 0:** `evaluate_sleep_guard()` checks `intent.side == OrderSide.SELL` first and unconditionally returns `action="allow"` regardless of Sleep Mode state, active macro blackout, or calendar staleness.
   - `is_in_sleep_window()` supports `us_market_auto` (delegating to `is_regular_market_open(Exchange.NASDAQ, at_utc)` for DST and Saturday-morning KST accuracy) and half-open `[start_kst, end_kst)` `custom_kst` windows including midnight crossing.
   - Macro blackout takes precedence over `cap_size`. Fractional capped quantities use `Decimal` `ROUND_DOWN` ([G.6](../../../../docs/core-guidelines/general.md#g6)) and fail closed as `SLEEP_MODE_BLOCKED` (`sleep_mode_capped_to_zero`) when floored to `0`.
   - `ensure_sleep_mode_schema()` and `SleepModeStore` persist `sleep_mode_config` (default disabled), `macro_events` (seeding builtin events via `INSERT OR IGNORE` and rejecting deletion of builtin rows), and `sleep_digests` over the existing SQLite `StateStore`.
3. **Morning comparison digest ([sleep_digest.py](../../../../backend/app/scheduler/sleep_digest.py)):** `SleepMorningDigestService` aggregates overnight `decision_receipts` (`SLEEP_MODE_CAPPED`, `SLEEP_MODE_BLOCKED`, `MACRO_BLACKOUT_BLOCKED`) and protective `SELL` orders, computes exact `Decimal` counterfactual deltas `(reference_price - morning_price) * protected_qty` (degrading cleanly to `pending_quote` when quotes are unavailable), persists idempotently by `kst_date`, emits at-most-once daily digest notifications via `Notifier.send()`, and emits a once-per-day `macro_calendar_stale` warning when `calendar_health == "stale_or_empty"`.
4. **Standalone HTTP API and UI ([sleep_routes.py](../../../../backend/app/api/sleep_routes.py), [SleepModeControl.tsx](../../../../frontend/src/components/sleep/SleepModeControl.tsx), [SleepDigestCard.tsx](../../../../frontend/src/components/sleep/SleepDigestCard.tsx)):** Exposes `GET/POST /api/v1/risk/sleep-mode`, `POST /events`, `DELETE /events/{event_id}`, `GET /digest/latest`, and `POST /digest/run-now`. The frontend validates wire payloads with Zod ([D.1](../../../../docs/core-guidelines/data-exchange.md#d1)), uses Astryx primitives and semantic CSS tokens only ([F.3](../../../../docs/core-guidelines/frontend.md#f3)), enforces a non-optimistic master toggle ([F.2](../../../../docs/core-guidelines/frontend.md#f2)), and displays a fixed non-toggleable protective-SELL reassurance banner.

## Alternatives considered

- **Reusing the global Kill Switch on a nightly timer:** Rejected because Kill Switch halts all order flow including stop-loss and take-profit `SELL` exits, leaving held positions unprotected during overnight US drawdowns.
- **Fetching FOMC/CPI/NFP schedules from an external web calendar API at runtime:** Rejected because trading risk guards must remain deterministic and offline-safe; external HTTP outages or scraping breakage must never disable or crash overnight protection. A versioned builtin table plus custom user events and `calendar_health` alerting removes network coupling while surfacing staleness explicitly.
- **Hardcoding fixed KST hours (e.g., `23:30–06:00 KST`) or UTC-5/UTC-4 offsets:** Rejected because US Daylight Saving Time shifts the KST window by an hour twice a year and US Friday sessions run into Saturday morning KST; delegating to `ZoneInfo("America/New_York")` via `is_regular_market_open` eliminates seasonal drift.
- **Rounding `BUY 1 * 0.50` up to `1` share:** Rejected because rounding up silently defeats the operator's risk cap on small positions; flooring with `ROUND_DOWN` and failing closed when `capped_qty <= 0` preserves conservative risk semantics.

## Consequences

- Wave 3 integration mounts `app.api.sleep_routes.router` in `main.py`, invokes `evaluate_sleep_guard()` inside `RiskManager`/`ExecutionEngine` (persisting `SLEEP_MODE_CAPPED`/`SLEEP_MODE_BLOCKED`/`MACRO_BLACKOUT_BLOCKED` receipts), hooks `SleepMorningDigestService.maybe_run_morning_digest()` into the scheduler loop, and mounts `SleepModeControl` and `SleepDigestCard` in the workspace/dashboard.
- Builtin macro calendar tables require periodic version updates before December 2027; `compute_calendar_health()` warns operators 30 days ahead (`expiring_soon`) and escalates to `stale_or_empty` alerts if unmaintained, without ever breaking Sleep Mode windows or protective `SELL` exits.
- All backend logic, DST/boundary proofs, stale-calendar behavior, API rejection paths, and frontend F.2/F.3 guarantees are verified deterministically in [test_sleep_mode.py](../../../../backend/tests/test_sleep_mode.py) and [SleepModeControl.test.tsx](../../../../frontend/src/components/sleep/SleepModeControl.test.tsx).
