# Agent Note: One Document for the Strategy Graph and the Sentences

Status: implemented

## Problem

The studio had three editors for one strategy: easy mode, a guided form and a canvas. Each showed only part of the rule. The canvas ran left to right and needed zooming, the form hid the connections, and easy mode could not show an edited rule. A strategy that never sold looked complete in all three.

## Decision

One `EditorDoc` with two views that are always on screen together: a graph and an outline with five fixed sections. A reader (`rule-flow.ts`) works out what buys and what sells, and both views draw its answer. Values are edited in the sentence itself. The editor lays the graph out from top to bottom with entry left and exit right, and routes its own lines. Other screens reach the open strategy only through `strategy-editor-bridge.ts`.

## Alternatives considered

- **A text language as the source of the graph:** Rejected. Stored strategies, the agent tools and the backend share `WorkflowGraph`, and a second format needs conversion both ways.
- **Automatic layout with ELK or dagre:** Rejected. Neither keeps entry and exit in fixed columns, and both add a dependency for graphs of at most 64 blocks.
- **Rewriting stored positions on open:** Rejected. The agent's change sets hash the graph, so a silent move would make every proposal stale.
- **A separate block for "sell when the condition ends":** Rejected. The engine has one condition with two directions. A dashed copy in the exit column shows it without changing what is saved.
- **Asking before every departure with unsaved work:** Rejected. The work is kept in the browser instead, and the question remains only when that fails.

## Consequences

- `rule-flow.ts` repeats the backend's signal rules and has to change with `nodes.py`.
- Block heights are fixed, so a new kind of block needs a height and must fit it.
- Unsaved work stays in one browser. Another device does not see it.
