# API and Workflow Defensive Patterns

Review checks for `backend/app/workflow/`, `backend/app/api/`, and WebSocket services.

## Reject cycles, dangling edges, and runaway graphs at load time

- **Defect prevented:** Infinite loops or orphaned subgraphs stalling the scheduler or exhausting LLM budgets.
- **Review check:** `WorkflowGraph` validates DAG acyclicity (topological sort), node type existence in `NODE_REGISTRY`, and maximum node/execution timeout limits before saving or running.

## Propose only complete chat edits

- **Defect prevented:** A chat request that is partly followed, or applied to the wrong node or workflow, looks like success.
- **Review check:**
  - Chat edits go through `apply_workflow_patch`; no handler builds or alters graph JSON itself.
  - A card needs a validated candidate that differs from the base. Rejected edits return structured issues and no proposal.
  - Without a model, one word the rule parser does not understand refuses the whole message.
  - An ambiguous node or workflow leads to a question. Deletion never falls back to a default workflow.
  - New node types declare `inputs`, and a test covers a rejected connection.

## Sandbox and bound `CodeNode` and AI nodes

- **Defect prevented:** User-written `CodeNode` or prompt-injected AI output executing unbounded network calls, reading `.env` secrets, or hanging indefinitely.
- **Review check:**
  - `CodeNode` executes with explicit timeout, restricted imports/builtins, and no access to `BrokerAdapter` credentials or raw `os.environ`.
  - Every AI node enforces a per-run timeout, max token limit, daily LLM budget check, and strict Pydantic schema parsing ([P.1](../core-guidelines/prompt.md#p1)).
  - Untrusted external text (news articles, web snippets) is wrapped as data input and never concatenated into system instructions.

## Handle WebSocket disconnects without losing state

- **Defect prevented:** Silent WebSocket drops leaving strategies running on stale prices or missing fill notifications.
- **Review check:**
  - WebSocket clients track `last_message_at` heartbeat and mark feed health as `DEGRADED` when stale.
  - Strategies that rely on real-time prices fail closed when feed health is `DEGRADED`.
  - Reconnect restores subscriptions and triggers a REST reconciliation pass for open orders and balances.

## Normalize FastAPI error responses

- **Defect prevented:** Exposing stack traces or internal broker payloads to the UI, or returning HTTP 200 on rejected risk checks.
- **Review check:** Domain exceptions map to explicit HTTP status codes (`400`/`422` validation, `409` idempotency/state conflict, `423` Kill Switch active, `502`/`503` upstream broker unavailable) with structured `{code, message, detail}` bodies.

## Cancel model calls when the client leaves, never order writes

- **Defect prevented:** A user cannot stop a stalled chat answer, or stops it on screen while the server keeps calling the model.
- **Review check:**
  - Chat turn routes run through `_run_turn_while_connected`, which cancels the turn on client disconnect.
  - The frontend proxy forwards a browser abort only for `copilot/turn` and `copilot/stream`. Orders and other writes finish so their outcome is recorded. `orders`, `approvals` and `schedules` (run now) get 90 seconds instead of 30, because simultaneous orders wait for each other.
