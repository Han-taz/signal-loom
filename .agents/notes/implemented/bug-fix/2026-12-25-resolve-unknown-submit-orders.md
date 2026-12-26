# Agent Note: Resolve UNKNOWN_SUBMIT orders that have no broker number

Status: implemented

## Problem

A transport failure during submission leaves an order in `UNKNOWN_SUBMIT` with no broker order number. Reconciliation matches by number, so it skipped these orders. Cancellation also needs a number. The order therefore stayed open and blocked every later buy of that symbol, and the UI advice to sync fills could not help.

KIS accepts no client order ID, so a listed order can be matched only by its fields.

## Decision

- `ExecutionEngine._find_submitted_order()` lists broker orders from one day before the order to one day after it. It uses `require_complete=True`, which raises on a truncated or unreadable list.
- A listed order is a **possible** match when the ticker, side, and quantity agree, it is not a cancel or revision row, and no local order owns its number. Differences in price or time do not rule it out.
- Reconciliation adopts a possible match only when it is the only one, no other unnumbered local order competes for it, its limit price agrees, and its order time falls within the submission window plus ten seconds on each side. It waits two minutes after the failure, so that a late listing cannot make someone else's identical order look like the only match. Market orders have no price to compare. An order that misses the window goes to the operator.
- Otherwise the operator resolves the order through `POST /api/v1/orders/{idempotency_key}/resolve`: not placed, or linked to a listed number. Broker proof overrides the statement. Possible matches must be ruled out by number. The audit event is written before the status changes.
- `PENDING_SUBMIT` orders are not resolved this way, because a submission can still be in flight.

## Alternatives considered

- **Close the order automatically when the broker list is empty:** Rejected for purchases, because an empty answer can come from a delay, a wrong date range, or a partial response, and a wrong guess permits a duplicate buy. A blocked sale leaves a loss running, so sales close by [stronger proof](2026-12-25-one-place-decides-sales.md): two complete lists that the account does not contradict.
- **Expire the state after a timeout:** Rejected for the same reason. Elapsed time says nothing about the broker.
- **Let the operator close the order without a broker lookup:** Rejected because the lookup catches the case where the order was placed and the operator missed it.
- **Refuse whenever a possible match exists:** Rejected because an operator who repeats the order by hand in the broker app would never be able to clear the original.
- **Treat a different order time as proof of a different order:** Rejected because the timezone of the KIS overseas order time is not confirmed against a live response.

## Consequences

- **Bought:** Every unnumbered `UNKNOWN_SUBMIT` order has a way out, and every manual one has a reason and an audit event.
- **Cost:** Each sync makes one extra list call per market and date range while such an order exists. A broker that cannot answer keeps the order blocked, by design.
- **Limit:** An order older than the KIS history window cannot be checked, so it cannot be resolved.
