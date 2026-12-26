# Strategy Editor

`/strategies/new` starts a strategy and `/strategies/[id]` edits one. Both end in `StrategyEditor`, with three tabs over one unsaved document: 규칙, 검증, 운용. The rule tab shows a graph and an outline of sentences side by side.

## One document, two views

- `EditorDoc` ([workflow-editor.ts](../../frontend/src/lib/workflow-editor.ts)) is the only state. A block's `config` holds its connections and the lines repeat them. Every edit changes both.
- [rule-flow.ts](../../frontend/src/lib/rule-flow.ts) reads what buys and what sells from the blocks. The two columns of the graph and the sections of the outline both come from it. It repeats the signal rules of `ConditionFilterNode`, `LogicGateNode`, `PositionGuardNode` and `AISignalNode`, so change it with them.
- [rule-text.ts](../../frontend/src/lib/rule-text.ts) turns a block into sentence parts. A part with a value is edited where it stands, in either view.
- The outline always has 대상, 살 때, 팔 때, 크기, 실행. An empty section that changes what the strategy does says so in amber. A strategy that sells nothing says "팔지 않습니다".
- [workflow-validate.ts](../../frontend/src/lib/workflow-validate.ts) checks every edit. A problem stands on the sentence and on the block, and an error stops the save. Server rejections with a `node_id` show in the same places.

A condition that buys when it is true and sells when it is not is one block. The exit column draws its selling side as a dashed copy that is not stored.

## Names and warnings

- `POST /workflows/name` answers with a free name that says the rule, or null when the rule is too complex for one. The editor offers it when the name was generated and no longer fits. It never renames by itself.
- `POST /workflows` gives a name that another strategy has a number, and the editor takes the name from the answer. On startup the server tidies duplicates that an older version stored.
- [rule-warnings.ts](../../frontend/src/lib/rule-warnings.ts) warns about a rule that is valid and still useless: a sell rule equal to the buy rule, one that never bought or one that never sold in the preview. A new sell formula starts with the opposite of the usual buy rule.

## Settings a saved rule leaves out

The server fills them in, so the editor must show the same: a missing `own_shares_only` is on, and a missing `reentry_cooldown_bars` is 3 (`DEFAULT_COOLDOWN_BARS`). The rule text always says that nothing is bought again on the day of a stop or target.

## Placement

[rule-layout.ts](../../frontend/src/lib/rule-layout.ts) places the blocks from top to bottom and routes the lines around them. Stored `ui_position` values stay as they are until the user moves a block or uses 자동 정렬. A stored placement is used on screen only when it runs downwards.

Block heights are fixed per type and setting, and `RuleGraph` passes the connection points to React Flow. Do not let React Flow measure them: a node rebuilt before it is measured loses its lines.

## Editing

| Action | Mouse | Keyboard |
|---|---|---|
| Whole condition | 사는 조건 추가, 파는 조건 | Same buttons, search, Enter |
| Block after a block | `+` under it, or drop a line on empty space | `A` |
| Block on a line | `+` on the line, or drag from 블록 추가 | |
| Connect | Drag a line. Blocks that do not fit fade and give the reason | `C` lists every block, with the reason |
| Move between blocks | | Arrow keys. Up and down follow the lines |
| All settings | Double click | Enter, and Escape to return |
| Duplicate, copy, paste, delete | Toolbar on the block | Cmd+D, Cmd+C, Cmd+V, Delete |
| Undo, redo, save | Header | Cmd+Z, Cmd+Shift+Z, Cmd+S |

A removal that would change what a gate trades is refused with the reason ([workflow-engine.md](workflow-engine.md)).
A condition that only sells cannot replace the buying condition on a block that reads one signal. The refusal names where to add it. A gate that waits for a buy and a sell on the same day is called out as a rule that never buys.

## Matched days and trades

After each edit that changes the rule, `useRulePreview` waits 450 ms and calls `POST /quant/preview` ([quant-analysis.md](quant-analysis.md)). The counts stay grey until the new answer arrives. Without stored prices the strip offers the backfill. No return is shown here.

## Saving and unsaved work

- A save sends the revision the document came from. A conflict offers a copy, the saved version, or an overwrite, and never chooses.
- Unsaved work is kept per strategy in `localStorage` and restored with its base revision, so a newer saved version still conflicts. The page warns before leaving only when the browser refuses to keep it.
- A new strategy gets an ID that no saved strategy uses. Nothing is stored on the server before 저장.

## A new strategy

Sentence, library, blank and four questions all produce a `WorkflowGraph` and show it in both views before the editor opens. The sentence screen lists the clauses, the assumptions and every part that was not understood, as [`understanding`](workflow-engine.md#strategy-sentences) returns them, and offers the sentences of `suggestions`. The rule, test and run tabs warn when one share costs more than one purchase may ([OneShareNotice.tsx](../../frontend/src/components/strategy/OneShareNotice.tsx)): the share of the account in the rule, or the limit of one order. Links with `exchange`, `ticker` and `technique` open the four questions filled in, with a warning for a value that is not known.

## Contracts for other screens

- [strategy-editor-bridge.ts](../../frontend/src/lib/strategy-editor-bridge.ts) is how the agent pane reads the open strategy, previews a proposal, and applies one as a single undo step. It refuses a proposal for another canvas or strategy, and one that raises `execution_policy`. It never saves.
- [strategy-tabs.ts](../../frontend/src/components/strategy/strategy-tabs.ts) defines what 검증 and 운용 receive.
