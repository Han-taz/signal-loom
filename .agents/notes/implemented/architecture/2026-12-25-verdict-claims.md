# Agent Note: A verdict claims only what its tests show

Status: implemented

## Problem

A first-time owner tested "KODEX 200 above its average" on ten real years and read "운보다 낫습니다" and "몇몇 좋은 날에 기대지 않습니다". One of its 34 trades had made 88% of the profit. The same page gave the strategy two returns, +55.3% in the random test and +47.56% in the cost test. The comparison with holding passed with an equal Sharpe ratio and 2.5 times the drawdown.

## Decision

- **Concentration is a check of its own, and it decides.** No profit without the best trade fails, more than half of the profit from it is weak, and `paper_ready` needs a pass. The sentence stands under the headline.
- **Random entry moves the real trades.** Each flat-to-flat position keeps its fills, sizes and cost rates, and only its dates move. The strategy's own placement therefore gives exactly the return of its account.
- **Random picks stop where the account stops.** The model of the node now applies the drawdown limit of the backtest. p compares the strategy with the paths inside that model, and the remaining gap to the account is applied to all of them.
- **A pass over holding needs more return without more risk.** A higher return alone is weak.
- **Sentences are tested against numbers.** Checks from the server's own functions, on both sides of each cut-off, go through the sentences of the screen, and each claim has a condition that must hold.

## Alternatives considered

- **Show the two returns with an explanation.** Rejected for one symbol: the difference came from marking a run at a constant share of equity between closes, and exact fills remove it.
- **Judge the account of a rank against the model of its random paths.** Rejected by measurement: 54% of ranks without skill passed in a falling market and 12% in a flat one. The account had stopped at the drawdown limit, and the paths had not.
- **Run the engine for every random path of a rank.** Rejected: 500 to 2,000 ten-year runs take hours.
- **Keep the price of a limit fill relative to the open.** Rejected: a limit fills below the open because the price is falling. Random paths would get the discount without the fall.
- **Leave out the best days as a failing test.** Rejected: a buyer who never sells depends on a few days as well. The figure is shown and not graded.
- **Excuse trend followers from the concentration check.** Rejected: the text explains why they are concentrated, and the evidence stays as thin as it is.

## Consequences

`ENGINE_VERSION` is 8, so each stored verdict is stale until the strategy is tested again. Fewer strategies pass. A real trend follower with few trades stays in `review` until it has more of them. A rule that sells its winners early spreads its profit and passes this check more easily, which says nothing about its return.
