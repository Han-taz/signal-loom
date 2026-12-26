import { describe, expect, it } from "vitest";

import { addCondition, addGuard, blankGraph, CONDITION_STARTS } from "@/lib/rule-actions";
import { readRuleFlow } from "@/lib/rule-flow";
import { BLOCK_WIDTH, blockHeight, flowsDown, GRAPH_WIDTH, layoutRule, NOTE_HEIGHT, openDoc, tidy, type RuleLayout } from "@/lib/rule-layout";
import { BUILTIN_BLOCKS as catalog } from "@/lib/workflow-blocks";
import { docFromGraph, type EditorDoc } from "@/lib/workflow-editor";
import { flowToWorkflowGraph, STRATEGY_PRESETS } from "@/lib/workflow-graph";

const layoutOf = (doc: EditorDoc) => layoutRule(doc, catalog, readRuleFlow(doc, catalog));

function boxes(doc: EditorDoc, layout: RuleLayout) {
  return [
    ...doc.nodes.map(({ id, data }) => ({ id, ...layout.positions.get(id)!, height: blockHeight(data.nodeType, data.config) })),
    ...layout.mirrors.map(({ id, x, y }) => ({ id, x, y, height: NOTE_HEIGHT })),
    ...(layout.noExit ? [{ id: "none", ...layout.noExit, height: NOTE_HEIGHT }] : []),
  ];
}

/** Every pair of overlapping blocks, and every line that runs through a block. */
export function pictureProblems(doc: EditorDoc): string[] {
  const layout = layoutOf(doc);
  const all = boxes(doc, layout);
  const problems = all.flatMap((a, index) => all.slice(index + 1)
    .filter((b) => a.x < b.x + BLOCK_WIDTH && b.x < a.x + BLOCK_WIDTH && a.y < b.y + b.height && b.y < a.y + a.height)
    .map((b) => `${a.id} overlaps ${b.id}`));
  for (const box of all) if (box.x < 0 || box.x + BLOCK_WIDTH > GRAPH_WIDTH) problems.push(`${box.id} is outside`);
  for (const [id, points] of layout.routes) {
    points.slice(1).forEach((to, index) => {
      const from = points[index]!;
      const hit = all.find((box) => Math.min(from.x, to.x) < box.x + BLOCK_WIDTH - 1 && Math.max(from.x, to.x) > box.x + 1
        && Math.min(from.y, to.y) < box.y + box.height - 1 && Math.max(from.y, to.y) > box.y + 1);
      if (hit) problems.push(`line ${id} runs through ${hit.id}`);
    });
  }
  return problems;
}

/** A strategy of exactly 40 blocks: conditions, averages, a guard, sizing and an order. */
export function fortyBlocks(): EditorDoc {
  let doc = docFromGraph(blankGraph({ exchange: "KRX", ticker: "069500" }, "40", "forty"));
  for (let count = 0; doc.nodes.length < 38; count += 1) {
    const [chain] = readRuleFlow(doc, catalog).chains;
    doc = addCondition(doc, catalog, { ...CONDITION_STARTS[count % 3 === 2 ? 8 : 1]!, period: 20 + count }, chain).doc;
  }
  const [chain] = readRuleFlow(doc, catalog).chains;
  doc = addGuard(doc, catalog, chain!, "stop_loss_pct")!.doc;
  return doc;
}

describe("the picture of a strategy", () => {
  it.each(STRATEGY_PRESETS)("$key: no block overlaps and no line crosses a block", ({ graph }) => {
    expect(pictureProblems(docFromGraph(graph))).toEqual([]);
  });

  it("stays readable at 40 blocks", () => {
    const doc = fortyBlocks();
    expect(doc.nodes.length).toBeGreaterThanOrEqual(38);
    expect(pictureProblems(doc)).toEqual([]);
  });

  it("puts what buys on the left, what sells on the right, and everything after its inputs", () => {
    for (const { graph } of STRATEGY_PRESETS) {
      const doc = docFromGraph(graph);
      const { positions, mirrors } = layoutOf(doc);
      const flow = readRuleFlow(doc, catalog);
      for (const { source, target } of doc.edges) expect(positions.get(target)!.y).toBeGreaterThan(positions.get(source)!.y);
      for (const mirror of mirrors) {
        expect(mirror.x).toBeGreaterThan(positions.get(mirror.nodeId)!.x);
        expect(flow.exitIds.has(mirror.nodeId)).toBe(true);
      }
    }
  });

  it("marks the empty selling side only when nothing sells", () => {
    const never = STRATEGY_PRESETS.find(({ key }) => key === "krx-hynix-dip-buy")!;
    const always = STRATEGY_PRESETS.find(({ key }) => key === "krx-sma-crossover")!;
    expect(layoutOf(docFromGraph(never.graph)).noExit).not.toBeNull();
    expect(layoutOf(docFromGraph(always.graph)).noExit).toBeNull();
  });
});

describe("stored positions", () => {
  const [{ graph }] = STRATEGY_PRESETS as [typeof STRATEGY_PRESETS[number]];

  it("are left alone when a strategy opens, whatever is drawn", () => {
    const doc = openDoc(graph);
    expect(doc.arranged).toBeFalsy();
    expect(flowToWorkflowGraph(doc.meta, doc.nodes, doc.edges)).toEqual(graph);
  });

  it("are used once the user placed the blocks, also after saving", () => {
    const tidied = tidy(docFromGraph(graph), catalog);
    expect(flowsDown(tidied)).toBe(true);
    const saved = flowToWorkflowGraph(tidied.meta, tidied.nodes, tidied.edges);
    expect(openDoc(saved).arranged).toBe(false);
    const moved = { ...saved, nodes: saved.nodes.map((node, index) => index ? node : { ...node, ui_position: { x: node.ui_position.x + 60, y: node.ui_position.y } }) };
    expect(openDoc(moved).arranged).toBe(true);
  });
});
