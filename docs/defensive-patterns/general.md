# General Defensive Patterns

Cross-cutting bug classes to check in every pull request.

## Never swallow exceptions on capital or persistence paths

- **Defect prevented:** Silent `except Exception: pass` hides failed risk checks, dropped fill updates, or corrupt DB writes while the scheduler keeps running.
- **Review check:** Every `except` block must either re-raise, transition the owning run/order to an explicit failed state with structured logging, or handle a narrow, named expected error (such as `asyncio.CancelledError` during shutdown).

## Never leak secrets into logs, audit trails, or fixtures

- **Defect prevented:** KIS `APP_KEY`, `APP_SECRET`, OAuth `access_token`, `approval_key`, account numbers, and LLM API keys leaking into stdout, DB audit columns, or committed test fixtures.
- **Review check:** Confirm HTTP request/response loggers redact `authorization`, `appkey`, `appsecret`, and `approval_key` headers before writing logs or storing error diagnostics.

## Guard timezone and calendar boundaries explicitly

- **Defect prevented:** Running US regular-session strategies one hour early/late during Daylight Saving Time transitions, or submitting orders on KRX/US market holidays.
- **Review check:** Verify schedule triggers use `ZoneInfo("Asia/Seoul")` or `ZoneInfo("America/New_York")` and check exchange holiday calendars rather than hardcoding KST offset hours.

## Keep migrations forward-only and non-destructive

- **Defect prevented:** Losing historical order or audit records when evolving SQLite/PostgreSQL schemas.
- **Review check:** Schema updates add monotonic migrations without rewriting or dropping historical order/audit tables in place.

## Keep stored values readable by the released version

- **Defect prevented:** A rollback that turns a whole list into an error, because one row holds an enum value the older code does not know.
- **Review check:** A new `ReasonCode` has an entry in `STORED_REASON_CODES` in `backend/app/domain/receipts.py`: the column keeps a value the released version reads, and `reason_params` carries the exact one. Lists on a screen read rows through `readable()` in `backend/app/db/rows.py`, which leaves out and logs a row it cannot read. Queries that decide about money do not, and fail instead. Before a release that writes new values, run `uv --directory backend run python ../scripts/verify_rollback.py --released <commit>`. It opens a used database with the released code and calls every GET endpoint.
