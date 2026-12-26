# Agent Note: Sales that fill

Status: implemented

## Problem

A strategy with `order_kind: limit` sold with a limit at the last close. Over ten real years KODEX 200 with a 200-day rule missed 8 sales and 16 purchases. A Samsung golden cross returned 7.1% with limits and 31.5% with market orders. A stop that misses leaves the loss running. All US strategies used limits, because KIS takes no US market orders. Nobody looked at an open sale again, and an unfilled one from yesterday reserved the shares and blocked today's exit.

## Decision

- Every strategy sale is a `MarketOrderSpec`. `order_kind` is a choice about purchases.
- New strategies also buy at market. Saved ones keep what they say.
- The execution engine, not the graph, turns a market order into a limit that fills at once where the exchange has none. The [reference](../../../../docs/subsystems/risk-and-execution.md#orders-that-must-fill) lists the rules and the follow-up of open sales.
- A strategy sees its unfilled orders and proposals when it sizes the next one.

## Alternatives considered

- **A setting for the order type of sales.** Its only other value leaves positions unprotected.
- **Migrating saved graphs to market.** It would rewrite the user's choice for purchases, and new versions of old graphs would lose their test results.
- **Pricing US orders in the KIS adapter.** The stored order would then lack the limit that reconciliation compares, and the adapter would need a second quote.
- **A wide limit instead of the follow-up.** Brokers refuse prices far from the market, and a price can fall through any limit.
- **Replacing every open sale at each run.** A KR market order cannot be improved, and cancelling it loses its place in the queue.
- **Sending the new order before the old one is final.** Both could fill. The engine later [stopped sending at all](2026-12-25-one-place-decides-sales.md).
- **New strategies buying with limits.** A missed purchase makes a strategy do something else than its rule, without a word. It is no question of return. On ten years of KIS bars, 90% of equity and sales at market, five strategies bought at market or with a limit at the close: Samsung 5/20 cross 64% against -15% (17 missed), AAPL RSI 206% against 184% (7), AAPL breakout 298% against 294% (6), KODEX 200 above its 200-day line 147% against 164% (16), Samsung volume rule 78% against 99% (4).

## Consequences

- A backtest of a US strategy now pays slippage on sales. The recorded results of 28 shipped US strategies changed, and no KR one.
- A sudden fall of more than 3% between the quote and the order delays a US exit by about three minutes.
- A stock without buyers cannot be sold. The alert says so.
- A strategy with a waiting purchase proposal does not buy until it is decided or has expired.
