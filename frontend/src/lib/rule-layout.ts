/**
 * Places blocks top to bottom: price data first, buying on the left, selling on the right, then
 * sizing and the order. Heights are fixed per block type, so the same strategy always gets the
 * same picture and lines can be routed around blocks before anything is drawn.
 */
import { BUILTIN_BLOCKS, type BlockCatalog } from "@/lib/workflow-blocks";
import { canvasEdges, docFromGraph, sourcesOf, type CanvasEdge, type EditorDoc } from "@/lib/workflow-editor";
import { isCondition, leavesOf, readRuleFlow, type RuleFlow } from "@/lib/rule-flow";
import type { StrategyFlowNode } from "@/lib/workflow-graph";
import type { WorkflowGraph } from "@/lib/workflow-schemas";

export const BLOCK_WIDTH = 250;
const GUTTER = 28;
const MIDDLE = 40;
const GAP = 34;
/** Two lines of problem text under a block. */
export const ISSUE_HEIGHT = 36;
const LEFT = GUTTER;
const RIGHT = GUTTER + BLOCK_WIDTH + MIDDLE;
export const GRAPH_WIDTH = RIGHT + BLOCK_WIDTH + GUTTER;
const CENTER = (GRAPH_WIDTH - BLOCK_WIDTH) / 2;
const TOP = 30;

const HEIGHTS: Readonly<Record<string, number>> = {
  ohlcv_data: 58, indicator: 74, condition_filter: 96, formula_condition: 96, logic_gate: 78, position_guard: 78, ai_signal: 78,
  position_sizer: 96, order_intent: 58, rebalance_allocator: 96, universe_rank: 114, disclosure_replay: 96,
};
export const NOTE_HEIGHT = 58;
/** A note with buttons under its text. */
export const PROMPT_HEIGHT = NOTE_HEIGHT + 30;
/** Sizing in steps or by volatility takes three lines, the others one. */
export function blockHeight(type: string, config: Record<string, unknown>): number {
  if (type === "position_sizer" && config.sizing_mode !== "tranche_of_equity" && config.sizing_mode !== "volatility_target") return 58;
  return HEIGHTS[type] ?? 78;
}

interface Point { readonly x: number; readonly y: number }
interface Box extends Point { readonly height: number }

/** The selling side of a condition that also buys. Drawn beside it, stored nowhere. */
export interface ExitMirror extends Point { readonly id: string; readonly nodeId: string }

export interface RuleLayout {
  readonly positions: ReadonlyMap<string, Point>;
  readonly mirrors: readonly ExitMirror[];
  /** Where the first condition goes while nothing buys. */
  readonly noEntry: Point | null;
  /** Where "팔지 않습니다" goes when nothing sells. */
  readonly noExit: Point | null;
  /** Corner points per drawn line. */
  readonly routes: ReadonlyMap<string, readonly Point[]>;
  readonly height: number;
}

export const mirrorId = (nodeId: string): string => `${nodeId}::exit`;

/** Where a line enters a block, as a share of its width. */
export function portShare(catalog: BlockCatalog, type: string, port: string): number {
  const inputs = catalog.get(type)?.inputs ?? [];
  const index = inputs.findIndex((input) => input.port === port);
  return inputs.length > 1 && index >= 0 ? (index + 1) / (inputs.length + 1) : 0.5;
}

type Lane = "entry" | "exit" | "center";

export function layoutRule(doc: EditorDoc, catalog: BlockCatalog, flow: RuleFlow, withIssue: ReadonlySet<string> = new Set()): RuleLayout {
  const nodes = new Map(doc.nodes.map((node) => [node.id, node]));
  const readers = new Map<string, string[]>();
  for (const { source, target } of doc.edges) readers.set(source, [...(readers.get(source) ?? []), target]);
  const sourcesFor = (node: StrategyFlowNode) => {
    const block = catalog.get(node.data.nodeType);
    const listed = (block?.inputs ?? []).flatMap(({ port }) => sourcesOf(doc, node, block, port));
    return [...new Set(listed)].filter((id) => nodes.has(id));
  };

  /** What stands above a block: what it reads or, where a line is missing, what could go there. Cutting a line then moves nothing. */
  const loose = doc.nodes.filter(({ id }) => !readers.has(id));
  const above = (node: StrategyFlowNode) => {
    const sources = sourcesFor(node);
    const inputs = catalog.get(node.data.nodeType)?.inputs ?? [];
    if (sources.length || !inputs.length) return sources;
    return loose.filter(({ id, data }) => id !== node.id && inputs.some(({ accepts }) => accepts.includes(data.nodeType))).map(({ id }) => id);
  };

  const lanes = new Map<string, Lane>();
  function laneOf(node: StrategyFlowNode, seen: readonly string[] = []): Lane {
    const known = lanes.get(node.id);
    if (known) return known;
    const { nodeType } = node.data;
    let lane: Lane = "center";
    if (isCondition(nodeType) || nodeType === "ai_signal") {
      const sells = flow.used.has(node.id) ? flow.exitIds.has(node.id) : node.data.config.emit_direction === "bearish";
      lane = sells && !entersByPass(node.id) ? "exit" : "entry";
    } else if (nodeType === "position_guard") lane = "exit";
    else if (nodeType === "logic_gate") {
      lane = sourcesFor(node).every((id) => {
        const source = nodes.get(id);
        return source && !seen.includes(id) && laneOf(source, [...seen, node.id]) === "entry";
      }) ? "entry" : "center";
    } else if (nodeType === "indicator") {
      const used = (readers.get(node.id) ?? []).flatMap((id) => nodes.get(id) ?? []).filter(({ id }) => !seen.includes(id));
      lane = used.length && used.every((reader) => laneOf(reader, [...seen, node.id]) === "exit") ? "exit" : "entry";
    }
    lanes.set(node.id, lane);
    return lane;
  }
  const buying = new Set(flow.chains.flatMap(({ entry }) => leavesOf(entry).flatMap((leaf) => leaf.kind === "signal" && leaf.when === "pass" ? [leaf.nodeId] : [])));
  const entersByPass = (id: string) => buying.has(id);
  const mirrored = new Set(flow.chains.flatMap(({ exits }) => exits.flatMap(leavesOf)
    .flatMap((leaf) => leaf.kind === "signal" && leaf.when === "fail" && buying.has(leaf.nodeId) ? [leaf.nodeId] : [])));

  const boxes = new Map<string, Box>();
  const positions = new Map<string, Point>();
  const mirrors: ExitMirror[] = [];
  const next = { entry: TOP, exit: TOP };
  const heightOf = (node: StrategyFlowNode) => blockHeight(node.data.nodeType, node.data.config) + (withIssue.has(node.id) ? ISSUE_HEIGHT : 0);

  function put(node: StrategyFlowNode, lane: Lane) {
    const height = heightOf(node);
    const below = Math.max(0, ...above(node).map((id) => { const box = boxes.get(id); return box ? box.y + box.height + GAP : 0; }));
    const y = Math.max(below, lane === "center" ? Math.max(next.entry, next.exit) : next[lane]);
    const x = lane === "entry" ? LEFT : lane === "exit" ? RIGHT : CENTER;
    positions.set(node.id, { x, y });
    boxes.set(node.id, { x, y, height });
    if (lane !== "exit") next.entry = y + height + GAP;
    if (lane !== "entry") next.exit = y + height + GAP;
    if (!mirrored.has(node.id)) return;
    const beside = Math.max(y, next.exit);
    mirrors.push({ id: mirrorId(node.id), nodeId: node.id, x: RIGHT, y: beside });
    boxes.set(mirrorId(node.id), { x: RIGHT, y: beside, height: NOTE_HEIGHT });
    next.exit = beside + NOTE_HEIGHT + GAP;
  }

  // Price data heads the picture. A second one sits beside the first.
  const prices = doc.nodes.filter(({ data }) => data.nodeType === "ohlcv_data");
  prices.forEach((node, index) => {
    const lane: Lane = prices.length === 1 ? "center" : index % 2 ? "exit" : "entry";
    put(node, lane);
    if (index % 2 || index === prices.length - 1) next.entry = next.exit = Math.max(next.entry, next.exit);
  });

  let noEntry: Point | null = null;
  if (!flow.standalone.length && doc.nodes.length === prices.length) {
    noEntry = { x: LEFT, y: next.entry };
    boxes.set("::no-entry", { ...noEntry, height: PROMPT_HEIGHT });
    next.entry += PROMPT_HEIGHT + GAP;
  }
  let noExit: Point | null = null;
  const needsNote = flow.chains.some(({ entry }) => entry) && flow.chains.every(({ exits }) => !exits.length);
  function visit(node: StrategyFlowNode, path: readonly string[]) {
    if (positions.has(node.id) || path.includes(node.id)) return;
    for (const id of above(node)) {
      const source = nodes.get(id);
      if (source) visit(source, [...path, node.id]);
    }
    if (positions.has(node.id)) return;
    if (node.data.nodeType === "position_sizer" && needsNote && !noExit) {
      noExit = { x: RIGHT, y: next.exit };
      boxes.set("::no-exit", { ...noExit, height: PROMPT_HEIGHT });
      next.exit += PROMPT_HEIGHT + GAP;
    }
    put(node, laneOf(node));
  }
  // Follow each order back to its start, then place what leads nowhere at the bottom.
  for (const node of doc.nodes) if (flow.orders.includes(node.id) || flow.standalone.includes(node.id)) visit(node, []);
  for (const node of doc.nodes) if (node.data.nodeType === "position_sizer") visit(node, []);
  for (const node of doc.nodes) if (!readers.has(node.id)) visit(node, []);
  for (const node of doc.nodes) visit(node, []);

  const routes = routeLines(canvasEdges(doc, catalog), nodes, catalog, boxes, mirrored);
  return { positions, mirrors, noEntry, noExit, routes, height: Math.max(next.entry, next.exit) };
}

function routeLines(
  edges: readonly CanvasEdge[], nodes: ReadonlyMap<string, StrategyFlowNode>, catalog: BlockCatalog,
  boxes: ReadonlyMap<string, Box>, mirrored: ReadonlySet<string>,
): Map<string, readonly Point[]> {
  const all = [...boxes.values()];
  const freeDown = (x: number, from: number, to: number) =>
    !all.some((box) => x > box.x - 4 && x < box.x + BLOCK_WIDTH + 4 && box.y < to && box.y + box.height > from);
  const freeAcross = (y: number, from: number, to: number) =>
    !all.some((box) => y > box.y - 2 && y < box.y + box.height + 2 && box.x < Math.max(from, to) && box.x + BLOCK_WIDTH > Math.min(from, to));

  /** Vertical stretches already drawn in a gutter, so two lines never share one. */
  const taken: { x: number; from: number; to: number; bus: string }[] = [];
  const gutters = [
    { near: "entry", slots: [18, 11, 4] },
    { near: "middle", slots: [LEFT + BLOCK_WIDTH + 20, LEFT + BLOCK_WIDTH + 11, LEFT + BLOCK_WIDTH + 29] },
    { near: "exit", slots: [GRAPH_WIDTH - 18, GRAPH_WIDTH - 11, GRAPH_WIDTH - 4] },
  ];

  function route(from: Point, to: Point, bus: string): Point[] {
    const high = from.y + 13;
    const low = to.y - 15;
    if (Math.abs(from.x - to.x) < 1 && freeDown(from.x, from.y + 1, to.y - 1)) return [from, to];
    if (low >= from.y && freeDown(from.x, from.y + 1, low) && freeAcross(low, from.x, to.x)) {
      return [from, { x: from.x, y: low }, { x: to.x, y: low }, to];
    }
    if (high <= to.y && freeDown(to.x, high, to.y - 1) && freeAcross(high, from.x, to.x)) {
      return [from, { x: from.x, y: high }, { x: to.x, y: high }, to];
    }
    const options = gutters.map(({ slots }) => {
      const free = slots.find((x) => !taken.some((line) => line.x === x && line.bus !== bus && line.from < low && line.to > high));
      return { x: free ?? slots[0]!, spare: free !== undefined };
    }).map((option) => ({
      ...option,
      open: option.spare && freeDown(option.x, high, low) && freeAcross(high, from.x, option.x) && freeAcross(low, option.x, to.x),
      length: Math.abs(option.x - from.x) + Math.abs(option.x - to.x),
    })).sort((a, b) => Number(b.open) - Number(a.open) || a.length - b.length);
    const { x } = options[0]!;
    taken.push({ x, from: high, to: low, bus });
    return [from, { x: from.x, y: high }, { x, y: high }, { x, y: low }, { x: to.x, y: low }, to];
  }

  const routes = new Map<string, readonly Point[]>();
  for (const edge of edges) {
    const source = boxes.get(edge.source);
    const target = boxes.get(edge.target);
    const reader = nodes.get(edge.target);
    if (!source || !target || !reader) continue;
    const to = { x: target.x + BLOCK_WIDTH * portShare(catalog, reader.data.nodeType, edge.targetHandle ?? ""), y: target.y };
    const from = { x: source.x + BLOCK_WIDTH / 2, y: source.y + source.height };
    const signal = catalog.get(nodes.get(edge.source)?.data.nodeType ?? "")?.category === "signal";
    routes.set(edge.id, route(from, to, signal ? edge.target : edge.source));
    const mirror = mirrored.has(edge.source) ? boxes.get(mirrorId(edge.source)) : undefined;
    if (mirror) {
      routes.set(mirrorId(edge.id), route({ x: mirror.x + BLOCK_WIDTH / 2, y: mirror.y + mirror.height }, { x: to.x + 14, y: to.y }, `${edge.target}::exit`));
    }
  }
  return routes;
}

/** Whether stored positions already run downwards, as this editor saves them. Older ones run left to right. */
export function flowsDown(doc: EditorDoc): boolean {
  const at = new Map(doc.nodes.map(({ id, position }) => [id, position]));
  const steps = doc.edges.flatMap(({ source, target }) => {
    const from = at.get(source);
    const to = at.get(target);
    return from && to ? [{ x: Math.abs(to.x - from.x), y: to.y - from.y }] : [];
  });
  return steps.length > 0 && steps.filter(({ x, y }) => y > 0 && y >= x / 3 && y >= 60).length >= steps.length * 0.7;
}

/** The same strategy with the editor's own placement, and stored positions that match it. */
export function tidy(doc: EditorDoc, catalog: BlockCatalog): EditorDoc {
  const { positions } = layoutRule(doc, catalog, readRuleFlow(doc, catalog));
  return {
    ...doc, arranged: false,
    nodes: doc.nodes.map((node) => ({ ...node, position: { ...(positions.get(node.id) ?? node.position) } })),
  };
}

/** A stored strategy, ready to edit. Keeps a placement the user made and replaces any other on screen. */
export function openDoc(graph: WorkflowGraph): EditorDoc {
  const doc = docFromGraph(graph);
  if (!flowsDown(doc)) return doc;
  const { positions } = layoutRule(doc, BUILTIN_BLOCKS, readRuleFlow(doc, BUILTIN_BLOCKS));
  const own = doc.nodes.every(({ id, position }) => Math.abs((positions.get(id)?.x ?? 0) - position.x) <= 1 && Math.abs((positions.get(id)?.y ?? 0) - position.y) <= 1);
  return { ...doc, arranged: !own };
}
