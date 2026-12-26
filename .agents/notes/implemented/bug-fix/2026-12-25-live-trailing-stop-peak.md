# Agent Note: Live trailing stop peak

Status: implemented

## Problem

KIS reports no highest price for a position. Scheduled runs passed the broker account to `position_guard` unchanged, so a live trailing stop measured from the average cost. A price that rose 50% and fell back 20% did not sell. The table `position_watermarks` held a peak, but only order submission and account requests wrote it, no strategy read it, and it never started over after an exit or a split.

A peak computed from stored records can also be wrong. A quote from the evening before a 50:1 split, a paper order in the same database, or shares traded elsewhere each produce a peak that sells a healthy position.

## Decision

- `RecordedPortfolio.peak_since_entry()` computes the peak from stored orders, the daily history and the prices that strategy runs read (`market_bars`). No peak is stored.
- The records count only if they explain the account: the shares held, their total cost and the price basis of the entry day. The [workflow reference](../../../../docs/subsystems/workflow-engine.md#trailing-stop-peak) lists the rules.
- `orders.mode` and `orders.held_qty_before` record the account an order went to and the shares it held. Both are nullable, so the previous version still runs on the upgraded database.
- The peak is a price or a `PeakUnknown` reason. An unknown peak silences one trailing stop and never halts the workflow.
- The stored history is stale once a session has opened since its last read, for every reader.
- `position_watermarks` is no longer created, read or written. An existing table stays unused.

## Alternatives considered

- **Repair the stored watermark.** It needs a reset at every exit and a rescale at every split, and it misses the highs of days without a run.
- **Count quotes from today's open only.** This stops the evening quote. It does not help when the broker restates its history during the session, because the older bars are then wrong too.
- **Detect a split from the share count alone.** Shares bought elsewhere change the count as well. A split is the only change that keeps the total cost.
- **Compare the price paid with the entry day's bar alone.** US bars also fall with every dividend, so a mismatch does not prove a split.
- **Fill in the mode of old orders from `db_identity`.** Orders from before the database was bound may belong to another account.
- **Halt the run when the peak is unknown.** One unexplained holding then blocks the stop-loss of every other symbol, on every run.
- **Fall back to the average cost without a report.** The stop would allow a deeper fall than the user set, without saying so.
- **Sell when the peak is unknown.** This would sell shares that the user bought elsewhere, without evidence that the rule applies.

## Consequences

- A trailing stop is silent for shares bought or sold outside SignalLoom, apart from a fall below the average cost. The operator gets one alert per position and reason, and another if the peak was known in between.
- A split paid partly in cash, a stock dividend below 3%, or a sale before bonus shares arrive also gives an unknown peak.
- A guard may load history back to the entry in half of its node timeout. A longer load continues on the next run.
- Every symbol costs one more history request after each open, and one before a trailing sale.
- `market_bars` gains one row for every quote that a run reads during a session, and nothing removes old rows.
- `test_trailing_stop_simulation.py` compares the stop with a model that saw every trade.
