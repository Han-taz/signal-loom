# Agent Note: SEC EDGAR 13F Guru Holdings Tracker and Copy-Follow Boundary

Status: implemented

## Problem

Retail users want to inspect recent quarterly stock purchases and sales by prominent institutional investors (such as Warren Buffett's Berkshire Hathaway, National Pension Service, Stanley Druckenmiller, Cathie Wood's ARK Invest, Ray Dalio's Bridgewater, Bill Ackman's Pershing Square, and Michael Burry's Scion) and optionally copy individual buys or replicate top holdings as a rebalancing strategy — without weakening SignalLoom's trading safety invariants (`B.1`, paper-first, exact `Decimal` math).

## Decision

SignalLoom adds a read-only `SecEdgarGuruTracker` service under `backend/app/market/gurus.py` exposed via `GET /api/v1/gurus` and `GET /api/v1/gurus/{guru_id}/holdings`:

- Fetches the latest two official SEC EDGAR `13F-HR` filings per institutional CIK and parses their XML `informationTable` payloads using Python's standard-library `xml.etree.ElementTree`.
- Aggregates duplicate subsidiary rows by `(cusip, option_type)`, computes exact `Decimal` weights and quarter-over-quarter share deltas (`NEW`, `ADD`, `TRIM`, `EXIT`, `HOLD`), and resolves CUSIP/issuer names to canonical `(Exchange, Ticker)` symbols via a curated CUSIP table plus SEC's public `company_tickers_exchange.json` directory (cached with 6h/24h TTLs). The directory resolves an issuer name only when that name has exactly one exchange-listed ticker. Names with several (share classes, preferreds, notes) resolve only through the curated CUSIP table; any other CUSIP keeps `symbol = null` and cannot be copy-bought.
- Degrades fail-soft to a labeled `curated_snapshot` when SEC EDGAR is unavailable so read-only discovery never breaks, while transparently displaying `source`, official `filing_date`, `report_date`, and SEC filing links alongside a 45-day quarterly disclosure lag notice.
- Copy-follow actions on `/gurus` never bypass `RiskManager` or `ExecutionEngine`: single-stock copy-buys submit standard `OrderIntent` payloads (`POST /api/v1/orders/intents`), and portfolio copy actions persist a standard `rebalance_allocator` `WorkflowGraph` (`POST /api/v1/workflows`) defaulting to `APPROVAL_REQUIRED`.

## Alternatives considered

- **Paid third-party 13F / politician-trade APIs (e.g., Quiver Quant, WhaleWisdom, Financial Modeling Prep):** Rejected because they require paid API keys, break open-source self-hosting out of the box, and introduce vendor lock-in. Official SEC EDGAR is free, authoritative, and requires only a compliant `User-Agent`.
- **Direct broker order execution from a "Copy Guru" backend endpoint:** Rejected as a direct violation of [B.1](../../../../docs/core-guidelines/backend.md#b1). Routing copy-buys through `POST /api/v1/orders/intents` and copy-portfolios through `WorkflowGraph` preserves Kill Switch enforcement, paper-first defaults, risk caps, and idempotency automatically.
- **Choosing the share class from the 13F `titleOfClass` text:** Rejected because filers do not state the class consistently. ARK reports Zillow class C (`98954M200`) as "Common Stock", which would resolve to the class A ticker.
- **Scraping financial news websites with headless browsers:** Rejected due to fragility, rate limits/CAPTCHAs, and lack of deterministic verification.

## Consequences

- Users gain live, auditable institutional 13F buy/sell tracking directly from SEC EDGAR with zero API keys.
- All copy-follow orders inherit Kill Switch, risk limits, idempotency, and audit logging automatically.
- Because SEC Form 13F filings are quarterly with up to a 45-day reporting lag, the UI explicitly discloses `report_date` and `filing_date` so users do not mistake 13F disclosures for real-time trades.
