# Agent Note: Risk X-Ray diagnostics and dynamic risk limits

Status: implemented

## Problem

Korean retail investors trading both KRX and US equities frequently accumulate hidden portfolio risks that single-symbol position caps cannot surface:

1. **Cross-border theme concentration:** Holding `KRX:005930` (삼성전자), `KRX:000660` (SK하이닉스), and `NASDAQ:NVDA` concentrates capital into one semiconductor/AI factor across two markets and two currencies.
2. **Hidden unhedged FX exposure:** KRX-listed US ETFs such as `KRX:360750` (`TIGER 미국S&P500`) settle in KRW while carrying 100% unhedged `USD/KRW` exposure, exposing investors to unexpected FX drawdowns when the Korean won strengthens.
3. **Leverage blow-up & sizing guesswork:** Beginners struggle to translate a maximum acceptable KRW/USD loss into an exact safe whole-share quantity bounded by `RiskManager` caps and available cash.
4. **Static environment-only risk limits:** Adjusting `RiskConfig` previously required editing `.env` and restarting the backend, with no audit trail, no non-overridable safety ceilings, and no confirmation gate when loosening limits.

## Decision

SignalLoom implements a deterministic, zero-LLM-judge **Risk X-Ray** diagnostic engine and **Dynamic Risk Limits** control plane strictly isolated from order submission (`B.1`) and using exact `Decimal` arithmetic throughout (`G.6`):

1. **Frozen Pydantic v2 diagnostic & limits schemas ([xray_models.py](../../../../backend/app/engine/xray_models.py)):** Defines immutable `extra="forbid"` wire contracts for stress decomposition, cross-border theme exposures, correlated pairs, pre-order risk previews, reverse loss-budget sizing, per-mode hard bounds, and append-only audit entries with UTC-aware timestamps (`B.2`, `D.1`).
2. **Deterministic KRW + FX stress engine ([xray_scenarios.py](../../../../backend/app/engine/xray_scenarios.py)):** Evaluates 5 curated scenarios (`black_monday_2024_08`, `rate_shock_2022`, `covid_crash_2020_03`, `semi_ai_winter`, `krw_surge_fx_shock`) using `lookup_catalog_meta` from [symbols.py](../../../../backend/app/market/symbols.py) to resolve `theme_id`, `leverage_factor` (equity loss floored at `-100%`), and `underlying_currency` (catching unhedged KRX-listed US ETFs). Every position and scenario satisfies `equity_shock_krw + fx_shock_krw == total_pnl_krw` identically.
3. **Cross-border X-Ray, correlation, pre-order preview & loss-budget sizer ([xray.py](../../../../backend/app/engine/xray.py)):**
   - Aggregates KR, US, and KRX-listed US ETF holdings into exact KRW theme weights.
   - Computes 60-day exact `Decimal` Pearson correlation (`Decimal.sqrt()`) strictly over cached daily bars (`store.list_daily_bars`) with `US(T-1) -> KRX(T)` cross-border date alignment, failing soft when fewer than 20 overlapping trading days exist and never calling the live broker.
   - Provides stateless pre-order preview via `RiskManager.evaluate_with_checks()` plus before/after theme concentration and worst-scenario stress delta.
   - Computes exact reverse loss-budget share sizing (`min(budget_qty, notional_cap_qty, weight_cap_qty, cash_cap_qty)`) naming the binding constraint.
4. **Hard-bounded `RiskLimitsService` ([risk_limits.py](../../../../backend/app/engine/risk_limits.py)):**
   - Idempotently creates `risk_limits_overrides`, `risk_limits_audit`, and `fx_rates` tables on `StateStore`.
   - Enforces non-overridable per-mode ceilings (Paper: 50M KRW / $50k / 100% weight / 20% daily / 50% MDD; Live: 10M KRW / $10k / 50% weight / 10% daily / 25% MDD with `enforce_market_hours` locked `True`) and strict Paper/Live isolation.
   - Requires a `>= 4`-character audit reason when any limit is loosened, records every update/reset in `risk_limits_audit`, and dispatches a `WARNING` alert through `Notifier`.
5. **Standalone API router and frontend UI ([risk_routes.py](../../../../backend/app/api/risk_routes.py), [RiskShieldPill.tsx](../../../../frontend/src/components/risk/RiskShieldPill.tsx), [LimitsTab.tsx](../../../../frontend/src/components/settings/LimitsTab.tsx), [RiskCheckTab.tsx](../../../../frontend/src/components/settings/RiskCheckTab.tsx), [OrderRiskPreviewPill.tsx](../../../../frontend/src/components/risk/OrderRiskPreviewPill.tsx)):** Exposes 7 `GET`/`POST` endpoints under `/api/v1/risk/*` validated by Zod ([risk-schemas.ts](../../../../frontend/src/lib/risk-schemas.ts)) and rendered with semantic CSS tokens (`F.3`). The limits editor is strictly non-optimistic (`F.2`), requiring an `AlertDialog` diff review and audit reason before backend confirmation.

## Alternatives considered

- **Floating-point NumPy/SciPy correlation & Monte Carlo simulation:** Rejected because binary `float` violates `G.6`, introduces cross-platform rounding drift, and Monte Carlo randomness breaks deterministic replay and testable invariants.
- **Fetching missing historical bars from KIS live API inside `GET /api/v1/risk/xray`:** Rejected because KIS paper trading is capped at 2 TPS; calling the broker per held symbol on every X-Ray read would stall the UI and risk rate-limit bans. Reading strictly from cached daily bars with `< 20` day fail-soft keeps X-Ray fast and safe.
- **Allowing arbitrary `RiskConfig` values or Kill Switch toggles from `/api/v1/risk/limits`:** Rejected because dynamic UI controls must never weaken emergency Kill Switch isolation or bypass hard Live capital ceilings; `extra="forbid"` rejects unknown keys (such as `kill_switch_active`) with HTTP 422.
- **Optimistic UI updates in `RiskLimitsEditor`:** Rejected under `F.2`; displaying an unconfirmed limit change while the backend may reject it with HTTP 422 misleads operators about active capital protection.

## Consequences

- **Bought:** Beginners and advanced operators get immediate KRW+FX crash stress visibility, cross-border theme and correlation diagnostics, exact loss-budget share sizing, inline pre-order risk previews, and audited dynamic risk-limit controls without sacrificing deterministic safety guarantees.
- **Cost:** Cross-border correlation coverage depends on locally cached daily bars (pairs with `< 20` cached overlapping days are omitted until backfilled), and `USD/KRW` falls back to `1380` when no row has been persisted into `fx_rates`.
