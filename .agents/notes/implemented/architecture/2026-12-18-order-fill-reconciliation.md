# Agent Note: Broker order fill reconciliation and execution state synchronization

Status: implemented

## Problem

Previously, `ExecutionEngine` persisted orders as `SUBMITTED` after receiving a broker acknowledgement (`ODNO`) and never queried broker execution history afterward. Even after KIS filled a market or limit order, the order audit log remained stuck in `submitted` with an active Cancel button and without recording actual `filled_qty` or `avg_fill_price`.

## Decision

1. **Additive exact-Decimal fill persistence (`backend/app/domain/models.py`, `backend/app/db/store.py`):**
   - Extend `OrderRecord` with `filled_qty: Decimal = Decimal("0")` and `avg_fill_price: Decimal | None = None`.
   - Add an idempotent SQLite schema migration in `StateStore.open()` (`PRAGMA table_info(orders)` -> `ALTER TABLE orders ADD COLUMN ...`) so existing databases upgrade automatically with zero data loss.
   - Add `BrokerOrderFill` and `ReconciliationSummary` domain models.
2. **Batch `OrderFillProvider` protocol (`backend/app/brokers/base.py`) & KIS inquiry endpoints (`backend/app/brokers/kis/`):**
   - Define an optional runtime-checkable `OrderFillProvider` protocol exposing `list_order_fills(*, start_date_utc, end_date_utc, overseas=False) -> tuple[BrokerOrderFill, ...]`.
   - Implement in `KISAdapter` via `VTTC0081R`/`TTTC0081R` (`/uapi/domestic-stock/v1/trading/inquire-daily-ccld`, `EXCG_ID_DVSN_CD=ALL`) for KR and `VTTS3035R`/`TTTS3035R` (`/uapi/overseas-stock/v1/trading/inquire-ccnl`) for US, both marked `idempotent=True`.
3. **Locked, market-scoped reconciliation in `ExecutionEngine` (`backend/app/engine/execution.py`):**
   - `ExecutionEngine.reconcile_open_orders()` inspects non-terminal persisted orders (`SUBMITTED`, `PARTIALLY_FILLED`, `UNKNOWN_SUBMIT`) under an `asyncio.Lock`.
   - Returns immediately with zero broker calls when no open orders exist; only queries KR or US fill endpoints when open orders exist in that market.
   - Matches orders by leading-zero-normalized `broker_order_id`, transitions states monotonically (`SUBMITTED` -> `PARTIALLY_FILLED` -> `FILLED` | `CANCELLED` | `REJECTED`), invalidates `KISAdapter` balance cache when state changes, and emits an `order_filled` alert on transition to `FILLED`.
4. **Periodic background sync + explicit API & UI control:**
   - `StrategyScheduler` triggers throttled background reconciliation (every 30s, skipped when 0 open orders exist).
   - Expose `POST /api/v1/orders/reconcile` and a `체결 동기화` button in the dashboard Order Audit Log, displaying fill quantities, average fill prices, and hiding the Cancel action once an order is filled.

## Alternatives considered

- **Querying KIS individually per open order (`ODNO`):** Rejected because KIS Paper enforces a 0.8 TPS steady-state ceiling; querying 10 open orders individually would consume 10+ seconds of rate-limit budget whereas a single date-range inquiry reconciles all orders for a market in one call.
- **Relying exclusively on KIS WebSocket execution notices (`H0STCNI0` / `H0STCNI9`):** Rejected as the sole mechanism because WebSocket disconnects or process restarts can drop transient fill events. REST reconciliation is required as the durable source of truth even after WebSocket streaming is added later.
- **Breaking `BrokerAdapter` protocol to require `list_order_fills`:** Rejected so lightweight test doubles and minimal broker adapters continue to satisfy `BrokerAdapter` while full adapters opt into `OrderFillProvider`.

## Consequences

- **Bought:** Accurate `FILLED` / `PARTIALLY_FILLED` / `CANCELLED` status transitions, exact `Decimal` fill quantities and average execution prices in the audit log, automatic removal of stale Cancel buttons on filled orders, and minimal KIS TPS usage.
- **Cost:** KIS paper/live fill reconciliation has up to 30 seconds of background lag between fills and dashboard reflection unless the user clicks `체결 동기화` immediately.
