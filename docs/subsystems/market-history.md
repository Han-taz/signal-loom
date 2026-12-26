# Daily price history

Reference for [`BarHistoryStore`](../../backend/app/db/bar_history.py), [`BarHistoryService`](../../backend/app/market/bar_history.py) and [`HistoryBackfillService`](../../backend/app/market/history_backfill.py). They own the daily bars that charts, scheduled strategies, Risk X-Ray and backtests read.

## Price basis

| Market | `basis` | Meaning |
|---|---|---|
| KR | `split_adjusted` | Price return; dividends are missing |
| US | `split_and_dividend_adjusted` | Close to total return |

Returns on the two bases are not comparable. Never rank KR symbols against US symbols by return.

A split or a US dividend rescales every earlier price at the broker. The stored bars of a symbol therefore always come from one basis:

- `daily_bar_coverage` holds one row per symbol with its visible `revision`, `first_date` and `last_date`. Readers join `daily_bar_history` through that row.
- Every fetched page overlaps finished days that are already stored. If every overlapping close agrees, the page extends the series.
- If a close differs, or no finished day overlaps, the newest page becomes a new revision and replaces the whole series. `wanted_from` keeps the old depth, and the backfill worker reloads it when it is idle.
- A day counts as finished when it was fetched at least 30 minutes after the regular close. An unfinished bar is replaced later and never triggers a new revision.

Writers insert rows first and move the coverage row last, each in one statement. A crash or a concurrent read between them sees the old series.

On upgrade, only the newest fetch of each symbol in the former `daily_bars` table is adopted, because older rows may use another basis. Adoption is one transaction, and it first deletes bars that an interrupted write left without a coverage row. Its first use compares it with the broker. The former table is no longer read or written.

## Loading

`ensure(symbol, start, end)` fetches 95-bar pages backward from the stored range, commits each page and makes no request for stored days. The newest page is fetched again when it is more than 6 hours old, or older than the last regular open (before the open: the last close), because prices are rescaled overnight. `listed_since` is set when the broker returns nothing older. A trading halt longer than 150 days can look like a listing date. While only today's unfinished bar is stored, no older page is requested, because nothing can prove that both share a basis.

If a page read since the last regular open is due again and the broker fails, or does not answer within 5 seconds, the stored bars stay in use. Bars from before the open do not, because a split may have rescaled them. A strategy run then gets the live price without a history ([what still trades](workflow-engine.md#when-a-read-fails)).

A live read that comes back shorter than requested loads again, because another task may have replaced the series between the load and the read.

Pages that keep disagreeing after two restarts raise `BrokerUnavailableError`.

## Backfill jobs

Ten years of one symbol take about 27 requests, or 70 seconds.

- One worker sends one request at a time, at most one every 2.5 seconds (half the paper rate), and [yields](broker-kis.md) to every other request. While a normal caller waits for a page of the same symbol, the backfill's request stops yielding, because it holds that symbol's lock.
- It pauses while KRX or the US market is in its regular session. `paused` reports that.
- Jobs are stored in `history_backfill_jobs`. A restart continues the job; its progress is computed from coverage.
- A job is identified by its symbols and dates. Submitting it again returns the active job, or queues a finished one again.
- A failing symbol does not stop the others. The job ends as `failed` and names the error per symbol.
- Cancelling takes effect before the next request and keeps stored pages.

## HTTP

| Endpoint | Behavior |
|---|---|
| `GET /api/v1/market/bars/{exchange}/{ticker}` | `limit` (1-2600, default 120), or `start` with optional `end`, up to 10 years back |
| `POST /api/v1/market/history/backfill` | `symbols` (1-50), `start`, optional `end`; returns 202 and the job |
| `GET /api/v1/market/history/backfill/{job_id}` | State, requests done and total, `eta_seconds` without pauses, dates per symbol |
| `POST /api/v1/market/history/backfill/{job_id}/cancel` | Idempotent |

Values outside these limits return 422. A chart may load up to 12 missing pages inside the request and a backtest up to 40; more returns 409 `history_not_loaded` with the symbols to backfill.
