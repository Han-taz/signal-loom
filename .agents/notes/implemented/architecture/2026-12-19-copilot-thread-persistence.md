# Agent Note: SQLite Copilot Thread Persistence & Multi-Session History

Status: implemented

## Problem

SignalLoom's A2UI Copilot previously kept conversation messages, A2UI surfaces, and selected model state solely in frontend React `useState` inside `CopilotPanel`, while `CopilotDrawerButton` unmounted the panel whenever closed. Closing the drawer, switching pages (`/` ↔ `/studio`), refreshing the browser, or opening SignalLoom on another device immediately erased the conversation.

## Decision

Persist Copilot conversations in the existing async SQLite WAL database (`StateStore`) via two normalized tables (`copilot_threads` and `copilot_messages`) exposed through `/api/v1/copilot/threads`:

- **Schema:**
  - `copilot_threads (thread_id PK, title, model, page, created_at_utc, updated_at_utc)` indexed on `updated_at_utc DESC`.
  - `copilot_messages (message_id PK, thread_id FK CASCADE, seq, role, text, intent, model_used, surfaces_json, suggestions_json, order_draft_json, proposal_id, created_at_utc)` indexed on `(thread_id, seq ASC)`.
- **Automatic persistence & hydration:** `POST /api/v1/copilot/turn` creates or appends to `thread_id`, stores both user and assistant messages (including serialized A2UI v1.0 envelopes, follow-up suggestions, and order draft payloads), and hydrates recent SQLite turns when `history` is omitted. `POST /api/v1/copilot/action` persists action acknowledgments and `deleteSurface` envelopes so completed cards stay settled across reloads.
- **Proposal expiry safety (`B.1`):** `GET /api/v1/copilot/threads/{thread_id}` checks every persisted `proposal_id` against `WorkflowPatchProposalStore.is_active()` and returns `expired_proposal_ids`. Restored cards whose 15-minute single-use HMAC proposals expired or were already consumed render as stale/non-executable while keeping the conversation readable.
- **Frontend sync:** `CopilotPanel` automatically loads the active/latest thread from SQLite on mount, caches the active `thread_id` / selected model / unsent draft in `localStorage` for instant reopen, broadcasts `COPILOT_THREAD_SYNC_EVENT` between the right-docked sheet and Studio split view, and provides an inline thread history picker (switch, create new chat, delete).

## Alternatives considered

1. **Browser `localStorage` only:** Rejected because conversations would not survive switching devices (e.g., Mac Mini ↔ MacBook) or clearing browser storage, and backend multi-turn hydration would still depend on client-supplied history payloads.
2. **Keep `CopilotPanel` mounted off-screen (`display: none`) without persistence:** Rejected because page navigation or browser refresh would still lose all messages, and keeping modal subtrees mounted complicates accessibility and focus management.
3. **Persist executable workflow proposals permanently in SQLite:** Rejected to preserve single-use 15-minute HMAC proposal expiry and prevent accidental replay of stale workflow diffs after canvas mutations.

## Consequences

- SQLite `PRAGMA foreign_keys = ON` guarantees deleting a thread cascades cleanly to its messages.
- Existing `POST /api/v1/copilot/turn` and `/action` callers without `thread_id` remain fully backward-compatible (a new thread ID is minted and returned).
- Copilot remains strictly isolated from `app.brokers.*`, `app.engine.execution`, and `app.scheduler` (`B.1`).
