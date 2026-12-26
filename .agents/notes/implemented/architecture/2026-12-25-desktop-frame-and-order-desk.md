# Agent Note: One desktop frame and one order desk

Status: implemented

## Problem

Every page mounted its own shell, status poll and copilot drawer, so panels lost their state on navigation. Three forms placed orders with different key handling: one could buy twice after a timeout, and one showed a replayed rejection as a success. One failed status read disabled the halt button.

## Decision

The root layout mounts one frame with a right pane and a bottom dock in their own grid cells. `TradingProvider` owns halt state, account, orders and approvals, each with its own failure state. `OrderDesk`, a class without React, is the only caller of `POST /orders/intents` and holds the key rules. Halting depends on no other request. [desktop-frame.md](../../../../docs/subsystems/desktop-frame.md) states the contract.

Candles use `lightweight-charts` with lines drawn through its primitives. Chart indicators are repeated in TypeScript and compared with values the backend's functions produce.

## Alternatives considered

- **Keep an order form per feature and share a hook:** The hook would still leave three places that decide what counts as success.
- **Store the unresolved key only in memory:** A reload would mint a new key while the first order may be at the broker.
- **Free panel grid:** Its default layout clipped the order form in the product study, and no fixed check could cover every arrangement.
- **Ask the server for indicator values:** Each change of a period would need a request, and the chart has to redraw while the user types.
- **Hand-written SVG candles:** Ten years are about 2,500 bars, each with several shapes.
- **Red for halt and errors:** Red already means a price rise, so problems are amber with an icon.

## Consequences

- **Bought:** The ticket, the assistant and half-typed text survive navigation, and every order path has the same tests.
- **Cost:** Screens must run inside the providers, so tests render through `src/test/render-app.tsx`.
- **Cost:** An indicator change in Python needs its TypeScript twin. A golden test fails until both agree.
- **Limit:** Watched symbols, chart lines and unresolved keys live in one browser.
