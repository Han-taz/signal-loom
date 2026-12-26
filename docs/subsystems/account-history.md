# Subsystem: Account History, Order Filters, and Chart Lines

## Equity history

`AccountHistoryRecorder` writes one row per trading mode, currency, and exchange-local date into `account_snapshots`. The scheduler runs it once a minute.

- The first successful read of a day stores an interim value (`is_final: false`). A read 15 minutes or more after the close replaces it once.
- KRW follows the KRX calendar and USD the US calendar. A holiday gets no row, except when it is the day of installation.
- A failed broker read waits ten minutes. A currency that the broker does not report gets no row.
- Nothing is filled in. `GET /api/v1/account/history` returns trading days without a row in `missing_dates`, and `started_on` is the first recorded day.

`last_session` is the latest session that has opened in that market, and `is_today` says whether it is today's. Its `change` is one close minus the close of the trading day before, and null unless both were read. `daily_pnl` of the account counts from the first reading of the calendar day, so on a holiday, at a weekend and before the open it holds only price moves outside a session. The risk limits use it as it is. 오늘 shows it as today's result only while `is_today` is true, and otherwise shows `last_session` with its date. A New York session that is not the owner's own date carries its date as well.

`drawdown_pct` is a fraction below the highest daily value so far. `risk` holds what the circuit breaker compares: its peak also covers moments within a day and is reset by the operator, so the two can differ. The app does not know about deposits and withdrawals, so they look like gains and losses.

## Orders for chart markers

`GET /api/v1/orders?symbol=KRX:005930&from=2026-01-01` filters by symbol and by creation date on that exchange. Every matching unconfirmed order (`unknown_submit`) is returned whatever its date and whatever the `limit`, because it blocks buys of its symbol until someone settles it.

## Chart lines

`chart_lines` stores horizontal lines and trendlines per symbol. The caller creates the ID and saves with `PUT /api/v1/chart-lines/{line_id}`, so a retry cannot add a second line. An ID stays with its symbol. A symbol holds at most 50 lines.

The [decision record](../../.agents/notes/implemented/architecture/2026-12-25-account-snapshots-and-chart-lines.md) lists the rejected alternatives.

**First reading.** The day's opening equity is the first reading above zero. A stored opening of 0 means that nothing had been read, so the next reading becomes the baseline and not a profit. The version without `orders.mode` read US accounts without their cash. On upgrade its USD opening and peak are dropped, and the next reading sets both.
