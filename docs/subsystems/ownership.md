# Subsystem: Share Ownership

Reference contract for `backend/app/scheduler/strategy_shares.py`, `portfolio.py`, `order_list.py`, `ownership.py` and `backend/app/db/share_records.py`. They answer how many shares of an account belong to a strategy when another program or a person trades the same stock. [`own_shares_only`](workflow-engine.md#whose-shares-are-sold) decides which strategies ask.

## What can be known

| Source | Says | Does not say |
|---|---|---|
| Stored orders of this app | What each strategy bought and sold | Anything about others |
| The broker's [order list](broker-kis.md#error-handling-contract) | Every order of the account, whoever sent it, for the last three months | Whose shares a sale took. A sale of the other program and a sale of the strategy's shares by hand look the same |
| The account | Shares and average cost now, usually before the list shows why | Who has them |

So each strategy has two counts, computed anew from the stored records each time (`ShareBook`):

- **`shares`**, what it may still have: its purchases minus its sales. It decides purchases, so a doubtful holding is not bought again.
- **`sure`**, what nobody else can have sold: `shares` minus every outside sale that was ordered after the strategy's purchase. Sales and stops use this one.

An outside sale that was ordered before the strategy's purchase took nothing from it, because KIS reserves the shares when it takes the order. US order times have no confirmed timezone. Until an order of this app shows it, an outside US sale up to 14 hours before the purchase counts too.

The difference between the two counts is **disputed**. It is never sold, and [the owner is told](#what-the-owner-is-told).

## Explaining the account

`RecordedPortfolio` compares the account with its last look (`account_looks`) at every decision. The listed fills since then must give the shares held now and the average cost. A purchase moves the average cost, so the cost shows one that a sale of as many shares hides in the count. Fills can come in another order than their orders, so any order of up to five trades is accepted. Of more trades, only the order in which they were sent is.

With a purchase among the fills, the cost may differ by one unit of price (1 won, 1 cent), because KIS lists the average price of an order in whole units. On a stock without outside orders it may also be up to 0.3% of the purchase higher, for a fee.

| Result | Then |
|---|---|
| Explained | The look moves to now |
| Not explained | Nothing of the stock is sold (`account_changed`). The [scheduler](risk-and-execution.md#orders-that-must-fill) tries a waiting sale again after 30 seconds |
| Still not explained after the list's patience, and the list shows no outside order on the stock | Nothing is disputed. New shares, such as a stock dividend, belong to nobody. Missing ones are gone. If every share multiplied by a usual ratio at the same total cost, it was a split |
| Still not explained after the list's patience, on a stock that others trade | If only shares are missing at the same cost, that many count as sold by others. Otherwise all shares are disputed |
| It was different and is as before, and no order explains either | The same as not explained |
| Unchanged account, list unreadable | Nobody traded. Sales go on |

**Patience** is six minutes, or twice the slowest answer of the last seven days plus a minute (`ListState.patience`). A listed order that appears late, or an account change that is explained late, sets that measure. The same patience applies before an unconfirmed order counts as never arrived.

**A split** multiplies the counts only when the price that the strategy paid no longer fits that day's bar in the rebased history, a usual ratio explains it, and the account changed by exactly this ratio. The count alone proves nothing. The price paid follows the history at once, also when the shares arrive weeks later. On a stock that others trade, without a rebased history within the patience, and after a transfer, a small bonus issue or a merger, the shares are disputed. If the owner then states more shares than the strategy bought, their total cost stays the same.

**An account that holds fewer shares** than the strategies may have limits both counts for good, so shares bought there later are nobody's.

## Reading the list

`OrderList` stores the list in `broker_orders`. Each part is saved when it is complete, a read that was cut off goes on from there, and a day that has ended is not read again. A part that is too long for one call is asked for again with fewer days.

`StrategyScheduler.check_shares()` reads it every minute beside the [strategy loop](risk-and-execution.md#the-loop): the last 30 days of every watched stock, not older than four minutes. A quiet market takes one request for all stocks. In a busy one, KIS lists each stock alone (`PDNO`), except US stocks of paper accounts. The filter for filled orders (`CCLD_DVSN=01`) is not used, because no recorded reply shows whether it contains an order that filled in part.

**A run waits for the list** for at most 12 seconds, and only when:

- the account differs from what the stored orders explain,
- it wants to sell a stock that others trade, or
- it wants to sell and the stored list is older than four minutes.

So a stop on a stock that nobody else trades does not depend on the list. After a failure nobody asks again for 30 seconds, then for longer, up to five minutes. All reads of the list wait behind orders, quotes and the account. After ten minutes of failures `order_list_unreadable` is sent once, and `order_lists_down` of `GET /api/v1/owner-notices` shows it until the list can be read.

**Limits of a paper account** (15 rows a page, 0.8 requests a second, 20 watched stocks):

| Outside orders a day | First read of 30 days | Every four minutes | Before a sale |
|---|---|---|---|
| 26 | 1 to 3 minutes | 2 requests | 1 or 2 |
| 100 on other KR stocks | 1.5 minutes | 7 | 1 |
| 100 on one watched stock, or US | 4 to 5 minutes | 7 | 7 (9 seconds) |
| 300 on one watched stock, or US | 10 to 11 minutes | 20 | 20, which is too slow |

Above about 130 orders a day on the stock itself, or in the whole US market, a sale does not get a fresh list in its 12 seconds. It still goes out while the account is unchanged. After an outside trade it waits for the read beside the loop, up to five minutes. Above 1,500 orders a day (100 pages) one day cannot be read. Then other KR stocks are read one by one, and that stock or the US market is reported as unreadable.

## Purchases older than the list

KIS lists 89 days. If the listed days show no outside order on the stock, and the strategy's stored orders alone give the count and the average cost of now, the shares are the strategy's, whatever their age. Otherwise they are disputed, and the alert says that the records do not match, not that somebody sold. The average cost may be up to 0.3% higher, because a broker can count the purchase fee in it. So shares that somebody else bought at nearly the same price, after ours were sold by hand before the listed days, are taken for the strategy's.

## Changing a rule that runs

Saving is refused with 409 `pause_before_change` when an enabled schedule would start to send orders, to sell shares that the strategy did not buy, or to trade another stock, and the stock is also traded outside the app. The owner pauses the strategy, saves, and answers the question at the next start.

## At the moment of a sale

`ExecutionEngine.process_intent()` asks `OwnershipService.limit()` for every sale of a strategy, with a fresh account and a fresh list. An approval or a slow run then sells what is left at that moment, or is refused with `holding_changed_since_proposal`, `sale_already_open` or `account_not_explained`. While a sale is open, each follow-up checks `covers()` and ends an order whose shares were sold elsewhere.

## What the owner is told

- `share_status` holds bought and guarded shares and the reason of a difference: `outside_sale` or `account_changed`. `GET /api/v1/schedules` (`holdings`) and `GET /api/v1/owner-notices` (`not_protected`) show it. The scheduler refreshes it every four minutes between runs, so a daily strategy reports it too. `avg_cost` is what the strategy paid, which its stops compare with. `whole_positions` names the stocks of a strategy whose `own_shares_only` is off.
- `shares_not_protected` is sent once for each reason: `critical` for disputed shares, `warning` for an unexplained change that lasts two minutes or holds up a sale.
- `POST /api/v1/workflows/{id}/own-shares` takes the owner's word: how many shares of a stock the strategy has. It carries the `state` of the holding that was on the screen, and ends every doubt about that state. After a later outside sale or another change of the account the API answers 409 `changed_since_shown`. It is refused while an order of the stock is open, and for more shares than others leave in the account.
- **Trades from outside the app.** `GET /api/v1/workflows/{id}/outside-trading` lists stocks with outside orders in the last 30 days. Starting a strategy that sends orders on such a stock, also by promoting it from the race, needs `confirm_outside_trading: true`, or the API answers 409 `outside_trading_unconfirmed`. It asks for the same when the list cannot be read within 20 seconds and shows no outside order so far. `orders` counts those that were read. A running strategy sends `outside_trading` once a day.
- **The record of a run.** A decision whose sale waits, is withheld or was given up has `reason_params.detail`. It never reads as "the condition was not met" or as an order.
- **On the screens:** [오늘 and 운용](desktop-frame.md#오늘-발굴-and-설정), and the [AI pane](copilot.md).

An account that only this app trades has none of these doubts. The texts say so.

## What is not guaranteed

- **Seconds before an order.** An outside sale between the last reading of the account and the order is not seen.
- **An open sale.** Shares sold by hand while the strategy's own sale of them is open can both fill until the next follow-up, about 30 seconds later, or until the list explains the change.
- **A hidden pair.** If the list is behind, and somebody sells the strategy's shares and anybody, this app included, buys as many at almost exactly the average cost, neither the count nor the cost shows it. The same holds if other listed trades in these minutes happen to give the same count and cost.
- **A first pair within four minutes.** On a stock without outside orders a sale trusts a list up to four minutes old. An outside purchase at exactly the average cost and a sale of the strategy's shares, both within these minutes, are not seen.
- **An order that the list never shows**, on a stock where it shows no other outside order. If somebody sells the strategy's shares and buys others, and KIS lists neither within the patience, the app takes the list's word that nobody else trades there, and sells the others. Before, it disputed the shares, and with them every stock dividend.
- **A pair behind a fee.** On a stock without listed outside orders, a hidden purchase and sale beside a purchase of the strategy can look like its fee, if they move the average cost by less than 0.3%.
- **A twin.** An outside order of the same stock, side, size and price within ten seconds of an order whose answer was lost, or within 40 seconds of one that a crash cut off, is taken for ours.
- **A split after a lost answer.** If a split comes before the app has learned that its purchase filled, the strategy counts the old number of shares. The order's alert asks the owner to look.
- **A stop on a shared stock.** Every outside sale lowers what a stop may sell. A program that sells several times a day disputes a small holding within a day.

`backend/tests/shared_account.py` states the rules as invariants and plays random histories against them. The [decision record](../../.agents/notes/implemented/bug-fix/2026-12-25-ownership-from-the-order-list.md) lists the rejected alternatives.
