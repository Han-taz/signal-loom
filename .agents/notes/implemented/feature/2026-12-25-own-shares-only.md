# Agent Note: A setting for whose shares a strategy sells

Status: implemented

## Problem

`position_sizer` sold the whole position and `rebalance_allocator` sold down to its weight, whoever had bought the shares. A manual holding of 500 shares was sold. Another program trades the same account.

## Decision

- Both nodes have `own_shares_only`, on when absent. The upgrade tells the owners of saved strategies once.
- The setting covers what the strategy counts, what it sells, and what the guards before the sizer protect. Stops then measure from the price the strategy paid.
- The answer comes from the stored orders and the broker's order list. [Who owns what beside outside trades](../bug-fix/2026-12-25-ownership-from-the-order-list.md) is a decision of its own.

## Alternatives considered

- **A field on the graph.** It is one strategy-wide choice, but the released version refuses a graph with an unknown field and could then list no strategy after a rollback. It loads unknown node settings and refuses only to run them.
- **Off for saved strategies.** Decided first and reversed by the owner: with another program in the account, a saved strategy sold its shares every time. Strategies that guarded hand-bought shares say that they no longer do.
- **A guard setting of its own.** A guard that protects shares which the sizer will not sell has no effect.

## Consequences

- With the setting on, the strategy buys its full size beside a person's shares. The symbol weight limit counts both.
- A strategy with the setting never sells what was bought by hand under its name before order records existed.
