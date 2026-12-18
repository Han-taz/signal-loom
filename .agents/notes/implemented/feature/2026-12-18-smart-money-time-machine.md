# Agent Note: Smart Money Time Machine (SEC Form 4, OpenDART, and Zero-Lookahead T+1 Replay)

Status: implemented

## Problem

Retail investors tracking SEC Form 13F institutional holdings, SEC Form 4 US insider purchases, or Korean OpenDART 5% major shareholder and executive disclosures frequently suffer from two structural pitfalls:

1. **Disclosure noise:** Raw Form 4 filings mix open-market cash buys (`P`) with option exercises (`M`), stock grants (`A`), gifts (`G`), tax withholdings (`F`), and derivative transactions. Raw OpenDART filings similarly mix open-market purchases with bonus issues (`무상증자`), stock splits (`액면분할`), mergers (`합병`), inheritances (`상속`), gifts (`증여`), and convertible bond exercises (`전환사채`).
2. **Look-ahead bias in copy-trade backtests:** SEC 13F filings carry up to a 45-day quarterly lag, Form 4 carries a 2-business-day lag, and OpenDART filings can arrive after market close. Evaluating a disclosure from `trade_date` instead of the first tradable open after `filed_at_utc` manufactures phantom alpha that a retail follower can never realize.

## Decision

SignalLoom adds a self-contained Smart Money ingestion, caching, zero-lookahead replay, and copy-buy stack isolated from shared entrypoints for clean integration:

- **Canonical models and SQLite WAL cache ([smart_money_models.py](../../../../backend/app/market/smart_money_models.py)):** Frozen Pydantic v2 models (`extra="forbid"`, exact `Decimal` per [G.6](../../../../docs/core-guidelines/general.md#g6), UTC-aware timestamps per [B.2](../../../../docs/core-guidelines/backend.md#b2)) plus idempotent `ensure_smart_money_schema(store)` creating the `smart_money_filings` table with 6-hour SQLite cache upsert/query helpers and 14-day multi-insider cluster counting.
- **SEC Form 4 cash-buy filter ([sec_form4.py](../../../../backend/app/market/sec_form4.py)):** `SecForm4Tracker` strips SEC EDGAR XSLT prefixes (`xslF345X05/form4.xml` -> `form4.xml`), parses raw XML strictly under `<nonDerivativeTable><nonDerivativeTransaction>`, and keeps only `transactionCode == "P"`, `transactionAcquiredDisposedCode == "A"`, `shares > 0`, and `price > 0`. Upstream outages fail soft to a clearly labeled `curated_snapshot`.
- **Korean OpenDART tracker ([opendart.py](../../../../backend/app/market/opendart.py)):** `OpenDartTracker` maps flagship KRX stocks to OpenDART `corp_code` values, filters `majorstock.json` (`stkqy_irds > 0`, `stkrt_irds > 0`, excluding non-market corporate actions) and `elestock.json` (`sp_stock_lmp_irds_cnt > 0`), assigns a conservative `18:00 KST` (`09:00 UTC`) disclosure timestamp so replay never enters before T+1 KRX open, and degrades fail-soft without 5xx when `OPENDART_API_KEY` is unset (`unconfigured` or labeled `curated_snapshot`).
- **Zero-lookahead Disclosure Time Machine ([time_machine.py](../../../../backend/app/backtest/time_machine.py)):** Registers `@register_node("disclosure_replay")` (`category="execution"`, emits `OrderIntent` only per [B.1](../../../../docs/core-guidelines/backend.md#b1)) whose strict config accepts only `(symbol, filed_at_utc, allocation_weight, hold_calendar_days)` so `trade_date` is mechanically unrepresentable inside the replay node. `run_disclosure_time_machine` drives `BacktestEngine` with forced `fill_timing="next_open"`, mechanically asserts post-run that every BUY fill satisfies `filled_at_utc > filed_at_utc` and exchange-local `fill_trading_date > filed_day`, computes `pre_filing_drift_pct`, `strategy_return_pct`, benchmark (`AMEX:SPY` / `KRX:069500`) `alpha_pct`, `max_drawdown_pct`, and `lag_erased_alpha`, and degrades missing bars cleanly to `skipped_no_bars`.
- **Standalone HTTP router and UI components ([smart_money_routes.py](../../../../backend/app/api/smart_money_routes.py), [CopyBuyDrawer.tsx](../../../../frontend/src/components/gurus/CopyBuyDrawer.tsx), [DisclosureTimeMachinePanel.tsx](../../../../frontend/src/components/gurus/DisclosureTimeMachinePanel.tsx), [InsiderFeedTab.tsx](../../../../frontend/src/components/gurus/InsiderFeedTab.tsx)):** Exposes `GET /api/v1/smart-money/form4`, `GET /api/v1/smart-money/opendart`, and `POST /api/v1/smart-money/time-machine`. All copy-buy actions in USD and KRW route exclusively through `POST /api/v1/orders/intents` and disable submission when `safetyBlocked` is true ([F.2](../../../../docs/core-guidelines/frontend.md#f2), [F.3](../../../../docs/core-guidelines/frontend.md#f3)).

## Alternatives considered

- **Backtesting disclosures from `trade_date` or `same_close` on `filed_date`:** Rejected because retail followers cannot trade before a filing is published, and SEC/OpenDART filings routinely arrive after market close. Forcing `next_open` plus post-run mechanical assertions eliminates look-ahead bias by construction.
- **Requiring `OPENDART_API_KEY` at startup or returning HTTP 500 when missing:** Rejected because SignalLoom must run cleanly out of the box for self-hosted users without Korean API credentials. Explicit `configured=False` with `unconfigured` / labeled `curated_snapshot` responses preserves honest provenance without breaking the UI.
- **Direct broker order submission from a Smart Money "copy insider" endpoint:** Rejected as a violation of [B.1](../../../../docs/core-guidelines/backend.md#b1). Routing through `POST /api/v1/orders/intents` preserves `RiskManager`, Kill Switch, paper-first defaults, and idempotent order persistence.

## Consequences

- Users can inspect filtered US Form 4 open-market buys (including 14-day cluster buying) and Korean OpenDART 5% / executive buys alongside an honest T+1 Time Machine backtest showing when disclosure lag erased alpha.
- Every BUY fill in Time Machine is mechanically verified to occur strictly after public filing and on a strictly later exchange-local trading day.
- Because shared entrypoints (`main.py`, `routes.py`, `store.py`, `GuruTrackerClient.tsx`, `api.ts`) remain untouched, mounting `smart_money_routes.router` and wiring the tabs into `GuruTrackerClient.tsx` in the integration wave introduces zero merge conflicts.
