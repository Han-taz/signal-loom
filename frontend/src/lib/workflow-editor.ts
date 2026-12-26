/**
 * Pure edits on a strategy document. A node's config holds the authoritative
 * connection ("which node feeds this input"); edges mirror it. Every function here
 * changes both together, so an edit can never leave one without the other.
 */
import {
  COMPARABLE_FIELDS,
  defaultConfig,
  type Block,
  type BlockCatalog,
  type LocalizedText,
} from "@/lib/workflow-blocks";
import { SymbolSchema } from "@/lib/schemas";
import {
  workflowGraphToFlow,
  type StrategyFlowEdge,
  type StrategyFlowNode,
  type WorkflowMeta,
} from "@/lib/workflow-graph";
import type { NodeInput, WorkflowGraph } from "@/lib/workflow-schemas";

/** The stored version a document came from. Revision 0 means it was never stored. */
export interface StoredVersion {
  readonly id: string;
  readonly revision: number;
}

export interface EditorDoc {
  readonly meta: WorkflowMeta;
  readonly nodes: readonly StrategyFlowNode[];
  readonly edges: readonly StrategyFlowEdge[];
  /** Travels with every edit and undo step, so a save is checked against the version it edits. */
  readonly stored?: StoredVersion;
  /** The user placed the blocks. Otherwise the editor lays them out and leaves stored positions alone. */
  readonly arranged?: boolean;
}

export interface Link {
  readonly source: string;
  readonly target: string;
  readonly port: string;
}

export const MAX_NODES = 64;
const MAX_GATE_SOURCES = 8;
const COLUMN = 280;
const ROW = 150;

export function docFromGraph(graph: WorkflowGraph): EditorDoc {
  const { id, name, description, execution_policy } = graph;
  return { meta: { id, name, description, execution_policy }, ...workflowGraphToFlow(graph) };
}

/** The stored revision this document edits, or 0 when nothing was stored under its current ID. */
export function revisionOf({ meta, stored }: EditorDoc): number {
  return stored?.id === meta.id.trim() ? stored.revision : 0;
}

/** Identifies everything that would be saved, and nothing the canvas adds on top. */
export function contentKey({ meta, nodes, edges }: EditorDoc): string {
  return JSON.stringify([
    [meta.id, meta.name, meta.description, meta.execution_policy],
    nodes.map(({ id, data, position }) => [
      id, data.nodeType, data.config, Math.round(position.x), Math.round(position.y),
    ]),
    edges.map(({ id, source, sourceHandle, target, targetHandle }) =>
      [id, source, sourceHandle, target, targetHandle]),
  ]);
}

const nodeOf = (doc: EditorDoc, id: string) => doc.nodes.find((node) => node.id === id);
const incoming = (doc: EditorDoc, id: string) =>
  [...new Set(doc.edges.filter(({ target }) => target === id).map(({ source }) => source))];

function explicitSources(node: StrategyFlowNode, port: string): string[] {
  const value = node.data.config[port];
  const list: unknown[] = Array.isArray(value) ? value : [value];
  return list.filter((id): id is string => typeof id === "string" && id.trim() !== "");
}

/**
 * The nodes an input reads. A block with a single plain input and no explicit
 * reference reads its only incoming edge, as the backend validator does.
 */
export function sourcesOf(doc: EditorDoc, node: StrategyFlowNode, block: Block | undefined, port: string): string[] {
  const explicit = explicitSources(node, port);
  if (explicit.length || block?.inputs.length !== 1 || block.inputs[0]?.many) return explicit;
  const implied = incoming(doc, node.id);
  return implied.length === 1 ? implied : [];
}

export function linksInto(doc: EditorDoc, node: StrategyFlowNode, catalog: BlockCatalog): Link[] {
  const block = catalog.get(node.data.nodeType);
  return (block?.inputs ?? []).flatMap(({ port }) =>
    sourcesOf(doc, node, block, port).map((source) => ({ source, target: node.id, port })));
}

function newId(prefix: string, taken: Iterable<string>): string {
  const used = new Set(taken);
  let count = used.size + 1;
  while (used.has(`${prefix}_${count}`)) count += 1;
  return `${prefix}_${count}`;
}

function patchConfig(doc: EditorDoc, nodeId: string, config: Record<string, unknown>): EditorDoc {
  return {
    ...doc,
    nodes: doc.nodes.map((node) => node.id === nodeId ? { ...node, data: { ...node.data, config } } : node),
  };
}

export function updateConfig(doc: EditorDoc, nodeId: string, changes: Record<string, unknown>): EditorDoc {
  const node = nodeOf(doc, nodeId);
  if (!node) return doc;
  const merged = { ...node.data.config, ...changes };
  const kept = Object.entries(merged).filter(([, value]) => value !== undefined);
  return patchConfig(doc, nodeId, Object.fromEntries(kept));
}

/** The price data block whose stock this block's signal is about. */
function priceNodeOf(doc: EditorDoc, catalog: BlockCatalog, start: string): StrategyFlowNode | null {
  const seen = new Set<string>();
  for (let id: unknown = start; typeof id === "string" && !seen.has(id);) {
    seen.add(id);
    const node = nodeOf(doc, id);
    if (!node || node.data.nodeType === "ohlcv_data") return node ?? null;
    const block = catalog.get(node.data.nodeType);
    const input = block?.inputs[0];
    if (!input) return null;
    id = input.many ? node.data.config.primary_node_id : sourcesOf(doc, node, block, input.port)[0];
  }
  return null;
}

const ALL_DIRECTIONS: ReadonlySet<string> = new Set(["bullish", "bearish", "neutral"]);

/** Every direction a signal block can emit; all of them when that is unknown. */
function directionsOf(doc: EditorDoc, catalog: BlockCatalog, id: string, seen: readonly string[] = []): ReadonlySet<string> {
  const node = nodeOf(doc, id);
  if (!node || seen.includes(id)) return ALL_DIRECTIONS;
  const { nodeType, config } = node.data;
  if (nodeType === "condition_filter") {
    return new Set([String(config.emit_direction ?? "bullish"), String(config.else_direction ?? "neutral")]);
  }
  const sources = linksInto(doc, node, catalog).map(({ source }) => source);
  const upstream = sources.map((source) => directionsOf(doc, catalog, source, [...seen, id]));
  const [first] = upstream;
  if (!first) return ALL_DIRECTIONS;
  if (nodeType === "position_guard") return new Set([...first, "bearish"]);
  if (nodeType === "ai_signal" && config.require_upstream_bullish === true && (config.non_inverting ?? true) === true) {
    return new Set([...first, "neutral"]);
  }
  if (nodeType !== "logic_gate") return ALL_DIRECTIONS;
  const buys = upstream.map((directions) => directions.has("bullish"));
  const sells = upstream.map((directions) => directions.has("bearish"));
  const canSell = {
    none: false,
    all: sells.every(Boolean),
    primary_only: sells[sources.indexOf(String(config.primary_node_id))] ?? true,
  }[String(config.bearish_policy)] ?? sells.some(Boolean);
  return new Set([
    "neutral",
    ...((config.operator === "or" ? buys.some(Boolean) : buys.every(Boolean)) ? ["bullish"] : []),
    ...(canSell ? ["bearish"] : []),
  ]);
}

/**
 * Whether `source` may become the gate's main signal without changing what is traded.
 * A signal the gate already combined qualifies when it reads the same price data and the
 * gate did not treat it as a mere filter. A newly connected one needs the same stock.
 */
function canLead(doc: EditorDoc, catalog: BlockCatalog, gateId: string, source: string): boolean {
  const gate = nodeOf(doc, gateId);
  const was = gate && priceNodeOf(doc, catalog, gateId);
  const now = priceNodeOf(doc, catalog, source);
  if (!was || !now || !directionsOf(doc, catalog, source).has("bullish")) return false;
  if (sourcesOf(doc, gate, catalog.get(gate.data.nodeType), "source_node_ids").includes(source)) {
    return now.id === was.id && gate.data.config.bearish_policy !== "primary_only";
  }
  const [old, next] = [was, now].map(({ data }) => SymbolSchema.safeParse(data.config.symbol).data);
  return now.id === was.id || (!!old && old.exchange === next?.exchange && old.ticker === next.ticker);
}

/** Settings that must move with a connection so the node stays meaningful. */
function followUpChanges(
  doc: EditorDoc,
  catalog: BlockCatalog,
  node: StrategyFlowNode,
  port: string,
  before: readonly string[],
  sources: readonly string[],
): Record<string, unknown> {
  if (node.data.nodeType === "logic_gate" && port === "source_node_ids") {
    const primary = node.data.config.primary_node_id;
    if (!sources.length) return { primary_node_id: undefined };
    if (typeof primary !== "string") return { primary_node_id: before.length ? undefined : sources[0] };
    if (sources.includes(primary)) return {};
    // With no equivalent signal the old choice stays, so the block asks the user to pick one.
    return { primary_node_id: sources.find((source) => canLead(doc, catalog, node.id, source)) ?? primary };
  }
  if (node.data.nodeType !== "condition_filter") return {};
  const [source] = sources;
  const changes: Record<string, unknown> = {};
  const fieldKey = port === "right_node_id" ? "right_field" : "left_field";
  const nextType = source && nodeOf(doc, source)?.data.nodeType;
  if (!source) {
    changes[fieldKey] = undefined;
  } else if (nextType !== (before[0] && nodeOf(doc, before[0])?.data.nodeType)) {
    changes[fieldKey] = COMPARABLE_FIELDS[nextType ?? ""]?.[0];
  }
  if (port === "right_node_id" && source) changes.threshold = undefined;
  return changes;
}

/** Points one input at exactly `sources`, updating the config reference and the edges together. */
export function setSources(
  doc: EditorDoc,
  catalog: BlockCatalog,
  target: string,
  port: string,
  sources: readonly string[],
): EditorDoc {
  const node = nodeOf(doc, target);
  const input = node && catalog.get(node.data.nodeType)?.inputs.find((item) => item.port === port);
  if (!node || !input) return doc;
  const linkedBefore = linksInto(doc, node, catalog);
  const next = updateConfig(doc, target, {
    [port]: input.many ? [...sources] : sources[0],
    ...followUpChanges(doc, catalog, node, port, linkedBefore.filter((link) => link.port === port).map(({ source }) => source), sources),
  });
  const wanted = new Set([
    ...sources,
    ...linkedBefore.filter((link) => link.port !== port).map(({ source }) => source),
  ]);
  const dropped = new Set(linkedBefore.map(({ source }) => source).filter((id) => !wanted.has(id)));
  const edges = doc.edges.filter((edge) => edge.target !== target || !dropped.has(edge.source));
  const present = new Set(edges.filter((edge) => edge.target === target).map(({ source }) => source));
  for (const source of wanted) {
    if (present.has(source) || !nodeOf(doc, source)) continue;
    edges.push({
      id: newId("edge", edges.map(({ id }) => id)),
      source, sourceHandle: "out", target, targetHandle: "in", animated: true,
    });
  }
  return { ...next, edges };
}

function reaches(doc: EditorDoc, from: string, to: string): boolean {
  const seen = new Set<string>();
  const queue = [from];
  for (let id = queue.pop(); id !== undefined; id = queue.pop()) {
    if (id === to) return true;
    if (seen.has(id)) continue;
    seen.add(id);
    for (const edge of doc.edges) if (edge.source === id) queue.push(edge.target);
  }
  return false;
}

/** Why a connection cannot be made, or null when it can. */
export function connectionProblem(doc: EditorDoc, catalog: BlockCatalog, link: Link): LocalizedText | null {
  const source = nodeOf(doc, link.source);
  const target = nodeOf(doc, link.target);
  if (!source || !target) return { ko: "연결할 블록을 찾을 수 없어요.", en: "That block no longer exists." };
  if (source.id === target.id) return { ko: "블록을 자기 자신에게 연결할 수 없어요.", en: "A block cannot connect to itself." };
  const from = catalog.get(source.data.nodeType);
  const to = catalog.get(target.data.nodeType);
  const input = to?.inputs.find(({ port }) => port === link.port);
  const fromName = { ko: from?.label.ko ?? source.data.nodeType, en: from?.label.en ?? source.data.nodeType };
  const toName = { ko: to?.label.ko ?? target.data.nodeType, en: to?.label.en ?? target.data.nodeType };
  if (!input) return { ko: `‘${toName.ko}’ 블록은 입력을 받지 않아요.`, en: `“${toName.en}” takes no input.` };
  if (!input.accepts.includes(source.data.nodeType)) {
    const names = input.accepts.map((type) => catalog.get(type)?.label);
    return {
      ko: `‘${toName.ko}’에는 ‘${fromName.ko}’ 블록을 연결할 수 없어요. 연결할 수 있는 블록: ${names.map((name) => name?.ko).filter(Boolean).join(", ")}`,
      en: `“${toName.en}” cannot read “${fromName.en}”. It accepts: ${names.map((name) => name?.en).filter(Boolean).join(", ")}`,
    };
  }
  const current = sourcesOf(doc, target, to, link.port);
  if (current.includes(source.id)) return { ko: "이미 연결돼 있어요.", en: "These are already connected." };
  if (input.many && current.length >= MAX_GATE_SOURCES) {
    return { ko: `신호는 ${MAX_GATE_SOURCES}개까지 묶을 수 있어요.`, en: `You can combine up to ${MAX_GATE_SOURCES} signals.` };
  }
  if (!input.many && from?.category === "signal" && target.data.nodeType !== "condition_filter") {
    const buys = (id: string) => directionsOf(doc, catalog, id).has("bullish");
    if (current.some(buys) && !buys(source.id)) {
      return {
        ko: "이 조건은 팔기만 해서, 여기에 연결하면 지금의 사는 조건이 빠져요. 문장 보기의 ‘팔 때’에서 ‘파는 조건’으로 더해 주세요.",
        en: "This condition only sells, so connecting it here would drop the buying rule. Add it under “Exit” in the sentence view.",
      };
    }
  }
  if (reaches(doc, target.id, source.id)) {
    return { ko: "연결이 되돌아와 끝없이 돌게 돼요.", en: "That would make the blocks loop forever." };
  }
  return null;
}

/** A block that waits for a buy and a sell on the same day, so that it never buys. */
export function blockedGate(doc: EditorDoc, catalog: BlockCatalog): string | null {
  return doc.nodes.find((node) => {
    if (node.data.nodeType !== "logic_gate" || directionsOf(doc, catalog, node.id).has("bullish")) return false;
    const sources = sourcesOf(doc, node, catalog.get(node.data.nodeType), "source_node_ids");
    return sources.some((id) => directionsOf(doc, catalog, id).has("bullish"));
  })?.id ?? null;
}

/** Connects a valid link. Single inputs switch to the new source; an invalid link changes nothing. */
export function connect(doc: EditorDoc, catalog: BlockCatalog, link: Link): EditorDoc {
  if (connectionProblem(doc, catalog, link)) return doc;
  const target = nodeOf(doc, link.target);
  const block = target && catalog.get(target.data.nodeType);
  const many = block?.inputs.find(({ port }) => port === link.port)?.many;
  const current = target && many ? sourcesOf(doc, target, block, link.port) : [];
  return setSources(doc, catalog, link.target, link.port, [...current, link.source]);
}

const LOST_MAIN_SIGNAL: LocalizedText = {
  ko: "이 블록을 지우면 묶음의 기준 신호가 없어져, 남은 신호가 매수 신호를 대신하고 매수 조건이나 사는 종목이 달라져요. 새 기준 신호를 먼저 연결하거나 골라 주세요.",
  en: "Deleting this leaves the logic gate without its main signal, so a signal that was only a filter would decide what to buy. Connect or choose a new main signal first.",
};
const WOULD_START_SELLING: LocalizedText = {
  ko: "이 묶음은 매도 신호를 막고 있어요. 지우면 남은 신호의 매도가 그대로 나가요. 남은 신호의 매도 설정을 먼저 바꾸거나 다른 신호를 연결해 주세요.",
  en: "This logic gate never sells, but the signal left would sell on its own. Change what that signal emits or connect another signal first.",
};

/** Why `heir` alone would not do what the gate does with it, or null when it would. */
function standInProblem(doc: EditorDoc, catalog: BlockCatalog, gate: StrategyFlowNode, heir: string): LocalizedText | null {
  const { primary_node_id: primary, bearish_policy: policy } = gate.data.config;
  if (heir !== primary && !canLead(doc, catalog, gate.id, heir)) return LOST_MAIN_SIGNAL;
  return policy === "none" && directionsOf(doc, catalog, heir).has("bearish") ? WOULD_START_SELLING : null;
}

/**
 * Removes nodes. When a removed node only passed one signal along (a signal block
 * fed by one other signal block), its readers move to that source. Otherwise their
 * input is cleared for the user to fill, because guessing would change the strategy.
 * A gate left with one signal has nothing to combine, so it goes too. The removal is
 * refused when the signal that takes over would not trade the way the gate did.
 * Mirrors `_may_stand_in` and `_settle_main_signals` in backend patch_ops.py.
 */
function settleRemoval(
  before: EditorDoc, catalog: BlockCatalog, ids: readonly string[],
): { doc: EditorDoc; problem: LocalizedText | null } {
  let doc = before;
  let problem: LocalizedText | null = null;
  const isGate = (node: StrategyFlowNode | undefined) => node?.data.nodeType === "logic_gate";
  const gateSources = (from: EditorDoc, node: StrategyFlowNode) =>
    sourcesOf(from, node, catalog.get(node.data.nodeType), "source_node_ids");

  function detach(id: string) {
    const node = nodeOf(doc, id);
    if (!node) return;
    const feeds = [...new Set(linksInto(doc, node, catalog).map(({ source }) => source))]
      .filter((source) => !isGate(node) || !ids.includes(source));
    const feed = feeds.length === 1 && feeds[0] ? nodeOf(doc, feeds[0]) : undefined;
    const category = (item: StrategyFlowNode) => catalog.get(item.data.nodeType)?.category ?? item.data.category;
    const heir = feed && category(feed) === "signal" && category(node) === "signal" ? feed : undefined;
    for (const { id: readerId, data: { nodeType } } of doc.nodes) {
      for (const { port, accepts } of catalog.get(nodeType)?.inputs ?? []) {
        // Looked up each time: healing one input rewrites the reader.
        const reader = nodeOf(doc, readerId);
        if (!reader) continue;
        const sources = sourcesOf(doc, reader, catalog.get(reader.data.nodeType), port);
        if (!sources.includes(id)) continue;
        const replacement = heir && accepts.includes(heir.data.nodeType) ? [heir.id] : [];
        if (isGate(node) && replacement[0] && !ids.includes(readerId)) {
          problem ??= standInProblem(doc, catalog, node, replacement[0]);
        }
        const healed = sources.flatMap((source) =>
          source === id ? replacement.filter((added) => !sources.includes(added)) : [source]);
        doc = setSources(doc, catalog, reader.id, port, healed);
        if (isGate(reader) && reader.data.config.primary_node_id === id && replacement[0]) {
          doc = updateConfig(doc, reader.id, { primary_node_id: replacement[0] });
        }
      }
    }
    doc = {
      ...doc,
      nodes: doc.nodes.filter((item) => item.id !== id),
      edges: doc.edges.filter(({ source, target }) => source !== id && target !== id),
    };
  }

  // Gates go last, when only the signals that stay are still connected to them.
  for (const id of ids) if (!isGate(nodeOf(before, id))) detach(id);
  for (const id of ids) if (isGate(nodeOf(before, id))) detach(id);
  const hadSeveral = new Set(before.nodes.filter((node) => isGate(node) && gateSources(before, node).length > 1).map(({ id }) => id));
  const pointless = () => doc.nodes.find((node) => hadSeveral.has(node.id) && gateSources(doc, node).length < 2);
  for (let gate = pointless(); gate; gate = pointless()) detach(gate.id);

  for (const node of doc.nodes.filter(isGate)) {
    const original = nodeOf(before, node.id);
    const { primary_node_id: primary } = node.data.config;
    if (typeof primary !== "string" || gateSources(doc, node).includes(primary)) continue;
    if (original && gateSources(before, original).includes(String(original.data.config.primary_node_id))) {
      problem ??= LOST_MAIN_SIGNAL;
    } else if (!nodeOf(doc, primary)) {
      doc = updateConfig(doc, node.id, { primary_node_id: undefined });
    }
  }
  return { doc, problem };
}

/** Why these blocks cannot be deleted, or null when they can. */
export function removalProblem(doc: EditorDoc, catalog: BlockCatalog, ids: readonly string[]): LocalizedText | null {
  return settleRemoval(doc, catalog, ids).problem;
}

/** Removes nodes and repairs what read them. A refused removal changes nothing. */
export function removeNodes(doc: EditorDoc, catalog: BlockCatalog, ids: readonly string[]): EditorDoc {
  const { doc: next, problem } = settleRemoval(doc, catalog, ids);
  return problem ? doc : next;
}

export type CanvasEdge = StrategyFlowEdge & { data: { edgeId: string; port: string | null } };

/**
 * Edges as drawn: one line per connected input, attached to that input's handle.
 * Stored edges keep their own handles, so loading and saving a graph stays lossless.
 */
export function canvasEdges(doc: EditorDoc, catalog: BlockCatalog): CanvasEdge[] {
  const drawn = new Set<string>();
  return doc.edges.flatMap((edge): CanvasEdge[] => {
    const target = nodeOf(doc, edge.target);
    if (!target) return [];
    const inputs = catalog.get(target.data.nodeType)?.inputs ?? [];
    const ports = linksInto(doc, target, catalog)
      .filter(({ source, port }) => source === edge.source && !drawn.has(JSON.stringify([source, target.id, port])))
      .map(({ port }) => port);
    if (!ports.length) {
      return [{
        ...edge, sourceHandle: "out", targetHandle: inputs[0]?.port ?? "in", animated: false,
        style: { strokeDasharray: "4 4" }, data: { edgeId: edge.id, port: null },
      }];
    }
    return ports.map((port, index) => {
      drawn.add(JSON.stringify([edge.source, target.id, port]));
      return {
        ...edge, id: index ? `${edge.id}:${port}` : edge.id,
        sourceHandle: "out", targetHandle: port, data: { edgeId: edge.id, port },
      };
    });
  });
}

export function removeCanvasEdges(doc: EditorDoc, catalog: BlockCatalog, removed: readonly CanvasEdge[]): EditorDoc {
  return removed.reduce((next, { source, target, data: { edgeId, port } }) => {
    const reader = nodeOf(next, target);
    if (!reader || port === null) return { ...next, edges: next.edges.filter(({ id }) => id !== edgeId) };
    const sources = sourcesOf(next, reader, catalog.get(reader.data.nodeType), port);
    return setSources(next, catalog, target, port, sources.filter((id) => id !== source));
  }, doc);
}

function freeSpot(doc: EditorDoc, wanted: { x: number; y: number }) {
  let { x } = wanted;
  const taken = () => doc.nodes.some(({ position }) =>
    Math.abs(position.y - wanted.y) < ROW - 20 && Math.abs(position.x - x) < COLUMN - 20);
  while (taken()) x += 10;
  return { x, y: wanted.y };
}

function descendants(doc: EditorDoc, id: string): Set<string> {
  return new Set(doc.nodes.filter((node) => node.id !== id && reaches(doc, id, node.id)).map((node) => node.id));
}

/** A sensible first comparison for each indicator (or AI confidence). Price-like ones compare against the close instead. */
const FIRST_COMPARISON: Readonly<Record<string, { operator: string; threshold: string }>> = {
  ai_signal: { operator: "gte", threshold: "0.65" },
  rsi: { operator: "lte", threshold: "30" },
  bollinger_pct_b: { operator: "lte", threshold: "0.20" },
  momentum_pct: { operator: "gt", threshold: "0" },
  macd_hist: { operator: "gt", threshold: "0" },
  drawdown_pct: { operator: "lte", threshold: "-0.07" },
  disparity_pct: { operator: "lte", threshold: "-0.05" },
  atr_pct: { operator: "lte", threshold: "0.05" },
};

function wireCondition(doc: EditorDoc, catalog: BlockCatalog, id: string, source: StrategyFlowNode): EditorDoc {
  const left = (from: string) => setSources(doc, catalog, id, "left_node_id", [from]);
  if (source.data.nodeType === "ohlcv_data") {
    // Today's close against yesterday's close.
    const both = setSources(left(source.id), catalog, id, "right_node_id", [source.id]);
    return updateConfig(both, id, { right_field: "previous_close" });
  }
  const first = FIRST_COMPARISON[String(source.data.config.indicator ?? source.data.nodeType)];
  if (first) return updateConfig(left(source.id), id, { ...first });
  const [price] = sourcesOf(doc, source, catalog.get(source.data.nodeType), "source_node_id");
  if (!price || nodeOf(doc, price)?.data.nodeType !== "ohlcv_data") return left(source.id);
  return setSources(left(price), catalog, id, "right_node_id", [source.id]);
}

export interface InsertRequest {
  readonly type: string;
  /** Block to read from. */
  readonly after?: string | null;
  /** Also sit between `after` and the blocks that read it, when both ends fit. */
  readonly splice?: boolean;
  /** Sit on exactly this line. `after` must be its source. */
  readonly between?: Link;
  readonly position?: { readonly x: number; readonly y: number };
}

/** Adds a block, connects it and gives it settings that already validate where that is possible. */
export function insertBlock(
  doc: EditorDoc,
  catalog: BlockCatalog,
  { type, after, splice = true, between, position }: InsertRequest,
): { doc: EditorDoc; id: string } {
  const id = newId(type.replace(/[^a-z0-9_]/gi, "_").slice(0, 50), doc.nodes.map((node) => node.id));
  const block = catalog.get(type);
  const source = after ? nodeOf(doc, after) : undefined;
  const input = source && block?.inputs.find(({ accepts }) => accepts.includes(source.data.nodeType));
  const sourceBlock = source && catalog.get(source.data.nodeType);
  // A condition reads a number, so putting it in a signal path would discard the signal's direction.
  const readers = between ? [between] : source && input && splice && type !== "condition_filter" && block?.category === "signal" && sourceBlock?.category === "signal"
    ? doc.nodes.flatMap((node) => linksInto(doc, node, catalog)).filter((link) => link.source === source.id
      && catalog.get(nodeOf(doc, link.target)?.data.nodeType ?? "")?.inputs
        .find(({ port }) => port === link.port)?.accepts.includes(type))
    : [];

  const lowest = Math.max(...doc.nodes.map((node) => node.position.y), 40 - ROW);
  const wanted = position ?? (source
    ? { x: source.position.x, y: source.position.y + ROW }
    : { x: 40, y: block?.inputs.length ? lowest + ROW : 40 });
  let next = doc;
  if (readers.length && source) {
    const behind = descendants(doc, source.id);
    const shift = readers.some(({ target }) => (nodeOf(doc, target)?.position.y ?? 0) < wanted.y + ROW);
    if (shift) {
      next = {
        ...next,
        nodes: next.nodes.map((node) => behind.has(node.id)
          ? { ...node, position: { ...node.position, y: node.position.y + ROW } } : node),
      };
    }
  }
  const node: StrategyFlowNode = {
    id,
    type: "strategyNode",
    position: freeSpot(next, wanted),
    data: { nodeType: type, label: id, category: block?.category ?? "data", config: defaultConfig(type) },
  };
  next = { ...next, nodes: [...next.nodes, node] };
  if (!source || !input) return { doc: next, id };

  if (type === "condition_filter") {
    next = wireCondition(next, catalog, id, source);
  } else if (input.many) {
    const loose = next.nodes.find((item) => item.id !== id && item.id !== source.id
      && input.accepts.includes(item.data.nodeType)
      && !next.edges.some((edge) => edge.source === item.id)
      && !reaches(next, item.id, source.id));
    // A copy of the only signal keeps the strategy's behavior until the user edits it.
    const copy = loose ? null : duplicateNode(next, catalog, source.id);
    if (copy) next = copy.doc;
    next = setSources(next, catalog, id, input.port, [source.id, loose?.id ?? copy?.id].filter((item) => item !== undefined));
  } else {
    next = setSources(next, catalog, id, input.port, [source.id]);
  }
  for (const { target, port } of readers) {
    const reader = nodeOf(next, target);
    if (!reader) continue;
    const sources = sourcesOf(next, reader, catalog.get(reader.data.nodeType), port);
    next = setSources(next, catalog, target, port, sources.map((item) => (item === source.id ? id : item)));
  }
  if (type === "ai_signal" && sourceBlock?.category !== "signal") {
    next = updateConfig(next, id, { require_upstream_bullish: false });
  }
  return { doc: next, id };
}

/** The block a palette pick should read from: the selected one, else the newest unused fit, else the newest fit. */
export function suggestSource(
  doc: EditorDoc,
  catalog: BlockCatalog,
  type: string,
  selectedId: string | null,
): Pick<InsertRequest, "after" | "splice"> {
  const accepts = new Set(catalog.get(type)?.inputs.flatMap((input) => input.accepts));
  const fits = doc.nodes.filter((node) => accepts.has(node.data.nodeType));
  if (fits.some(({ id }) => id === selectedId)) return { after: selectedId, splice: true };
  const unused = fits.filter(({ id }) => !doc.edges.some((edge) => edge.source === id));
  return { after: (unused.at(-1) ?? fits.at(-1))?.id ?? null, splice: false };
}

/** Copies a block with its settings and its inputs. Nothing reads the copy yet. */
export function duplicateNode(doc: EditorDoc, catalog: BlockCatalog, sourceId: string): { doc: EditorDoc; id: string } | null {
  const original = nodeOf(doc, sourceId);
  if (!original) return null;
  const id = newId(original.data.nodeType.slice(0, 50), doc.nodes.map((node) => node.id));
  const copy: StrategyFlowNode = {
    id,
    type: "strategyNode",
    position: freeSpot(doc, { x: original.position.x + COLUMN, y: original.position.y }),
    data: { ...original.data, label: id, config: structuredClone(original.data.config) },
  };
  const edges = [...doc.edges];
  for (const source of new Set(linksInto(doc, original, catalog).map((link) => link.source))) {
    if (!nodeOf(doc, source)) continue;
    edges.push({
      id: newId("edge", edges.map((edge) => edge.id)),
      source, sourceHandle: "out", target: id, targetHandle: "in", animated: true,
    });
  }
  return { doc: { ...doc, nodes: [...doc.nodes, copy], edges }, id };
}

/** Copied blocks and the connections into them. */
export interface BlockClip {
  readonly nodes: readonly StrategyFlowNode[];
  readonly links: readonly Link[];
}

export function copyBlocks(doc: EditorDoc, catalog: BlockCatalog, ids: readonly string[]): BlockClip | null {
  const nodes = doc.nodes.filter(({ id }) => ids.includes(id));
  if (!nodes.length) return null;
  return structuredClone({ nodes, links: nodes.flatMap((node) => linksInto(doc, node, catalog)) });
}

/**
 * Adds copies with new names. Connections among the copied blocks are kept, and so are connections
 * from blocks that are still here. Anything else is left open for the user to connect.
 */
export function pasteBlocks(doc: EditorDoc, catalog: BlockCatalog, clip: BlockClip): { doc: EditorDoc; ids: string[] } | null {
  if (!clip.nodes.length || doc.nodes.length + clip.nodes.length > MAX_NODES) return null;
  const renamed = new Map<string, string>();
  let next = doc;
  for (const original of clip.nodes) {
    const id = newId(original.data.nodeType.slice(0, 50), next.nodes.map((node) => node.id));
    renamed.set(original.id, id);
    const ports = new Set(catalog.get(original.data.nodeType)?.inputs.map(({ port }) => port));
    const config = Object.fromEntries(Object.entries(structuredClone(original.data.config)).filter(([key]) => !ports.has(key)));
    const { x, y } = original.position;
    next = { ...next, nodes: [...next.nodes, { ...original, id, selected: false, position: freeSpot(next, { x: x + 30, y: y + 30 }), data: { ...original.data, label: id, config } }] };
  }
  for (const { source, target, port } of clip.links) {
    const to = renamed.get(target);
    const from = renamed.get(source) ?? source;
    const node = to === undefined ? undefined : nodeOf(next, to);
    if (!to || !node || connectionProblem(next, catalog, { source: from, target: to, port })) continue;
    const { config } = node.data;
    next = connect(next, catalog, { source: from, target: to, port });
    // Reconnecting picks fresh fields; the copied settings win.
    const primary = config.primary_node_id;
    next = updateConfig(next, to, {
      ...Object.fromEntries(["left_field", "right_field"].filter((key) => config[key] !== undefined).map((key) => [key, config[key]])),
      ...(typeof primary === "string" ? { primary_node_id: renamed.get(primary) ?? primary } : {}),
    });
  }
  return { doc: next, ids: [...renamed.values()] };
}

/** Moves the end of one line to another block. An invalid move changes nothing. */
export function rewire(doc: EditorDoc, catalog: BlockCatalog, from: CanvasEdge, to: Link): EditorDoc {
  const detached = removeCanvasEdges(doc, catalog, [from]);
  return connectionProblem(detached, catalog, to) ? doc : connect(detached, catalog, to);
}

/** The first input of `target` that takes `source`, preferring an empty one. */
export function openPort(doc: EditorDoc, catalog: BlockCatalog, source: string, target: string): Link | null {
  const node = nodeOf(doc, target);
  const block = node && catalog.get(node.data.nodeType);
  if (!node || !block) return null;
  const links = block.inputs.map(({ port }) => ({ source, target, port })).filter((link) => !connectionProblem(doc, catalog, link));
  return links.find(({ port }) => !sourcesOf(doc, node, block, port).length) ?? links[0] ?? null;
}

export interface PortState extends NodeInput {
  readonly selected: readonly string[];
  readonly options: readonly { readonly id: string; readonly type: string }[];
}

/** What each input of a node reads now and could read instead. Drives the settings form. */
export function portStates(doc: EditorDoc, catalog: BlockCatalog, nodeId: string): PortState[] {
  const node = nodeOf(doc, nodeId);
  const block = node && catalog.get(node.data.nodeType);
  if (!node || !block) return [];
  return block.inputs.map((input) => {
    const selected = sourcesOf(doc, node, block, input.port);
    const options = doc.nodes
      .filter(({ id }) => selected.includes(id)
        || !connectionProblem(doc, catalog, { source: id, target: nodeId, port: input.port }))
      .map(({ id, data }) => ({ id, type: data.nodeType }));
    return { ...input, selected, options };
  });
}
