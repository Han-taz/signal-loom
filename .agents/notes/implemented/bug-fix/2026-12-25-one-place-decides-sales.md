# Agent Note: One place decides what a strategy sells

Status: implemented

## Problem

Another program trades the account several times a day. An independent review proved by runs that stops failed, sales went out twice, and shares of others were sold:

- Ownership was proven by the account's average cost. Any outside trade that moved it by more than 1% silenced the strategy and its stops. A few cheap shares beside a large position read as a split.
- The engine cancelled a sale that could no longer fill and sent the rest itself. The strategy computed a sale of its own from the same shares, so whichever came second sold somebody else's.
- A sale that the user had cancelled by hand was sent again. The first list that called an order cancelled counted as final, before its last fills arrived.
- Two runs of one strategy, or two app versions, read the same shares at once.
- A sale without an answer blocked that stock for the day. A stop with a re-entry wait of 0 traded ten times in 100 minutes.

## Decision

- A strategy owns its recorded purchases minus its recorded sales. What outside trades change is [a decision of its own](2026-12-25-ownership-from-the-order-list.md).
- An order whose outcome is open counts against the strategy: a purchase as not bought, a sale as sold.
- The engine only ends orders. A strategy run is the only place that decides a quantity, and `finish_exits()` asks for one when a sale ended or was refused. Nothing but the order rows says that a run is due, so a crash repeats at most a computation.
- `orders.cancel_requested_by` is written before the broker is asked. A cancellation with the user's mark holds for the session, except for a more urgent stop. The user who cancels a take-profit has not decided about a later fall.
- A leased row per strategy covers a run in every process. One SQL statement refuses a second open sale of a stock.
- `own_shares_only` is on for every strategy that never chose. It is stored beside the graph, because `a1a4ff0` refuses unknown settings and would then not run the stops.

The [execution](../../../../docs/subsystems/risk-and-execution.md#orders-that-must-fill) and [workflow](../../../../docs/subsystems/workflow-engine.md#whose-shares-are-sold) references hold the rules.

## Alternatives considered

- **Keeping the resend and locking it against the runs.** Two places would still compute the same quantity, and every new reader of a final fill would need the lock.
- **A lock per strategy and stock.** A rank or a rebalance reads and trades many stocks in one run, so it would hold all of them. One row per strategy is the same protection. The rule per stock is in the statement that stores a sale.
- **Repeating a cancelled stop anyway.** The user pressed cancel on exactly that order. An alert and "run now" leave the decision with the user.
- **Believing the first list after a cancellation when the account agrees.** With another program in the account, an equal change can be a coincidence.
- **Blocking sales at the daily cap as well.** A circuit breaker must not hold a stop.
- **Migrating the setting into the saved graphs.** After a rollback, every strategy would be refused.

## Consequences

- An exit whose price falls more than 3% before it fills now takes about three minutes to go out again, one more than before.
- A strategy whose guard protected shares bought by hand no longer does. The user is told once, and its schedule says so while it holds.
- `tests/shared_account.py` plays random histories with two strategies, another program, lost answers, crashes between any two steps, and splits. Its suite keeps 40 of them, and one for each defect above when that defect is put back.
