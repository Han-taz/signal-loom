# Agent Note: idle paper dollars and holdings between sessions

Status: implemented

## Problem

A KIS paper account starts with 100,000 dollars beside its won, and most owners never use them. The X-Ray counted them as currency exposure, so a won-only portfolio always read 위험 주의 for a reason the owner cannot act on. Separately, the KIS balance values a holding at the after-hours price while its quote says the exchange close, so one screen showed two current prices.

## Decision

- `without_idle_paper_dollars` leaves the dollars out of the X-Ray when the mode is PAPER and no US stock is held. The report carries the amount as `idle_paper_usd`, and the screen states that it was left out. The order checks of `RiskManager` do not change.
- `ClosingPrices` replaces the balance's price with the last KRX close between sessions, for value and profit too. During a session the balance's price stays.

## Alternatives considered

- **Leave the dollars out in LIVE as well:** Rejected. Real dollars are real exposure.
- **Raise the currency threshold:** Rejected. It would hide exposure for owners who do hold US stocks.
- **Show both prices with their sources:** Rejected as the default. The owner compares one holding with one quote, and two values of one profit need an explanation on every screen.
- **Trust the after-hours price:** Rejected. Strategies, charts and tests all use the daily close.

## Consequences

- **Bought:** A warning on the risk check is about something the owner chose, and one stock has one price on a screen.
- **Cost:** The value differs from the KIS app after 15:30 by the after-hours change. The badge says that the price is a close.
