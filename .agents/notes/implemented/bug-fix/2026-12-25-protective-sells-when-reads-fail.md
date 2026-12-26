# Agent Note: Protective sells when reads fail

Status: implemented

## Problem

One failed or slow read halted the whole workflow. After the open, a failed history refresh therefore suppressed the stop-loss of every symbol, although quotes worked. Reads also ran one after another, so slow symbols delayed the sales of all others. A cancelled order was closed without its final fill, so shares filled in the meantime were never recorded.

## Decision

- A failed node stops its own branch. The run stays marked as halted and sends sales only. The [workflow reference](../../../../docs/subsystems/workflow-engine.md#when-a-read-fails) states what each rule does.
- Bars read since the last open stay in use when a later refresh fails. Older bars are not used, because a split may have rescaled them.
- Up to four nodes run at once outside a replay.
- `orders.final_fill_unknown` marks a cancelled order whose final fill the broker has not confirmed. Reconciliation [settles it](../../../../docs/subsystems/risk-and-execution.md#order-state-machine). The column defaults to 0, so the previous version still runs on the upgraded database.

## Alternatives considered

- **Use the stored bars from before the open.** An indicator on bars from before a split sells a healthy position.
- **Block only the buys that depend on the failed read.** A gate, a cooldown or a cash limit can link branches in ways the graph does not show. A run that only sells is easier to prove safe, and buys were blocked by the halt before.
- **Send a rebalance's sales alone.** The account would stay in cash that the strategy wants invested.
- **Run all nodes at once.** On a paper account, waiting for a request turn would then use up the timeout of healthy symbols.
- **Send each order as soon as its branch is done.** Sales would no longer wait for slow symbols. It also changes the order of sales and buys and the cash that buys can count on, so it needs its own decision.
- **Keep a cancelled order open until its fill is known.** Its remaining shares would stay reserved, and the operator would see an order that no longer exists.
- **Write the unknown fill into `rejection_reason`.** Three queries would then depend on a display text.

## Consequences

- One symbol that never answers blocks the buys of its workflow, as before, until it is removed.
- A sale still waits for the slowest reads of the run, now shared by four.
- With several slow answers on a paper account, a history read can exceed its 15 seconds where a sequential run would have finished. Rules on past prices then wait, while stops work.
- A cancel request can take 10 seconds longer.
- If the availability of a history changes often, the operator gets an alert after each recovery.
