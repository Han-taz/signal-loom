# Agent Note: Typed Input Ports and LLM Workflow Editing Tools

Status: implemented

## Problem

Chat edits came from a regex translator; the model never produced operations. The translator applied the clauses it recognized and dropped the rest. "add 5% stop, set allocation to 20%" set allocation to 5%, "add RSI and Bollinger" added only RSI, and "delete the AI node" could be read as deleting the workflow. When no name matched, workflow deletion targeted the first saved workflow.

The semantic validator also accepted graphs that never trade: an `order_intent` with no input, or price data wired into a `position_sizer`. Edges and config references could be edited separately, so they could disagree.

## Decision

- **Ports live on the node class.** Each registered node declares its inputs (config field, accepted upstream types, required, many) next to its config model. `GET /api/v1/workflows/node-types`, the semantic validator, the patch engine, and the model's tool catalog all read that declaration.
- **The config reference is the connection.** Patch operations edit references; the patch engine derives the edges of every node it touches. `connect`, `disconnect`, `add_node`, `update_node_config`, and the older edge operations share this path, so an edge and its reference cannot diverge.
- **Batches are atomic.** `apply_workflow_patch` returns a fully validated candidate or raises `WorkflowValidationError` with structured issues. It never returns a partial result.
- **Removal keeps the graph connected.** Removing a signal node reconnects its consumer to the node's own signal source. Removing an indicator also removes the conditions that read it, and a logic gate left with one source is replaced by that source. Removal that would cut the sizer or order node off is rejected, and so is removal that would make a filter the entry signal, change the traded symbol, or let a gate that never sells start selling.
- **The model edits through tools.** `backend/app/copilot/workflow_agent.py` runs `get_workflow`, `list_node_types`, `edit_workflow`, `create_workflow`, and `propose_delete_workflow` over the existing JSON envelope. Rejected edits go back to the model as structured errors, for at most three repairs. The final message must report every requested change as `done` or `not_done`; the server rejects a report that contradicts what it recorded.
- **The rule parser is all-or-nothing.** `backend/app/copilot/rule_edits.py` runs only when no model answers. Every word of every clause must be understood, otherwise nothing is proposed. A new name that may contain another request must be quoted, and a create request whose buy and sell sides do not match the compiled rules is refused.
- **Strict checks run on save and patch only.** Loading, listing, scheduling, and replaying a stored workflow keep using structural and config validation.

The Copilot still only proposes. A person applies each card, and chat can only tighten `execution_policy`.

## Alternatives considered

1. **Have the model return a whole `WorkflowGraph`.** Rejected because untouched nodes and coordinates can change without the user asking, and errors cannot be tied to one operation.
2. **Use each provider's native function calling.** Rejected because the nine supported providers differ in tool schemas, and some proxies do not support them. The JSON envelope already works for all of them.
3. **Extend the regex translator.** Rejected because free-form requests are open-ended, and a partial match looks like success.
4. **Keep edges as the source of truth and infer references.** Rejected because an edge cannot say which side of a condition it feeds.
5. **Apply the strict checks when a workflow loads.** Rejected because a stored draft that was accepted before could no longer be opened and repaired.
6. **Show a card for the valid part of a failed edit.** Rejected because a partly followed instruction is the defect being fixed.

## Consequences

- Saving an incomplete graph now returns `422`. The stored version stays loadable.
- A new node type must declare `label_ko`, `label_en`, and `inputs`.
- The server proves that a candidate is valid and that the card lists its real differences. It cannot prove that the model understood the request, so the card labels the per-request report as the model's own and shows it beside the server-computed changes.
- A model edit takes at least two model calls, one for the tool call and one for the report.
