# Desktop frame, order ticket and chart

The parts of the frontend that stay in place while screens change. Colors and shared components are in [design-system.md](../design-system.md).

## Layout

`app/layout.tsx` mounts `AppProviders` and `AppFrame` once, so the pane and the dock keep their state across screens. A page renders its content and nothing around it.

| Region | Component | Contents |
|---|---|---|
| Top bar, 48 px | `TopBar` | Symbol search, mode, market state, broker state, risk, night guard, halt |
| Nav, 64 px | `NavRail` | 오늘, 차트, 전략, 발굴, 설정. The badge counts approvals and unresolved orders |
| Work area | `<main>` | The screen. Nothing covers it |
| Right pane, 320 to 520 px | `RightPane` | 주문, 관심, AI. Panels stay mounted |
| Dock, 32 px closed | `Dock` | 보유, 주문, 체결, 판단 기록 |

- Each region has its own error boundary and reads its own data. A crash or a failed request in one leaves the others working.
- The dock starts closed on a window lower than 860 px, so that a screen's first numbers stay above the fold.
- The pane starts closed under 1280 px. Under 760 px the nav moves to the bottom, and the pane and dock open as sheets below the top bar.
- Sizes, open panels and the last symbol are stored per browser.
- Shortcuts are listed under `?` and in the top bar (`ShortcutHelp`): `/` search, `1` to `5` screens, `B` and `S` ticket, `Cmd+.` pane, `Cmd+J` dock, `Cmd+K` AI. Ctrl works too.
- A `Toolbar` and a `DataTable` are one Tab stop each, and arrow keys move inside them (`useRovingFocus`). Skip buttons lead to the ticket and the dock.
- A scrolling page uses the class `sl-screen`. A page that fills the work area uses `h-full`. A screen of tabs uses `TabbedScreen`, where only the panel scrolls.

`useWorkbench()` moves things: `openTicket(request)`, `askAgent(request)`, `openChart(symbol)`, `showPane(tab)`, `showDock(tab)`, `focusOrder(key)`, `setSymbol(symbol)`. Call `setDockHeld(true)` while a screen needs the height, and `false` on unmount.

`useTrading()` holds shared server state: `client`, `safety`, `account`, `orders`, `approvals`, `calendar`, `refreshBook()`, `submitOrder()`.

## Halt state

- `safety.blocked` is true unless the server confirmed within 45 seconds that trading is allowed.
- `safety.halt` is `checking`, `halted`, `running` or `unknown`. Only `halted` and `running` are facts. A read that fails, hangs for 10 seconds or grows older than 45 seconds is `unknown`, and `last` then holds the state known before.
- Halting and resuming both work in every state, because an unreadable status must not trap the owner on either side. Each needs a dialog, and the label changes only after the server answers ([F.2](../core-guidelines/frontend.md#f2)). While the state is `unknown`, the top bar and 오늘 offer both.
- 오늘 never says that all is well unless the halt state is known.
- Call `safety.verifyPaper()` right before starting, enabling or running a strategy.

## Orders

There is one form, `OrderTicket`, and one path to `POST /orders/intents`, `useTrading().submitOrder`. A screen that suggests an order calls `openTicket` with a symbol and, if it has them, a side, quantity, price, `strategyId` and reason. It never sends one.

`OrderDesk` in [order-desk.ts](../../frontend/src/lib/trading/order-desk.ts) owns the key:

1. One `run_id` per logical order: strategy, symbol, side, quantity, type and limit price.
2. It is kept while the outcome is unknown: a timeout, a 5xx, a dropped connection, an unreadable answer, or an order the broker has not confirmed. It survives a reload.
3. It is replaced after a confirmed success, a rejection, or a change to the order.
4. A repeat sends the first request unchanged, reference price included, because the server hashes it into the idempotency key.

**When an order asks first.** A LIVE order opens a confirmation. A PAPER order does not. Its button is the confirmation, because it states the mode, the stock, the quantity, the price and the side. The owner sends many paper orders, and a dialog that is always answered with yes would also be answered with yes on the day the money is real. Three rules replace the dialog:

- Enter in a field never sends. It moves the focus to the button, so the keyboard needs two presses.
- An accepted order offers `주문 취소` in the ticket.
- The risk limits check both modes in the same way.

**One price per stock.** `useTrading().getQuote` records every quote the page reads. `priceOf(symbol)` returns the newest of the quote and the account's price, and `account` values holdings with it. Never call `client.getQuote` from a screen. Between sessions the server values holdings at the exchange's close ([KIS](broker-kis.md)).

**Cancelling a strategy's sale.** A person's order is cancelled at once. A strategy's sale asks first (`CancelSaleDialog`), because the strategy [does not repeat it in that session](risk-and-execution.md#orders-that-must-fill) unless a more urgent reason appears. For a stop-loss the dialog says that nothing protects the shares until the next session or `지금 한 번 실행`. `strategySaleReason` reads the reason from the same words as `workflow/exit_signal.py`. Strategy orders show that reason in words and never the stored rationale.

`submitOrder` returns `accepted`, `rejected`, `ended`, `unresolved` or `refused`. Replaying a finished order answers with a success status, so the desk reads the record: a replayed rejection is `rejected`, and a replayed cancelled order is `ended`, also after a partial fill.

An `unknown_submit` order without a broker number blocks new buys of its symbol, and no sync can clear it. `ResolveOrderDialog` settles it from the dock's order row and from the unconfirmed list on the ticket. The server asks the broker first and may overrule the operator ([resolution rules](risk-and-execution.md)). The dialog sends nothing to the broker.

## AI pane

`AgentPane` has 대화 and 감시. The contract for answers, change sets and watches is in [copilot.md](copilot.md).

- **What a question is about.** The chip names, in this order, the object a screen passed to `askAgent`, the selected block, the open strategy, or the stock on the chart. Removing it sends nothing about it.
- **Stopping.** The stop button sits below every view while an answer runs, and Escape does the same. It frees the input at once and closes the request. The pane then asks the server whether the turn had already finished, and says "바뀐 것은 없습니다" only when the server confirms it.
- **Strategy changes.** The pane reaches the editor only through `lib/strategy-editor-bridge.ts`. `ChangeSetCard` records which rows are in the canvas by canvas key, so undo and redo in the editor also change the rows. An unknown key locks the rows and offers to ask again.
- **Order drafts** go through `openTicket`. The pane has no path to an order, a schedule or a limit, and it links to the strategy list for a deletion.
- **Watches** are read every minute, also while the pane is closed. The tab counts those that fired since the user last looked, because a notification channel is optional.

## Chart

`ChartScreen` draws with `lightweight-charts`, pinned to an exact version. Its licence requires the TradingView notice and link, so keep `attributionLogo` on and the notice in 설정 and `frontend/public/third-party-notices.txt`.

- **History.** `useBarHistory` asks for `start` and adds warm-up days for the longest indicator. On 409 `history_not_loaded`, choosing a range starts the [backfill job](market-history.md) at once, and a range restored from the last visit asks first. Until the prices arrive, the range button and a line above the chart say from which day the chart starts. A server without ranges gives 365 bars, and longer ranges are disabled with the reason.
- **Indicators.** [indicators.ts](../../frontend/src/lib/indicators.ts) repeats the formulas in `backend/app/workflow/nodes.py`. After changing one there, run `frontend/scripts/indicator_golden.py` and the frontend tests.
- **Numbers.** The canvas gets floats. The readout, the ticket and saved lines keep decimal text.
- **Lines.** `serverDrawingStore` keeps lines per symbol on the server and sends only the changed ones. `그은 선` lists them, each with a delete button. Lines that an older version kept in the browser move to the server on the first load.
- **Own prices.** The average cost and open limit orders are price lines, which take no part in the scale. The readout also writes the average cost, because its line can be outside the visible prices.
- **Fills.** Markers come from `GET /orders`, grouped by day and side. A marker opens its order in the dock.

## 오늘, 발굴 and 설정

- **할 일.** `buildAttention` in [attention.ts](../../frontend/src/components/today/attention.ts) builds the list from approvals, orders, schedules, the account, the limits, the alerts and the stored notices. It says "nothing" only when all seven answered. A failed read is an item of its own. Limits count from 80% of their value, with the server's formulas.
- **A stop that does not work.** `stopTroubles` reads `StrategySchedule.notices` and `holdings`: a sale given up, waiting or withheld, disputed shares, a change of the account that is being checked, shares that a stop left with the upgrade, and an order list of the broker that cannot be read (`order_lists_down`). These rows come first after the halt, never go behind "show more", and count in the badge of 오늘. A paused strategy and one that only reports have none.
- **Stored notices.** `GET /owner-notices` brings what no channel delivered, and every critical alert. A notice that has a row of its own is left out (`SHOWN_ELSEWHERE`). Only 확인함 marks one as seen. A partly guarded position shows until its notice was read, and stays visible in 운용 and 보유.
- **Whose shares.** 운용 shows for each stock what the strategy may sell, what is in doubt and what it leaves alone, and why shares that count as guarded may still not be sold: paused, only reporting, approval needed, no stop in the rule. 내 주식 수 알려주기 shows what follows before it sends the count. Its numbers stay as they were read, because the answer carries their `state`. On `changed_since_shown` it shows the new ones and asks again. The stop prices use what the strategy paid, not the average of the account. 보유 names the strategies that bought a position.
- **Starting.** `useStartGate` wraps every action that starts a strategy. On `outside_trading_unconfirmed` it shows the outside orders and the server's text, and starts only after 알고 시작하기.
- **A smaller sale.** An approval card says before the decision how many shares would be sold now, and afterwards how many were ordered, with the reason.
- **Old tests.** A stored verdict becomes `stale` when the rule changes and also when an update improves the checks. If the tested revision is the saved one, `staleReason` says that the rule is unchanged and nothing is broken.
- **Decisions.** The server writes two receipts for one automatic order. `joinDecisions` keeps the one with the real outcome and gives it the schedule of the other. An order that was announced but never recorded shows as not sent. An unconfirmed order counts neither as bought nor as refused.
- **Equity history** breaks the line at `missing_dates` and never joins the gap.
- **Counting.** A paused strategy is not counted as running. The words for the actions are 멈추기 and 다시 시작 on every screen.
- **Scan.** `GET /radar/briefing` carries `progress`: its scope, the number of read and all symbols, and the seconds left at the pace of the last five. The scan runs on the server, so leaving the screen does not stop it, and `useRadar` picks it up again. After 60 seconds without an answer the screen says that it lost the scan.
- **Ranking.** A ranking is shown as unusable when fewer than 70% of its stocks have a score, and offers to load the prices first. The form and a running download survive leaving the screen.
- **Finding.** Signals, rankings and filings end in `RowActions`: chart, ticket or a new strategy. Rows the server marks as examples (`curated_snapshot`) are never shown. Strategies made here ask before each order, and replacing a saved one needs a confirmation and its revision.
- **Limits.** `changesBetween` decides what is looser. A looser limit, looser defaults and a peak reset all need a reason of 4 characters, which the server checks again. After a save, `마지막 변경 되돌리기` puts the earlier values back through the same check.
- **Risk check.** A PAPER account without a US holding gets no warning about its unused dollars ([decision](../../.agents/notes/implemented/bug-fix/2026-12-25-idle-paper-dollars.md)).
- **What stops a sell.** The halt, a closed market when `정규장에만 주문` is on, and selling more than is held. No amount, weight or loss limit does ([risk](risk-and-execution.md)). Help texts must say exactly this.
- **Links.** `/settings?tab=limits|risk|night|alerts|ai|display` and `/discover?tab=rank` or `/discover?tab=people&source=13f|us|kr`.

## Known limits

- The server has no watchlist and no per-fill records. 관심 is stored in the browser, and 체결 shows an order's average fill price and last update.
- Market state comes from `GET /market/calendar`. Without it the UI knows only weekday and time, so it says "정규장 시간" and never "개장".
- 오늘 has no profit per strategy, because the server does not compute one. It shows today's orders and the range from the last test.
