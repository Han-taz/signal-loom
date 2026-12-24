# Frontend Defensive Patterns

Review checks for `frontend/` Next.js dashboard and `@xyflow/react` strategy studio.

## Never let stale polling overwrite newer state

- **Defect prevented:** Slow responses from an earlier balance/order poll arriving after a newer WebSocket update and reverting the UI to stale numbers.
- **Review check:** Cancel in-flight fetches with `AbortController` on unmount/parameter change, and ignore responses older than the latest sequence number or server timestamp.
- **Kill Switch:** Invalidate and abort outstanding polls before a mutation. Skip polling until it settles. Block manual orders and non-dry-run schedule starts when trading is halted, pending confirmation or unverified. A failed mutation must not flip the last confirmed state.

## Make TradingMode (PAPER vs LIVE) and Kill Switch unmistakable

- **Defect prevented:** Operator editing or triggering a strategy while thinking they are in Paper mode when Live mode is active.
- **Review check:**
  - Persistent top-level badge displays `PAPER` vs `LIVE` from backend state on every page.
  - Switching to `LIVE` or toggling Kill Switch requires explicit confirmation UI and waits for backend confirmation ([F.2](../core-guidelines/frontend.md#f2)).

## Keep React Flow graph serialization lossless and schema-versioned

- **Defect prevented:** Saving a visual strategy drops backend-required `schema_version` or node `config` fields, or strips layout positions on reload.
- **Review check:** Round-trip tests verify `WorkflowGraph -> React Flow nodes/edges -> WorkflowGraph` preserves `schema_version`, node IDs, typed `config`, and UI coordinates without loss.
- **Review check:** Edits to a node input change its config reference and its edge together through `frontend/src/lib/workflow-editor.ts`, never one without the other.
