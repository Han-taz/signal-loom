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
- **One current price per stock.** The app trusts the exchange's last trade, which is what `get_quote`, the daily bars, rules and orders use. After hours the KIS balance states another venue's price (183,700 against a KRX close of 183,900 on 2026-12-25). `ClosingPrices` therefore values holdings and equity at the exchange quote while the regular session is closed. During the session the balance price is live, and no extra request is made. If a quote fails, the balance price stays.
- `get_account_snapshot()` coalesces concurrent reads behind a short-TTL lock (default 5s) to prevent Paper TPS bursts across dashboard polls, workflow sizing, and risk checks, and invalidates immediately before and after every `submit_order()` or `cancel_order()`.
- `get_daily_bars()` implements `HistoricalBarProvider` using `FHKST03010100` (`/uapi/domestic-stock/v1/quotations/inquire-daily-itemchartprice`, adjusted prices) for KR and `HHDFS76240000` (`/uapi/overseas-price/v1/quotations/dailyprice`, `MODP=1`) for US. One call returns 1-365 bars and rejects other limits; bar timestamps are normalized to DST-aware exchange close UTC. KR prices are adjusted for splits only, US prices for splits and dividends. Only [`BarHistoryService`](market-history.md) calls it.
- The rate limiter serves orders, quotes and every other normal request in arrival order. Requests made inside `yield_to_foreground()` (history backfills) take a token only when no normal request is waiting.
- `list_order_fills()` implements `OrderFillProvider` using `VTTC0081R`/`TTTC0081R` (`/uapi/domestic-stock/v1/trading/inquire-daily-ccld`, `EXCG_ID_DVSN_CD=ALL`) for KR and `VTTS3035R`/`TTTS3035R` (`/uapi/overseas-stock/v1/trading/inquire-ccnl`) for US (`idempotent=True`), normalizing filled/remaining quantities, average fill prices, order time, limit price, and terminal statuses. With `require_complete=True` it raises `BrokerUnavailableError` instead of returning a truncated list or skipping a row that it cannot identify. A call for several days ends after ten pages (`OrderListTooLongError`, with the rows read), one for a single day after a hundred. `symbol` asks for one stock, where `lists_one_stock()` allows it. US order time is read from `dmst_ord_dt` and `thco_ord_tmd` as KST; this timezone is not yet confirmed against a live response.
- Any non-zero KIS `rt_cd` translates into a typed domain exception (`BrokerRejectedError`, `BrokerAuthError`, `BrokerRateLimitError`, `BrokerUnavailableError`).

## Cash

`Balance.cash_available` is what a new purchase may use: unsettled purchases are already taken off and unsettled sales added. `RiskManager` subtracts the app's own open orders from it.

**KR** (`VTTC8434R`/`TTTC8434R`): KR trades settle after two business days, and `dnca_tot_amt` keeps the full deposit until then. The adapter uses `prvs_rcdl_excc_amt` (D+2), which matches `tot_evlu_amt` minus the stock value. It also sums D+2 from the deposit and the purchases, sales and costs of yesterday and today, and takes the smaller amount. If `prvs_rcdl_excc_amt` is blank or 0, the sum counts alone. If neither can be read, cash is 0: purchases are rejected and sales still work.

The order-capacity call (`VTTC8908R`) is not used, because it needs a stock and a price for each call. On the paper account its `nrcvb_buy_amt` was the same amount less the commission.

**US** (`VTTS3007R`/`TTTS3007R`, `inquire-psamount`): the US balance reply has no cash field, so each account reading makes one more request. `ovrs_ord_psbl_amt` is the dollar amount KIS accepts for a new order, with reusable sale proceeds and without won that it could exchange (`frcr_ord_psbl_amt1` includes that won). If KIS states no dollar amount, the snapshot has no USD balance and US purchases are rejected with `missing_balance`. If KIS also takes open purchases off this amount, USD cash and equity are too low by their value until they fill or end.

## Replies seen on the paper servers

`backend/tests/fixtures/kis/` holds replies recorded on 2026-12-25 with invented account values. `test_kis_real_replies.py` and `test_kis_cash.py` run the parsers on them.

Confirmed:

- KR quotes, balance, daily bars and order list have every field that the parsers read. Bars arrive newest first, 100 per page, for both markets. A page before the listing has no rows.
- `pchs_avg_pric` of a KR holding equals `avg_prvs` of its purchase, so the average cost has no fees.
- A KR market order has `ord_unpr` `0`. `ord_dt` and `ord_tmd` are KST. A cancellation is a row of its own with `cncl_yn` `Y` and `orgn_odno`. The cancelled order keeps `cncl_yn` `N` and has `cncl_cfrm_qty`.
- An order list continues while the `tr_cont` header is `F` or `M` and ends with `D` or `E`.
- The KR order list comes newest first (`INQR_DVSN` `00`), 15 rows a page on paper, and `PDNO` limits it to one stock (checked on 2026-12-26). `CCLD_DVSN` `01` left out the orders without a fill. No order that filled in part was there to test it, so the adapter does not use it. The samples say that paper accounts can filter the US list by nothing but days, and get it oldest first.
- KIS answers a quote for an unknown symbol, or a US symbol on the wrong exchange, with `rt_cd` `0` and a price of 0 (KR) or blank fields (US). The adapter raises `BrokerRejectedError`.
- The KR balance can value a holding at another price (`prpr`) than the KRX quote of the same moment.

The paper account of 2026-12-25 lists the orders of another program next to ours: 27 KR market orders with `EXCG_ID_DVSN_CD` `KRX`, all filled, none cancelled or partial, and no US order. Read on the same day for 30 days, the list (two requests) added up to exactly the shares held and their average cost.

From the KIS samples ([US orders](https://github.com/koreainvestment/open-trading-api/blob/main/examples_llm/overseas_stock/order/order.py), [KR orders](https://github.com/koreainvestment/open-trading-api/blob/main/examples_llm/domestic_stock/order_cash/order_cash.py)): paper accounts take only `ORD_DVSN` `00` (limit) for US stocks, live ones also orders for the open or the close. A KR order without a price reserves cash at the upper price limit. The samples also settle:

- US sales carry `SLL_TYPE` `00` and purchases a blank one. KR sales carry `01`.
- KR orders and cancellations use the TR IDs `TTTC0012U` (buy), `TTTC0011U` (sell) and `TTTC0013U` (cancel), `V` on paper, and must name `EXCG_ID_DVSN_CD`. The adapter always sends `KRX`, also for NXT symbols: KIS used it when the field was missing, paper has no other, and NXT takes no market orders. A cancellation names the branch from the order's reply (`KRX_FWDG_ORD_ORGNO`). It is stored with the order (`orders.broker_branch`), so it survives a restart.
- Cancellations of both markets carry the unfilled quantity in `ORD_QTY`, as the samples do. A US one also carries a blank `MGCO_APTM_ODNO` and the price `0`. Samples: [US](https://github.com/koreainvestment/open-trading-api/blob/main/examples_llm/overseas_stock/order_rvsecncl/order_rvsecncl.py), [KR](https://github.com/koreainvestment/open-trading-api/blob/main/examples_llm/domestic_stock/order_rvsecncl/order_rvsecncl.py).
- The US order list takes blanks on paper and `%` on live for the symbol and the exchange.
- A US cancellation is a row of its own with `rvse_cncl_dvsn` `02` and `orgn_odno`. Nothing in the original row says "cancelled", so the adapter calls an order cancelled when such a row exists and `nccs_qty` is 0. A partly filled order with `nccs_qty` 0 and no such row stays open until its session ends.

Market orders are valid during the KRX opening and closing auctions. They fill at the single price when the auction ends, so a sale at 15:21 waits until 15:30. US early closes come from the market calendar, and orders end with that session unless the customer has asked KIS for after-market extension. The [execution engine](risk-and-execution.md#orders-that-must-fill) prices orders accordingly.

Not confirmed, because the account has no such data: the cancellation rows of both markets, how late fills appear after a cancellation, whether KIS refuses a US limit 3% from the last price, US holdings and orders, the timezone of US order times, a rejected order, a partial fill, and the cash fields on the day of a trade.
