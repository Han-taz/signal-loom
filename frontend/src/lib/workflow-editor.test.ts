import { readFileSync } from "node:fs";
import path from "node:path";

import { describe, expect, it } from "vitest";

import { blocksAfter, BUILTIN_BLOCKS, buildBlockCatalog, searchBlocks } from "@/lib/workflow-blocks";
import {
  blockedGate,
  canvasEdges,
  connect,
  connectionProblem,
  docFromGraph,
  duplicateNode,
  insertBlock,
  removeCanvasEdges,
  removalProblem,
  removeNodes,
  setSources,
  suggestSource,
  updateConfig,
  type EditorDoc,
} from "@/lib/workflow-editor";
import { flowToWorkflowGraph, STRATEGY_PRESETS } from "@/lib/workflow-graph";
import { NodeTypeDescriptorListSchema, type WorkflowGraph } from "@/lib/workflow-schemas";
import { validateDoc } from "@/lib/workflow-validate";

const catalog = BUILTIN_BLOCKS;

interface GateRemoval {
  name: string;
  set: Record<string, Record<string, unknown>>;
  remove: string[];
  /** What the sizer reads afterwards, or null when the removal must be refused. */
  signal: string | null;
  main?: string;
}

// Read at run time: the frontend image builds and type-checks without the backend folder.
const gateRemovals: { nodes: Record<string, [string, Record<string, unknown>]>; cases: GateRemoval[] } = JSON.parse(
  readFileSync(path.resolve(process.cwd(), "../backend/tests/fixtures/gate_removal_cases.json"), "utf8"),
);

function gateDoc(overrides: GateRemoval["set"]): EditorDoc {
  let doc: EditorDoc = {
    meta: { id: "gates", name: "Gates", description: "", execution_policy: "APPROVAL_REQUIRED" },
    nodes: Object.entries(gateRemovals.nodes).map(([id, [type, base]]) => ({
      id, type: "strategyNode", position: { x: 0, y: 0 },
      data: {
        nodeType: type, label: id, category: catalog.get(type)!.category,
        config: { ...base, ...overrides[id] },
      },
    })),
    edges: [],
  };
  for (const { id, data } of doc.nodes) {
    for (const { port } of catalog.get(data.nodeType)!.inputs) {
      const value = data.config[port];
      const { edges } = setSources(doc, catalog, id, port, [value ?? []].flat().map(String));
      doc = { ...doc, edges };
    }
  }
  return doc;
}

function preset(key: string): EditorDoc {
  return docFromGraph(STRATEGY_PRESETS.find((item) => item.key === key)!.graph);
}

const saved = (doc: EditorDoc): WorkflowGraph => flowToWorkflowGraph(doc.meta, doc.nodes, doc.edges);
const config = (doc: EditorDoc, id: string) => doc.nodes.find((node) => node.id === id)?.data.config;
const lines = (doc: EditorDoc) => doc.edges.map(({ source, target }) => `${source}>${target}`).sort();
const errors = (doc: EditorDoc) => validateDoc(doc, catalog).filter(({ severity }) => severity === "error");

describe("connections", () => {
  it("stores the reference and the line together, and replaces the previous source of a single input", () => {
    const added = insertBlock(preset("krx-sma-crossover"), catalog, { type: "indicator", after: "data" });
    const next = connect(added.doc, catalog, { source: added.id, target: "signal", port: "right_node_id" });
    expect(config(next, "signal")).toMatchObject({ left_node_id: "fast_sma", right_node_id: added.id });
    expect(lines(next)).toContain(`${added.id}>signal`);
    expect(lines(next)).not.toContain("slow_sma>signal");
    expect(errors(next)).toEqual([]);
  });

  it("swaps a condition's threshold for the connected value and picks a field the source has", () => {
    const next = connect(preset("krx-rsi-oversold"), catalog, { source: "data", target: "signal", port: "right_node_id" });
    expect(config(next, "signal")).toMatchObject({ right_node_id: "data", right_field: "latest_close" });
    expect(config(next, "signal")).not.toHaveProperty("threshold");
    expect(errors(next)).toEqual([]);
  });

  it.each([
    ["price data into a sizer", { source: "data", target: "sizer", port: "signal_node_id" }],
    ["a block into itself", { source: "signal", target: "signal", port: "left_node_id" }],
    ["anything into price data", { source: "signal", target: "data", port: "in" }],
    ["an existing connection again", { source: "data", target: "fast_sma", port: "source_node_id" }],
  ])("refuses %s, says why and changes nothing", (_name, link) => {
    const doc = preset("krx-sma-crossover");
    expect(connectionProblem(doc, catalog, link)?.ko).toBeTruthy();
    expect(connectionProblem(doc, catalog, link)?.en).toBeTruthy();
    expect(connect(doc, catalog, link)).toBe(doc);
  });

  it("refuses a loop", () => {
    const ai = insertBlock(preset("krx-sma-crossover"), catalog, { type: "ai_signal", after: "signal" });
    const guard = insertBlock(ai.doc, catalog, { type: "position_guard", after: ai.id });
    expect(connectionProblem(guard.doc, catalog, { source: guard.id, target: ai.id, port: "source_node_id" })?.en).toMatch(/loop/);
    expect(connectionProblem(guard.doc, catalog, { source: ai.id, target: "sizer", port: "signal_node_id" })).toBeNull();
  });

  it("keeps one line when both sides of a condition read the same block, and drops it with the last side", () => {
    let doc = connect(preset("krx-rsi-oversold"), catalog, { source: "data", target: "signal", port: "left_node_id" });
    doc = connect(doc, catalog, { source: "data", target: "signal", port: "right_node_id" });
    expect(lines(doc).filter((line) => line === "data>signal")).toHaveLength(1);
    const drawn = canvasEdges(doc, catalog).filter(({ target }) => target === "signal");
    expect(drawn.map(({ targetHandle }) => targetHandle).sort()).toEqual(["left_node_id", "right_node_id"]);
    expect(new Set(canvasEdges(doc, catalog).map(({ id }) => id)).size).toBe(canvasEdges(doc, catalog).length);

    const oneLeft = removeCanvasEdges(doc, catalog, drawn.filter(({ targetHandle }) => targetHandle === "right_node_id"));
    expect(config(oneLeft, "signal")).toMatchObject({ left_node_id: "data" });
    expect(config(oneLeft, "signal")).not.toHaveProperty("right_node_id");
    expect(lines(oneLeft)).toContain("data>signal");
    const none = removeCanvasEdges(oneLeft, catalog, canvasEdges(oneLeft, catalog).filter(({ target }) => target === "signal"));
    expect(config(none, "signal")).not.toHaveProperty("left_node_id");
    expect(lines(none)).not.toContain("data>signal");
  });

  it("treats a lone line without a reference as the connection it is, and replaces it cleanly", () => {
    const base = preset("krx-samsung-ai-hybrid");
    const implied = updateConfig(base, "sizer", { signal_node_id: undefined });
    expect(errors(implied)).toEqual([]);
    const next = connect(implied, catalog, { source: "signal", target: "sizer", port: "signal_node_id" });
    expect(config(next, "sizer")).toMatchObject({ signal_node_id: "signal" });
    expect(lines(next)).not.toContain("ai_gate>sizer");
  });
});

describe("lossless round trip", () => {
  it("draws lines on named inputs without changing what is saved", () => {
    for (const { graph } of STRATEGY_PRESETS) {
      const doc = docFromGraph(graph);
      expect(canvasEdges(doc, catalog).every(({ data }) => data.port !== null)).toBe(true);
      expect(saved(doc)).toEqual(graph);
    }
  });

  it("restores an edited graph, unknown settings and custom handles included", () => {
    const { graph } = STRATEGY_PRESETS[0]!;
    const custom: WorkflowGraph = {
      ...graph,
      nodes: graph.nodes.map((node) => node.id === "signal" ? { ...node, config: { ...node.config, future_setting: { a: [1] } } } : node),
      edges: graph.edges.map((edge) => ({ ...edge, source_handle: "value", target_handle: "custom" })),
    };
    expect(saved(docFromGraph(custom))).toEqual(custom);
    const edited = saved(insertBlock(docFromGraph(custom), catalog, { type: "ai_signal", after: "signal" }).doc);
    expect(saved(docFromGraph(edited))).toEqual(edited);
    expect(edited.edges.find(({ id }) => id === "e-data-fast")).toEqual(custom.edges[0]);
  });
});

describe("deleting blocks", () => {
  it("bridges a signal block's readers to the signal it passed on", () => {
    const next = removeNodes(preset("krx-samsung-ai-hybrid"), catalog, ["ai_gate"]);
    expect(config(next, "sizer")).toMatchObject({ signal_node_id: "signal" });
    expect(lines(next)).toContain("signal>sizer");
    expect(errors(next)).toEqual([]);
  });

  it("clears references it cannot bridge instead of guessing, and flags the reader", () => {
    const next = removeNodes(preset("krx-sma-crossover"), catalog, ["slow_sma"]);
    expect(config(next, "signal")).not.toHaveProperty("right_node_id");
    expect(JSON.stringify(saved(next))).not.toContain("slow_sma\"");
    expect(errors(next).map(({ nodeId }) => nodeId)).toEqual(["signal"]);
  });

  it("removes a gate that has one signal left, even when another gate reads both", () => {
    const first = insertBlock(preset("krx-sma-crossover"), catalog, { type: "logic_gate", after: "signal" });
    const copy = first.doc.nodes.find(({ id, data }) => data.nodeType === "condition_filter" && id !== "signal")!.id;
    const outer = insertBlock(first.doc, catalog, { type: "logic_gate", after: first.id });
    const wired = setSources(outer.doc, catalog, outer.id, "source_node_ids", [first.id, copy]);
    const next = removeNodes(wired, catalog, [copy]);
    expect(next.nodes.some(({ data }) => data.nodeType === "logic_gate" && data.config.source_node_ids?.toString().includes(copy))).toBe(false);
    expect(errors(next)).toEqual([]);
  });

  // The backend runs the same file in test_workflow_ports_and_patches.py.
  it.each(gateRemovals.cases)("keeps what is traded: $name", ({ set, remove, signal, main }) => {
    const doc = gateDoc(set);
    expect(errors(doc)).toEqual([]);
    const next = removeNodes(doc, catalog, remove);
    const problem = removalProblem(doc, catalog, remove);
    if (signal === null) {
      expect(problem?.ko).toBeTruthy();
      expect(problem?.en).toBeTruthy();
      expect(next).toBe(doc);
      return;
    }
    expect(problem).toBeNull();
    expect(config(next, "sizer")).toMatchObject({ signal_node_id: signal });
    if (main) expect(config(next, "gate")).toMatchObject({ primary_node_id: main });
    expect(errors(next)).toEqual([]);
  });

  it("does not promote a market filter when the entry's line is cut, and keeps a new entry in charge", () => {
    const doc = gateDoc({ gate: { source_node_ids: ["rsi_ok", "market_ok"], bearish_policy: "primary_only" } });
    const line = canvasEdges(doc, catalog).filter(({ source, target }) => source === "rsi_ok" && target === "gate");
    const cut = removeCanvasEdges(doc, catalog, line);
    expect(config(cut, "gate")?.primary_node_id).not.toBe("market_ok");
    expect(errors(cut).map(({ nodeId }) => nodeId)).toContain("gate");
    expect(removeNodes(cut, catalog, ["gate"])).toBe(cut);
    const rewired = connect(cut, catalog, { source: "macd_ok", target: "gate", port: "source_node_ids" });
    expect(config(rewired, "gate")).toMatchObject({ source_node_ids: ["market_ok", "macd_ok"], primary_node_id: "macd_ok" });
    expect(errors(rewired)).toEqual([]);
  });

  it("refuses a selling condition where it would replace the buying one", () => {
    const doc = gateDoc({ macd_ok: { emit_direction: "bearish", else_direction: "neutral" }, sizer: { signal_node_id: "rsi_ok" } });
    const link = { source: "macd_ok", target: "sizer", port: "signal_node_id" };
    expect(connectionProblem(doc, catalog, link)?.ko).toContain("지금의 사는 조건이 빠져요");
    expect(connect(doc, catalog, link)).toBe(doc);
    const buys = updateConfig(doc, "macd_ok", { emit_direction: "bullish" });
    expect(config(connect(buys, catalog, link), "sizer")).toMatchObject({ signal_node_id: "macd_ok" });
  });

  it("finds the gate that waits for a buy and a sell on the same day", () => {
    const found = (operator: string, emit_direction: string) => {
      const { nodes, ...doc } = gateDoc({ macd_ok: { emit_direction, else_direction: "neutral" }, gate: { source_node_ids: ["rsi_ok", "macd_ok"], operator } });
      return blockedGate({ ...doc, nodes: nodes.filter(({ id }) => id !== "inner") }, catalog);
    };
    expect(found("and", "bearish")).toBe("gate");
    expect(found("or", "bearish")).toBeNull();
    expect(found("and", "bullish")).toBeNull();
  });

  it("clears a gate and its reader when every signal goes", () => {
    const next = removeNodes(gateDoc({}), catalog, ["rsi_ok", "macd_ok"]);
    expect(next.nodes.some(({ id }) => id === "gate")).toBe(false);
    expect(config(next, "sizer")).not.toHaveProperty("signal_node_id");
  });

  it("removes several blocks at once without leaving references behind", () => {
    const next = removeNodes(preset("krx-samsung-ai-hybrid"), catalog, ["signal", "ai_gate", "fast_sma"]);
    expect(config(next, "sizer")).not.toHaveProperty("signal_node_id");
    expect(lines(next)).toEqual(["data>slow_sma", "sizer>intent"]);
  });
});

describe("adding blocks", () => {
  it("offers only followers that work, and each one is valid as inserted", () => {
    for (const [key, after] of [
      ["krx-sma-crossover", "data"], ["krx-sma-crossover", "fast_sma"], ["krx-sma-crossover", "signal"],
      ["krx-rsi-oversold", "rsi14"], ["krx-samsung-ai-hybrid", "ai_gate"], ["krx-sma-crossover", "sizer"],
    ] as const) {
      const doc = preset(key);
      const { nodeType } = doc.nodes.find(({ id }) => id === after)!.data;
      const followers = blocksAfter([...catalog.values()], nodeType);
      expect(followers.length).toBeGreaterThan(0);
      for (const { type } of followers) {
        const next = insertBlock(doc, catalog, { type, after });
        expect(errors(next.doc), `${type} after ${after}`).toEqual([]);
        expect(lines(next.doc)).toContain(`${after}>${next.id}`);
      }
    }
    expect(blocksAfter([...catalog.values()], "order_intent")).toEqual([]);
  });

  it("puts a signal check between a signal and its reader", () => {
    const { doc, id } = insertBlock(preset("krx-sma-crossover"), catalog, { type: "position_guard", after: "signal" });
    expect(config(doc, "sizer")).toMatchObject({ signal_node_id: id });
    expect(lines(doc)).not.toContain("signal>sizer");
    const xs = Object.fromEntries(doc.nodes.map((node) => [node.id, node.position.x]));
    expect(xs[id]!).toBeLessThan(xs.sizer!);
  });

  it("builds a complete strategy from an empty canvas using only + steps", () => {
    let doc: EditorDoc = { ...preset("krx-sma-crossover"), nodes: [], edges: [] };
    let after: string | undefined;
    for (const type of ["ohlcv_data", "indicator", "condition_filter", "position_sizer", "order_intent"]) {
      const step = insertBlock(doc, catalog, { type, after });
      doc = step.doc;
      after = step.id;
    }
    expect(validateDoc(doc, catalog)).toEqual([]);
  });

  it("fills at once for US stocks too", () => {
    const { doc, id } = insertBlock(preset("us-aapl-momentum"), catalog, { type: "order_intent", after: "sizer" });
    expect(config(doc, id)).toMatchObject({ order_kind: "market" });
  });

  it("never rewires existing blocks when the palette pick was not tied to a selected block", () => {
    const doc = preset("krx-sma-crossover");
    const next = insertBlock(doc, catalog, { type: "ai_signal", ...suggestSource(doc, catalog, "ai_signal", "intent") });
    expect(config(next.doc, "sizer")).toEqual(config(doc, "sizer"));
  });

  it("copies a block with its inputs and leaves readers on the original", () => {
    const doc = preset("krx-sma-crossover");
    const copy = duplicateNode(doc, catalog, "signal")!;
    expect(config(copy.doc, copy.id)).toEqual(config(doc, "signal"));
    expect(lines(copy.doc)).toEqual(expect.arrayContaining([`fast_sma>${copy.id}`, `slow_sma>${copy.id}`]));
    expect(config(copy.doc, "sizer")).toEqual(config(doc, "sizer"));
  });
});

describe("block catalog", () => {
  const base = { title: "T", category: "signal", description: "d", config_schema: {} };

  it("uses built-in labels and inputs when the server sends none", () => {
    const [item] = NodeTypeDescriptorListSchema.parse([{ ...base, type: "position_guard" }]);
    expect(buildBlockCatalog([item!]).get("position_guard")).toMatchObject({
      label: BUILTIN_BLOCKS.get("position_guard")!.label, inputs: BUILTIN_BLOCKS.get("position_guard")!.inputs,
    });
  });

  it("wires a node type it has never heard of from server metadata", () => {
    const merged = buildBlockCatalog(NodeTypeDescriptorListSchema.parse([{
      ...base, type: "news_signal", label_ko: "뉴스", label_en: "News",
      inputs: [{ port: "source_node_id", accepts: ["ohlcv_data"], required: true, many: false }],
    }]));
    const { doc, id } = insertBlock(preset("krx-sma-crossover"), merged, { type: "news_signal", after: "data" });
    expect(config(doc, id)).toEqual({ source_node_id: "data" });
    expect(merged.get("news_signal")?.label.ko).toBe("뉴스");
  });

  it("finds blocks by everyday words in either language", () => {
    const find = (query: string) => searchBlocks([...catalog.values()], query).map(({ type }) => type);
    expect(find("손절")).toEqual(["position_guard"]);
    expect(find("이동평균")).toEqual(["indicator"]);
    expect(find("RSI")).toEqual(["indicator"]);
    expect(find("stop loss")).toEqual(["position_guard"]);
    expect(find("zzz")).toEqual([]);
  });
});
