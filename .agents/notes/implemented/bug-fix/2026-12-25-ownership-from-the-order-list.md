# Agent Note: Ownership comes from the broker's order list

Status: implemented

## Problem

Two fixes in a row shared one premise: the account's share count, average cost and price tell whose shares it holds. Two reviews broke both. A purchase by another program at a third of the shares after a fall by a third read as a 3:2 split, and the strategy sold the other program's five. After the owner sold the strategy's shares by hand, the strategy sold as many of the other program's. An approval did the same with a quantity from half an hour before.

The premise was tested on the real paper account. Its order list held 26 orders of another program in 30 days, and nothing of ours. Added up, they gave exactly the five shares held and exactly the average cost. So outside trades are known. What no source says is whose shares an outside sale took.

## Decision

- The list explains the account, or nothing is sold until it does. The count and the average cost only detect that somebody traded. They prove no owner.
- Each strategy has a count of what it may have and a count of what no outside sale can have taken. It buys by the first and sells by the second. The owner can settle the difference.
- A split needs the price history and the matching change of the account. It is stored as an event. The code that guessed one from a multiple or from the cost is gone.
- The quantity of a sale is computed again when the order is stored, for approvals, long runs and runs that lost their lease alike.
- Waiting times follow the slowest list of the last week.
- Only a cancellation in this app withholds a sale. After any other the strategy decides again, up to six times a day.
- Every warning is kept in the database, with or without a channel. The upgrade notice counts as told when a channel took it or the app showed it.
- Starting on a stock that others trade needs a confirmation.

The [reference](../../../../docs/subsystems/ownership.md) holds the rules and what they do not cover.

## Alternatives considered

- **An outside sale takes outside shares first, and the strategy's only when there are no others.** The stop then keeps working beside a program that trades all day. But a hand sale of the strategy's shares looks the same in the list, and the strategy would sell the program's shares afterwards. The owner can allow it after the fact by saying how many shares are left.
- **Pairing each outside sale with an outside purchase of the same size.** A person who sells five of the strategy's shares after the program bought five gives the same pair.
- **The channel or the operator field of a listed order.** They could tell a hand order from an API order. The paper server leaves them blank.
- **Today's sold quantity in the KR balance (`thdt_sll_qty`).** It would show hidden sales faster than the list. US balances have no such field, and no recorded reply shows how it behaves during a session.
- **Subtracting an unexplained drop at once instead of waiting.** A purchase in the same minutes hides a part of the drop.
- **Guessing a split when the price history is down.** This was the critical finding.
- **Reading the list only when the account changed.** It saves a request every four minutes. A pair of trades that leaves the count and the cost as they were would then never be seen.
- **One account for each strategy.** This is the real solution. The app cannot open an account, so its texts recommend one.

- **Reading the list inside a run or the loop, with one time limit.** The first version did. With 100 outside orders a day it never finished, saved nothing, and tried again at every run, so that stops of accounts without any outside trade came up to 514 seconds late.
- **Disputing whatever a complete list does not explain, also where nobody else trades.** It covers a list that loses rows for good. But it stopped every stop after a stock dividend or a fee, and no reply of KIS has shown such a loss.
- **Coverage of the list for each market only.** One stock alone takes a page where the busy market takes ten a day, so `broker_lists` also has rows for single stocks.
- **The owner's word with a time instead of a state.** The list can show a sale after the time at which it was ordered, so a time does not say what the owner had seen.

## Consequences

- Beside a program that sells several times a day, a stop covers fewer shares after each sale, and the owner hears it. The earlier version kept the stop and could sell shares of others.
- The list costs one request every four minutes on a quiet account. A run waits for it only after a change that its own orders do not explain, or before it sells a stock that others trade.
- An unconfirmed sale is sent again after six minutes instead of three.
- On the morning of a split, nothing is sold for six minutes. If KIS has not rebased the history by then, the shares are disputed until the owner states them.
- The random histories include hand sales, approvals, orders of any size, lists that are up to 300 seconds late, cut off or incomplete, and crashes between any two steps. Fourteen defects, put back, still fail them. Overlapping runs and an early final count fail only together with the check at the moment of the sale, or the comparison with the account, switched off: that second layer now catches them.
