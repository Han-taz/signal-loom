# Frontend Defensive Patterns

Review checks for `frontend/` Next.js dashboard and `@xyflow/react` strategy studio.

## Never let stale polling overwrite newer state

- **Defect prevented:** Slow responses from an earlier balance/order poll arriving after a newer WebSocket update and reverting the UI to stale numbers.
- **Review check:** Cancel in-flight fetches with `AbortController` on unmount/parameter change, and ignore responses older than the latest sequence number or server timestamp.
- **Kill Switch:** Invalidate and abort outstanding polls before a mutation. Skip polling until it settles. Block manual orders and non-dry-run schedule starts when trading is halted, pending confirmation or unverified. A failed mutation must not flip the last confirmed state.
- **Halt stays available:** Offer a halt whenever the status is unknown, unverified or not yet loaded. Offer a resume then too, or an unreadable status traps the owner in a halt. Its dialog says that the state is unknown, and the screen says running only after the server confirms it.

## Keep one order key until the outcome is known

- **Defect prevented:** A second click after a timeout buys twice, or a replayed rejection appears as a success.
- **Review check:**
  - No screen posts an order. It calls `openTicket`, and `OrderDesk` keeps the key until the outcome is known (`frontend/src/lib/trading/order-desk.ts`).
  - A 2xx response is not a success by itself. Check the record for `rejected`, `cancelled`, `unknown_submit`, and `pending_submit` before you show one (`frontend/src/lib/order-status.ts`).

## Make TradingMode (PAPER vs LIVE) and Kill Switch unmistakable

- **Defect prevented:** Operator editing or triggering a strategy while thinking they are in Paper mode when Live mode is active.
- **Review check:**
  - Persistent top-level badge displays `PAPER` vs `LIVE` from backend state on every page.
  - Switching to `LIVE` or toggling Kill Switch requires explicit confirmation UI and waits for backend confirmation ([F.2](../core-guidelines/frontend.md#f2)).

## Keep React Flow graph serialization lossless and schema-versioned

- **Defect prevented:** Saving a visual strategy drops backend-required `schema_version` or node `config` fields, or strips layout positions on reload.
- **Review check:** Round-trip tests verify `WorkflowGraph -> React Flow nodes/edges -> WorkflowGraph` preserves `schema_version`, node IDs, typed `config`, and UI coordinates without loss.
- **Review check:** Edits to a node input change its config reference and its edge together through `frontend/src/lib/workflow-editor.ts`, never one without the other.
