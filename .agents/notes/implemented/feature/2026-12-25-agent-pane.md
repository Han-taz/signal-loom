# Agent Note: Agent pane with live steps

Status: implemented

## Problem

The old chat panel showed a spinner until the whole answer was ready, applied strategy changes only as a whole, and had its own window events to reach the editor and the order form. A stopped turn claimed that nothing had changed, although the server may have finished it. Every order in the decision log carried the reason "strategy condition met", also one the user typed.

## Decision

- `/copilot/stream` sends a record when a tool starts and when it ends. Both agent loops report through one `StepReporter` in `backend/app/copilot/turn.py`.
- The browser names a new chat, so it can look up a turn it stopped before the first answer arrived.
- `AgentPane` replaces `CopilotPanel`. It reaches the editor only through `lib/strategy-editor-bridge.ts` and the ticket only through `openTicket`.
- A chat cannot delete a strategy. It links to the strategy list.
- `ExecutionEngine.process_intent` takes the `ExecutionChannel` that wanted the order, and the receipt of a manual order says `MANUAL_ORDER`.

## Alternatives considered

- **Show invented steps on a timer.** Rejected: the user would read work that did not happen.
- **Poll a progress endpoint.** Rejected: it needs shared state per turn, and the stream already ends with the connection.
- **Stream the model's words.** Rejected for now: the model replies in JSON, so half an answer is not readable text.
- **Relabel manual receipts in the browser.** Rejected: the log, the export and the agent would still give the wrong reason.

## Consequences

Receipts written before this change keep their old reason. An older frontend cannot read a receipt with `MANUAL_ORDER`, so both parts ship together. `/copilot/turn` still answers in one piece for scripts and tests.
