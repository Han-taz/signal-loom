# Agent Note: KIS historical daily OHLCV ingestion, SQLite cache, and real-chart backtesting

Status: implemented

## Problem

Previously, Studio backtests relied exclusively on hardcoded 25-30 bar sample arrays for three tickers (`KRX:005930`, `NASDAQ:AAPL`, `NASDAQ:MSFT`), and live scheduled workflows (`LiveBrokerMarketDataProvider`) accumulated 5-minute quote snapshots in `market_bars` starting from zero history after a fresh deployment. Consequently, medium-horizon indicator strategies (such as 20-day or 60-day SMA/RSI) could not run accurately immediately on startup, and users could not backtest arbitrary KR/US equities against real KIS history.

## Decision

1. **Optional `HistoricalBarProvider` protocol (`backend/app/brokers/base.py`):** Define a narrow runtime-checkable protocol (`get_daily_bars(symbol, *, limit=120, end_date_utc=None) -> tuple[OHLCVBar, ...]`) implemented by `KISAdapter` without breaking lightweight test `BrokerAdapter` doubles.
2. **KIS domestic & overseas daily chart integration (`backend/app/brokers/kis/adapter.py`):**
   - Domestic KR (`KRX`, `NXT`): `/uapi/domestic-stock/v1/quotations/inquire-daily-itemchartprice` (`tr_id=FHKST03010100`, `FID_PERIOD_DIV_CODE=D`, `FID_ORG_ADJ_PRC=0` adjusted prices), paginating backward in 100-bar windows up to bounded limits.
   - Overseas US (`NASDAQ`, `NYSE`, `AMEX`): `/uapi/overseas-price/v1/quotations/dailyprice` (`tr_id=HHDFS76240000`, `GUBN=0`, `MODP=1` adjusted prices), paginating backward via `BYMD`.
   - Every daily bar's `timestamp_utc` is normalized to the exchange's exact DST-aware regular-session close in UTC (`Asia/Seoul` 15:30 for KR, `America/New_York` 16:00 for US) using `zoneinfo.ZoneInfo`, with exact `Decimal` OHLC prices.
3. **Dedicated `daily_bars` SQLite WAL table (`backend/app/db/store.py`):** Persist historical daily bars keyed by `(symbol, trading_date)` separately from intraday quote snapshots (`market_bars`) so 5-minute ticks never overwrite or crowd out daily history.
4. **Live scheduler seeding & live-tick overlay (`backend/app/scheduler/market_data.py`):** When the broker implements `HistoricalBarProvider`, `LiveBrokerMarketDataProvider` ensures `daily_bars` is seeded/refreshed (with a 6-hour TTL and per-symbol single-flight lock to protect KIS Paper TPS) and overlays today's live quote onto the current exchange trading day before returning point-in-time `OHLCVBar` tuples.
5. **Public historical bars endpoint & Studio real-data mode:** Expose `GET /api/v1/market/bars/{exchange}/{ticker}?limit=120&refresh=false` backed by the same cache/lock, and add a Studio data-source selector (`샘플 시세` vs `실제 KIS 일봉 (120일)`) so any valid KR/US ticker can be backtested on real historical bars while preserving deterministic offline sample tests.

## Alternatives considered

- **Third-party market data scrapers (`yfinance`, Naver Finance scraping):** Rejected because scraping introduces brittle unofficial endpoints, symbol-mapping drift, and adjusted-price discrepancies relative to KIS live quotes. Using KIS Developers' official chart endpoints keeps backtest and live execution on one vendor feed.
- **Storing daily bars as local Parquet files right now:** Rejected for Phase 2 because adding `pyarrow`/`pandas` bloats the backend container image and introduces multi-file locking complexity when SQLite WAL (`daily_bars`) already provides ACID upserts, zero extra dependencies, and sub-millisecond reads for thousands of daily bars. Parquet remains an easy future export layer if tick-level datasets grow large.
- **Mixing daily bars into the existing `market_bars` table:** Rejected because 5-minute intraday quote snapshots in `market_bars` would crowd out daily history when querying `ORDER BY timestamp_utc DESC LIMIT N`.

## Consequences

- **Bought:** Real historical KIS daily chart backtesting for any KR/US ticker, accurate indicator warm-up from the very first live scheduler tick, single-flight caching that respects KIS Paper's 0.8 TPS ceiling, and zero breaking changes to existing offline tests.
- **Cost:** KIS paper/live chart endpoints return at most ~100 daily bars per call, so requests beyond 100 trading days require 2-4 sequential paginated calls on initial cache cold-start (subsequent runs hit SQLite cache immediately).
