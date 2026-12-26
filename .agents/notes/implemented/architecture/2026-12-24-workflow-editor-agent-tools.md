# Agent Note: Typed Input Ports and Atomic Workflow Patches

Status: implemented

## Problem

Chat edits came from a regex translator; the model never produced operations. The translator applied the clauses it recognized and dropped the rest. "add 5% stop, set allocation to 20%" set allocation to 5%, "add RSI and Bollinger" added only RSI, and "delete the AI node" could be read as deleting the workflow. When no name matched, workflow deletion targeted the first saved workflow.

The semantic validator also accepted graphs that never trade: an `order_intent` with no input, or price data wired into a `position_sizer`. Edges and config references could be edited separately, so they could disagree.

## Decision

- **Ports live on the node class.** Each registered node declares its inputs (config field, accepted upstream types, required, many) next to its config model. `GET /api/v1/workflows/node-types`, the semantic validator, and the patch engine all read that declaration.
- **The config reference is the connection.** Patch operations edit references; the patch engine derives the edges of every node it touches. `connect`, `disconnect`, `add_node`, `update_node_config`, and the older edge operations share this path, so an edge and its reference cannot diverge.
- **Batches are atomic.** `apply_workflow_patch` returns a fully validated candidate or raises `WorkflowValidationError` with structured issues. It never returns a partial result.
- **Removal keeps the graph connected.** Removing a signal node reconnects its consumer to the node's own signal source. Removing an indicator also removes the conditions that read it, and a logic gate left with one source is replaced by that source. Removal that would cut the sizer or order node off is rejected, and so is removal that would make a filter the entry signal, change the traded symbol, or let a gate that never sells start selling.
- **What the chat may build** is decided in [confirmed sentences](2026-12-26-confirmed-sentences.md). It uses the same patch operations.
- **Strict checks run on save and patch only.** Loading, listing, scheduling, and replaying a stored workflow keep using structural and config validation.

The Copilot still only proposes. A person applies each card, and chat can only tighten `execution_policy`.

## Alternatives considered

1. **Have the model return a whole `WorkflowGraph`.** Rejected because untouched nodes and coordinates can change without the user asking, and errors cannot be tied to one operation.
2. **Extend the regex translator that drops what it does not know.** Rejected because a partial match looks like success.
3. **Keep edges as the source of truth and infer references.** Rejected because an edge cannot say which side of a condition it feeds.
4. **Apply the strict checks when a workflow loads.** Rejected because a stored draft that was accepted before could no longer be opened and repaired.

## Consequences

- Saving an incomplete graph now returns `422`. The stored version stays loadable.
- A new node type must declare `label_ko`, `label_en`, and `inputs`.
