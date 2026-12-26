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
3. **Market-hours guard:** Reject regular-session orders outside exchange hours from [`market_calendar.py`](../../backend/app/engine/market_calendar.py) unless extended-hours execution is explicitly enabled for that strategy. See [Market calendar](#market-calendar).
4. **Per-order & single-symbol exposure cap (buys only):** Reject a buy whose notional exceeds `max_order_notional` or whose projected post-trade position weight exceeds `max_symbol_weight`. Sells are exempt from both so exits and stop-losses are never stranded; a sell is instead rejected when it exceeds the held quantity minus open sell reservations.
5. **Daily loss & MDD circuit breaker:** Reject new opening orders once realized + unrealized daily loss or peak-to-trough drawdown crosses configured thresholds.
6. **Own shares:** A strategy's sale never exceeds what [share ownership](ownership.md#at-the-moment-of-a-sale) allows at that moment. This also holds for an approval, whose quantity is reduced or refused when the position changed.
7. **Optional Human-in-the-Loop gate:** When strategy execution policy is `APPROVAL_REQUIRED`, `StrategyScheduler` persists each proposed `OrderIntent` into `pending_approvals` (30-minute UTC expiry) without touching the broker. Operator approval via `POST /api/v1/approvals/{approval_id}/approve` re-runs full `ExecutionEngine.process_intent()` checks (Kill Switch, fresh balance, risk limits, idempotency) before submission; expired, rejected, or already-approved entries fail closed. `ExecutionEngine.expire_stale_approvals()` runs on every scheduler loop. Each expiry writes one `approval_expired` receipt, whose ID comes from the approval, and sends one `approval_expired` warning. It does nothing while an approval is being executed. `process_intent(channel=…)` records who wanted the order: a person, the scheduler, or an approval. The receipt takes its reason from it, so an order placed by hand says `MANUAL_ORDER` and never `CONDITION_MET`. The receipt of a scheduled run is about one order: the first one sent, or the first one refused when none was sent. Its symbol, quantity, and evidence come from that order.

## Order state machine

`PENDING_SUBMIT` -> `SUBMITTED` -> (`PARTIALLY_FILLED` ->) `FILLED` | `CANCELLED` | `REJECTED` | `UNKNOWN_SUBMIT`.

- `UNKNOWN_SUBMIT` occurs on transport timeout after dispatch and blocks automatic resubmission until broker open-order reconciliation or the operator resolves the state.
- An `UNKNOWN_SUBMIT` order without a broker order number blocks buys of its symbol and leaves that state in one of three ways. None resubmits it. The [decision record](../../.agents/notes/implemented/bug-fix/2026-12-25-resolve-unknown-submit-orders.md) explains the matching rules.
  - **Broker proof:** `reconcile_open_orders()` adopts the listed order when it is the only possible match, no local order owns it or competes for it, and side, quantity, limit price, and order time (within ten seconds of the broker call, from `submit_started_at_utc`) all agree. KIS order numbers restart daily, so a local order owns a listed number only within 12 hours. It waits two minutes after the failure, because the broker may list the order late.
  - **Proven absence:** a sale, or a purchase that a crash cut off, closes as `REJECTED` (`not_listed_by_broker`) when two complete lists a minute apart have no possible match, the list has had [its patience](ownership.md#explaining-the-account), and the account has not moved by more than the listed orders explain. For KR, a listed order from another time is no match. The strategy then decides again. A timed-out purchase stays with the operator.
  - **Operator statement:** `POST /api/v1/orders/{idempotency_key}/resolve` takes a required `reason`. It closes the order as `REJECTED` (`operator_confirmed_not_placed`), or links the `broker_order_id` that the operator names. It asks the broker first. It returns 409 with the candidate numbers while a possible match is not ruled out in `ruled_out_broker_order_ids`, and refuses when the lookup fails, is partial, or runs within two minutes of the failure. Each resolution writes an `unknown_order_resolved` intervention event before the status changes.
- **Orders belong to one trading mode.** `orders.mode` names the account an order was sent to. The unconfirmed-order block, reserved exposure, reconciliation, the re-entry cooldown and the [trailing stop](workflow-engine.md#which-orders-prove-a-position) read only orders of the current mode. Orders from before the column have no mode and count everywhere they restrain trading. Cancelling, resolving or replaying an order of another mode is refused.
- `ExecutionEngine.reconcile_open_orders()` queries `OrderFillProvider.list_order_fills()` only for markets with non-terminal orders (`SUBMITTED`, `PARTIALLY_FILLED`, `UNKNOWN_SUBMIT`), advances states monotonically with exact `filled_qty` and `avg_fill_price`, blocks cancelling terminal orders, and emits an `order_filled` alert on fill completion. `StrategyScheduler` runs throttled background reconciliation (30s) and operators can trigger immediate sync via `POST /api/v1/orders/reconcile`.
- **Fills before a cancellation.** `request_cancel()` closes the order as `CANCELLED` with `final_fill_unknown`, then reconciles for up to 10 seconds. The mark goes away [once the final fill is proven](#orders-that-must-fill), or once the broker lists the order after its session day. Until then every reconciliation asks again, `filled_qty` only grows, and the order counts as a possible exit and as an unconfirmed order for the trailing stop. If every share had filled, the order becomes `FILLED`. Reconciliation reads cancelled orders until their session ends and adds shares that the broker lists late.
- All financial fields (`quantity`, `limit_price`, `filled_qty`, `avg_fill_price`, `fee`, `tax`) use `Decimal` ([G.6](../core-guidelines/general.md#g6)).

## The loop

`StrategyScheduler._loop()` holds only what a stop needs: reconciliation, the end of sales that cannot fill, approvals that expire, and due runs. Everything else has a task of its own (`_work_beside`): the broker's order list, watches, the account history, Market Radar, Shadow Arena, the digest, alerts, pruning and the external ping. Any of these can take minutes, and none delays a run. Reconciliation ends after 60 seconds and one request to KIS after 15, and it asks for the days and, where KIS allows it, the stocks of the open orders only. The external ping stops when the loop has not turned for five minutes. `tests/test_order_list_load.py` lets each of them hang and counts the turns.

## Orders that must fill

Every sale of a strategy is a market order, whatever `order_kind` the graph has: rule exits, stops, and the sales of a rebalance or a rank. `order_kind` decides about purchases only. Backtests, previews and Shadow Arena fill sales the same way.

[`order_pricing.py`](../../backend/app/engine/order_pricing.py) turns an approved order into one that its exchange takes, after the risk checks and before it is stored:

| Order | Sent as |
|---|---|
| KR sale at market | Market order |
| US sale at market | Limit 3% below the price of now. KIS has no plain US market order |
| US purchase at market | Limit 1% above the price of now, or less when the cash does not cover that |
| KR purchase at market | Market order. With cash for less than 1.86 times its value it becomes a limit 1% above, because KIS reserves cash at the upper price limit |
| Limit order | Its price moves to a valid step (KRX steps of 2023; US cents, or 0.0001 below one dollar), never to a worse one |

`reference_price` keeps the price that the risk checks used.

**Open orders at the next run.** An unfilled order or proposal of a strategy counts as done when it sizes its next one, so nothing is bought or sold twice. A sale takes back the strategy's own open purchases of that stock first. Shares in the open sale of a person or another strategy stay there, and the exit sells the rest. A sale whose shares have already left the account reserves nothing, even if the list still calls it open.

**Ending a sale that cannot fill.** Only a strategy run decides how much to sell. After every reconciliation (30 seconds) `follow_up_exits()` looks at strategy sales older than a minute:

1. A limit that the price has fallen through is marked `cancel_requested_by = engine` and cancelled.
2. Its final fill is known at once when filled and cancelled shares add up to the order. Otherwise the list must still show the same end a minute after the cancellation, or later when it was slower than half a minute in the last week, because it can call an order cancelled before it shows the last fills.
3. `StrategyScheduler.finish_exits()` runs the strategy again. That run (`sr-`) only sells, and only this stock. It reads the orders and the account anew, so a crash, a planned run or another reader of the final fill changes nothing. Daily strategies get this run too, and it does not move their planned times.
4. After three limits in a row that found no buyer, `exit_unfilled` (critical) tells the owner once a day. From then on the next order waits two minutes, then four, then five.
5. Any other open sale waits, with one `exit_unfilled` alert. KRX sales in the closing auction (last ten minutes) raise it only after the close.

A sale that the broker or the risk rules refused is decided again after five minutes, up to six refusals or outside cancellations a day. If the strategy then does not sell the rest, `exit_unfilled` says so.

A sale that waits for the broker's list is a notice of its schedule (`sale_waits:<symbol>`). It is tried again every 30 seconds, also for daily strategies and after a restart.
 While the full stop is active nothing is cancelled or sent. The run follows when it is released.

**A sale that a person cancelled in this app.** The strategy does not send it again in that session, and an alert (`sale_withheld`) says so. Only a more urgent reason still sells:

| Cancelled sale | Still sells today |
|---|---|
| Rule, rebalance or rank | Take-profit, trailing stop, stop-loss |
| Take-profit | Trailing stop, stop-loss |
| Trailing stop | Stop-loss |
| Stop-loss | Nothing |

"Run now" sells again at once, and the next session decides as usual. A cancellation first seen after the close counts as the end of the session.

**A sale that somebody else cancelled.** The exchange, another program that cancels every order, and a person in the KIS app look alike, and none of them decided about the strategy. `sale_cancelled_elsewhere` alerts, and the strategy decides again. After six refused or cancelled sales in a day it stops until the next (`sale_given_up`, critical). If the broker refused the last one, the planned runs still try, and the alert says so.

**One run and one sale at a time.** A run holds the strategy from reading its shares until its orders are stored: an in-process lock and a row in `strategy_leases` that other processes respect. The lease lasts 60 seconds and is renewed, so a crash blocks a strategy for a minute at most. Storing a sale is refused by the same SQL statement while the strategy has another open one of that stock today (`sale_already_open`), and storing any order when the run no longer holds its lease (`strategy_lease_lost`). A lease that ran out cannot be renewed. The released version a1a4ff0 knows neither, so stop it before starting this one.

**Orders per day.** After 20 orders in a day, or 4 for each stock if that is more, a strategy stops buying until the next day and `strategy_order_cap` alerts. Its sales always pass.

**End of the session.** KIS orders expire with their session. Reconciliation closes an order of an earlier trading date as `CANCELLED` with `expired_with_session`, and an unfilled sale sends an `exit_expired_unfilled` alert. The strategy decides again at its next run. Until such an order is settled, its purchase counts as not filled and its sale as filled, and `order_unsettled` alerts five minutes after the open.

An order that a crash cut off between storing and sending becomes `UNKNOWN_SUBMIT` at the next start, with an alert.

## Market calendar

`market_calendar.py` lists the closing days and special hours of KRX and of NYSE and Nasdaq from 2025-01-01 to 2027-12-31. Every market-hours check reads it: the risk guard, schedules, Shadow Arena, sleep mode, history backfill, watches, and radar briefings.

- **Special hours:** KRX opens at 10:00 on the first session of a year and runs from 10:00 to 16:30 on the exam days of 2025 and 2026. US markets close at 13:00 on the listed early-close days.
- **Outside the range:** only weekends count as closed, and normal hours apply. The broker rejects an order sent on an unknown holiday.
- **Expiry:** `GET /api/v1/market/calendar` returns `calendar_status` as `expiring_soon` in the last 60 days and `out_of_range` after them.
- **Upkeep:** add elections, temporary holidays, and the next exam day by hand when KRX publishes them. The 2027 exam day is not listed yet.

## Schedule permission

`StrategySchedule.effective_execution_policy` is the policy a run uses: the stricter of the schedule and its workflow. It is `null` when the workflow is missing. `POST /schedules/{id}/run-now` respects market hours unless the caller sends `force_market_hours: true`.
