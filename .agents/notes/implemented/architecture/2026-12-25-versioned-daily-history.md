# Agent Note: Versioned daily price history with coverage and backfill

Status: implemented

## Problem

The `daily_bars` cache overwrote only the dates it refreshed. After a split or a US dividend the broker rescales all earlier prices, so one symbol held two price bases and a 2:1 split looked like a 50% loss. History was also silently cut at 365 bars, and clients had to upload every bar of a backtest through a 2 MB proxy limit.

## Decision

Store bars under `(symbol, revision, trading_date)` and make them visible through one `daily_bar_coverage` row per symbol. Each fetched page must repeat finished stored days with equal closes. Otherwise the newest page starts a new revision, and the coverage row moves to it in one statement.

`BarHistoryService` is the only caller of the broker's daily chart. `HistoryBackfillService` runs stored jobs on one worker, at half the paper request rate, outside both regular sessions and behind every other broker request. [market-history.md](../../../../docs/subsystems/market-history.md) states the resulting contract.

## Alternatives considered

- **Delete and insert in one transaction:** The store shares one SQLite connection. Other tasks would read the half-finished state, commit it early, or lose their own order writes in our rollback. Moving one pointer row needs no transaction.
- **Rescale stored prices by the ratio of an overlapping close:** Cheap, but rounding differs from the broker's own adjustment, and an error stays in the data for good. Refetching ten years costs about 27 requests.
- **Store raw prices and corporate actions:** It would allow point-in-time prices. KIS offers no verified ten-year action feed, and a missed action would corrupt a series without a sign.
- **Keep the old series visible until the full refetch has finished:** A scheduled strategy would compare an adjusted live quote with unadjusted history meanwhile. A short correct series is safer than a long outdated one.
- **Delete the legacy table on upgrade:** Adopting the newest fetch gives the same safety, and the untouched table still allows a downgrade.
- **Run backfills inside `StrategyScheduler`:** A long load would delay its tick loop and heartbeat.
- **A separate process or queue such as Celery:** One request in flight needs no parallel worker, and two processes would not share the broker's rate limiter.

## Consequences

- **Bought:** Every reader gets one basis, backtests reach ten years without uploads, and an interrupted load costs at most one page.
- **Cost:** After an ordinary US dividend the full history of a symbol is loaded again, about 70 seconds per symbol outside market hours. Until then a long range returns 409 or loads inline.
- **Cost:** An old revision occupies disk space only until its replacement is visible, but the former `daily_bars` table remains until a later cleanup.
- **Limit:** KIS history for delisted companies is not verified, so tests on a current universe remain too optimistic.
