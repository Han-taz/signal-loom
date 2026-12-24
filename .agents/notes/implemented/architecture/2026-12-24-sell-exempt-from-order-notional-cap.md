# Agent Note: Sells are exempt from the per-order notional cap

Status: implemented

## Problem

`RiskManager` applied `max_order_notional` to both sides. A position worth more than the cap could not be sold in one order, so strategy exits and stop-losses were rejected exactly when the position had grown or the user needed to leave it.

## Decision

The per-order notional cap applies to buys only. A sell stays bounded by the unreserved held quantity, and the Kill Switch, symbol allow/deny lists, market hours and balance presence still apply to it.

## Alternatives considered

- **Exempt only stop-loss and take-profit orders.** `OrderIntent` carries no trustworthy exit reason, and a strategy could label any sell as a stop.
- **Split a large sell into capped slices.** Adds partial-exit states and several idempotency keys per decision, and leaves the position exposed between slices.
- **Raise the default cap.** Loosens buys too and only moves the threshold at which exits strand.

## Consequences

One mistaken manual sell can close an entire holding. It cannot create a short position.
