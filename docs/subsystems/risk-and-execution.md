# Subsystem: Risk Manager and Execution Engine

Reference contract for `backend/app/engine/risk.py` and `backend/app/engine/execution.py`. This subsystem is the mandatory safety barrier between strategy output (`OrderIntent`) and broker order submission ([B.1](../core-guidelines/backend.md#b1)).

## Order pipeline

```text
OrderIntent
  -> RiskManager.evaluate(intent, account_snapshot, risk_config, kill_switch)
       -> Rejected(reasons[]) -> Persist Audit -> Notify -> Stop
       -> ApprovedOrder(idempotency_key)
            -> ExecutionEngine.execute(approved_order)
                 -> Persist PENDING_SUBMIT
                 -> Re-check Kill Switch
                 -> BrokerAdapter.submit_order(...)
                 -> Persist SUBMITTED / REJECTED / UNKNOWN_SUBMIT
                 -> Reconcile Fills -> Notify
```

## Mandatory risk rules (fail closed)

1. **Kill Switch check:** Reject immediately if global Kill Switch is active.
2. **Symbol whitelist / blacklist:** Reject symbols outside allowed markets or on the denylist.
3. **Market-hours guard:** Reject regular-session orders outside exchange hours (using `Asia/Seoul` / `America/New_York` calendars) unless extended-hours execution is explicitly enabled for that strategy.
4. **Per-order & single-symbol exposure cap (buys only):** Reject a buy whose notional exceeds `max_order_notional` or whose projected post-trade position weight exceeds `max_symbol_weight`. Sells are exempt from both so exits and stop-losses are never stranded; a sell is instead rejected when it exceeds the held quantity minus open sell reservations.
5. **Daily loss & MDD circuit breaker:** Reject new opening orders once realized + unrealized daily loss or peak-to-trough drawdown crosses configured thresholds.
6. **Optional Human-in-the-Loop gate:** When strategy execution policy is `APPROVAL_REQUIRED`, `StrategyScheduler` persists each proposed `OrderIntent` into `pending_approvals` (30-minute UTC expiry) without touching the broker. Operator approval via `POST /api/v1/approvals/{approval_id}/approve` re-runs full `ExecutionEngine.process_intent()` checks (Kill Switch, fresh balance, risk limits, idempotency) before submission; expired, rejected, or already-approved entries fail closed.

## Order state machine

`PENDING_SUBMIT` -> `SUBMITTED` -> (`PARTIALLY_FILLED` ->) `FILLED` | `CANCELLED` | `REJECTED` | `UNKNOWN_SUBMIT`.

- `UNKNOWN_SUBMIT` occurs on transport timeout after dispatch and blocks automatic resubmission until broker open-order reconciliation or the operator resolves the state.
- An `UNKNOWN_SUBMIT` order without a broker order number blocks buys of its symbol and leaves that state in one of two ways. Neither resubmits anything. The [decision record](../../.agents/notes/implemented/bug-fix/2026-12-25-resolve-unknown-submit-orders.md) explains the matching rules.
  - **Broker proof:** `reconcile_open_orders()` adopts the listed order when it is the only possible match, no local order owns it or competes for it, and side, quantity, limit price, and order time (within ten seconds of the broker call, from `submit_started_at_utc`) all agree. KIS order numbers restart daily, so a local order owns a listed number only within 12 hours. It waits two minutes after the failure, because the broker may list the order late.
  - **Operator statement:** `POST /api/v1/orders/{idempotency_key}/resolve` takes a required `reason`. It closes the order as `REJECTED` (`operator_confirmed_not_placed`), or links the `broker_order_id` that the operator names. It asks the broker first. It returns 409 with the candidate numbers while a possible match is not ruled out in `ruled_out_broker_order_ids`, and refuses when the lookup fails, is partial, or runs within two minutes of the failure. Each resolution writes an `unknown_order_resolved` intervention event before the status changes.
- `ExecutionEngine.reconcile_open_orders()` queries `OrderFillProvider.list_order_fills()` only for markets with non-terminal orders (`SUBMITTED`, `PARTIALLY_FILLED`, `UNKNOWN_SUBMIT`), advances states monotonically with exact `filled_qty` and `avg_fill_price`, blocks cancelling terminal orders, and emits an `order_filled` alert on fill completion. `StrategyScheduler` runs throttled background reconciliation (30s) and operators can trigger immediate sync via `POST /api/v1/orders/reconcile`.
- All financial fields (`quantity`, `limit_price`, `filled_qty`, `avg_fill_price`, `fee`, `tax`) use `Decimal` ([G.6](../core-guidelines/general.md#g6)).
