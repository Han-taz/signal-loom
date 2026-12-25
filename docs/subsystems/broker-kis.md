# Subsystem: KIS Broker Adapter

Reference contract for `backend/app/brokers/kis/`, implementing `BrokerAdapter` for **Korea Investment & Securities (KIS Developers)** across **KR and US equities** in both `PAPER` and `LIVE` modes.

## Environments and credentials

| Mode | Base URL | Credentials env prefix | Default Rate Limit |
|---|---|---|---|
| `TradingMode.PAPER` | `https://openapivts.koreainvestment.com:29443` | `KIS_PAPER_*` | 0.8 TPS (rolling paper window safety margin) |
| `TradingMode.LIVE` | `https://openapi.koreainvestment.com:9443` | `KIS_LIVE_*` | 18.0 TPS (KIS hard cap: 20 TPS) |

`TradingMode.LIVE` requires both `TRADING_MODE=live` and `LIVE_TRADING_ENABLED=true`.

## Authentication and token lifecycle

- **REST OAuth Token:** Valid for 24 hours. Persisted in storage keyed by `(broker="kis", mode)` with `expires_at` (UTC). Reused across restarts; refreshed only inside an async/process lock when within 1 hour of expiry or on explicit `EGW00123`.
- **WebSocket Approval Key:** Issued separately via `/oauth2/Approval` and cached independently per mode.
- **No secret logging:** Request headers (`authorization`, `appkey`, `appsecret`) are masked before any log or error serialization.

## Exchange code normalization

All domain callers use canonical `Exchange` values ([G.4](../core-guidelines/general.md#g4)). `KISAdapter` translates internally:

| Canonical `Exchange` | KIS Quote API (`EXCD`) | KIS Order / Balance API (`OVRS_EXCG_CD`) |
|---|---|---|
| `KRX` | Domestic endpoint (`J`) | Domestic endpoint (`KRX`) |
| `NXT` | Domestic endpoint (`NX`) | Domestic endpoint (`NXT`) |
| `NASDAQ` | `NAS` | `NASD` |
| `NYSE` | `NYS` | `NYSE` |
| `AMEX` | `AMS` | `AMEX` |

## Mode-specific `tr_id` mapping

Paper and Live use distinct `tr_id` values (for example, US buy/sell orders use `V`-prefixed paper TR IDs on `openapivts:29443` and live TR IDs on `openapi:9443`). `KISAdapter` looks up `tr_id` strictly from a `(mode, market, action)` table; callers never pass raw `tr_id` strings.

## Error handling contract

KIS frequently returns structured `rt_cd`/`msg_cd`/`msg1` JSON error payloads inside **HTTP 500** responses (including `EGW00201`, `EGW00215`, and `EGW00123`). `KISAdapter` parses `KisEnvelope` before classifying HTTP 5xx as a generic transport outage:

- `EGW00123` (expired token): force-refresh token once under lock, then retry idempotent read calls.
- `EGW00201` / `EGW00215` (rate limit / per-second transaction cap exceeded) and transient `httpx.HTTPError` keep-alive drops: bounded exponential backoff retry for idempotent read calls only; never blindly retry order submission or cancellation without first querying open orders ([broker defensive patterns](../defensive-patterns/broker-and-execution.md)).
- `get_account_snapshot()` coalesces concurrent reads behind a short-TTL lock (default 5s) to prevent Paper TPS bursts across dashboard polls, workflow sizing, and risk checks, and invalidates immediately before and after every `submit_order()` or `cancel_order()`.
- `get_daily_bars()` implements `HistoricalBarProvider` using `FHKST03010100` (`/uapi/domestic-stock/v1/quotations/inquire-daily-itemchartprice`, adjusted prices) for KR and `HHDFS76240000` (`/uapi/overseas-price/v1/quotations/dailyprice`, `MODP=1`) for US, paginating backward up to 365 trading days and normalizing bar timestamps to DST-aware exchange close UTC. `LiveBrokerMarketDataProvider` caches results in SQLite `daily_bars` under a per-symbol lock (6h TTL) and overlays the live quote onto the current exchange trading day.
- `list_order_fills()` implements `OrderFillProvider` using `VTTC0081R`/`TTTC0081R` (`/uapi/domestic-stock/v1/trading/inquire-daily-ccld`, `EXCG_ID_DVSN_CD=ALL`) for KR and `VTTS3035R`/`TTTS3035R` (`/uapi/overseas-stock/v1/trading/inquire-ccnl`) for US (`idempotent=True`), normalizing filled/remaining quantities, average fill prices, order time, limit price, and terminal statuses. With `require_complete=True` it raises `BrokerUnavailableError` instead of returning a truncated list or skipping a row that it cannot identify. US order time is read from `dmst_ord_dt` and `thco_ord_tmd` as KST; this timezone is not yet confirmed against a live response.
- Any non-zero KIS `rt_cd` translates into a typed domain exception (`BrokerRejectedError`, `BrokerAuthError`, `BrokerRateLimitError`, `BrokerUnavailableError`).
