# Agent Note: A rank sells only the shares it bought

Status: implemented

## Problem

`universe_rank` read the account as if everything in it were its own. It sold shares that a person or another strategy had bought in the same universe. It also sold a holding in full when the broker returned too little history to rank it, and everything when all symbols were short.

"Run now" had no trading-date claim, so pressing it repeated buys that were still open. A restart in the middle of a run left the claim taken, so that day of the five-day window was lost.

## Decision

- `PortfolioView`s that can tell a strategy's shares from the rest implement `StrategyHoldings`. The rank requires it and stops without it, because guessing would sell the wrong shares.
- Scheduled runs answer from the stored orders of all strategies and people (`scheduler/strategy_shares.py`), capped by the account's share count.
- A symbol the strategy already ordered today is left alone. That makes a daily run repeatable, so claims of unfinished daily runs are released when the scheduler starts.
- Missing history keeps a holding and its place. Too few ranked symbols keep everything.

`position_sizer` and `rebalance_allocator` had the same problem and got [a setting](../feature/2026-12-25-own-shares-only.md) later. A stop-loss that ignores shares bought by hand would silently stop protecting positions that existing schedules protect today.

## Alternatives considered

- **Limiting the two older nodes as well.** Rejected without the owner's decision, for the reason above. The safe form is a per-node setting, off for saved graphs and on for new ones, with the same `StrategyHoldings` answer behind it. A rebalance also needs a rule for its weights, which now describe the whole account.
- **A table of shares per strategy.** Rejected: it needs a migration, drifts after a crash between the order and the write, and says nothing about orders placed before it existed.
- **Storing the target for each period.** Rejected: the target is already stable, and a stored one would survive a changed rule.
- **Selling a holding that cannot be ranked after a few days.** Rejected: an outage is not a reason to sell. The owner sees the symbol in `kept_without_data`.
- **Letting "run now" trade again after the open orders settle.** Rejected: the scheduler does that on the next trading date.

## Consequences

- A strategy that shares a symbol with a person buys its target in addition to the person's shares. The account's symbol limit still applies.
- An order that a crash left in `pending_submit` is settled by comparing the account on a later day, not by reconciliation, which only follows numbered and `unknown_submit` orders.
