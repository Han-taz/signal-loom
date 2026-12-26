# Agent Note: Account snapshots and chart lines in SQLite

Status: implemented

## Problem

The home screen needs equity over time, and the app stores only the current peak. Lines drawn on a chart are lost with the browser profile.

## Decision

Two tables on the shared `StateStore`: `account_snapshots`, one row per mode, currency, and exchange-local date, and `chart_lines`, one row per line under an ID the client makes. `app/db/account_history.py` and `app/db/chart_lines.py` own their schema, so `store.py` does not grow.

A day has an interim value first and one final value after the close. Gaps stay gaps.

## Alternatives considered

- **Rebuild past equity from orders and prices.** Rejected: it cannot see deposits, dividends, or trades made outside the app, and would show invented numbers as facts.
- **Carry the last value over missing days.** Rejected: a flat line looks like a day without change.
- **A single read after the close.** Rejected: an app that is closed in the evening would never record a day.
- **Convert both currencies into one curve.** Rejected: no exchange-rate history exists here.
- **Browser storage for lines.** Rejected: another device or a cleared profile loses them.

## Consequences

The curve starts on the day of installation. A day on which the app closed before the exchange did keeps its interim value, marked `is_final: false`.
