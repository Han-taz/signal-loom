/**
 * What makes a strategy buy and what makes it sell, read from its blocks. Both views use this, so
 * the graph's two columns and the outline's sections always agree. Mirrors the signal rules of
 * ConditionFilterNode, LogicGateNode, PositionGuardNode and AISignalNode in backend nodes.py.
 */
import type { BlockCatalog } from "@/lib/workflow-blocks";
import { sourcesOf, type EditorDoc } from "@/lib/workflow-editor";
import type { StrategyFlowNode } from "@/lib/workflow-graph";

export type Clause =
  /** A condition that acts when it is true (`pass`) or when it is not (`fail`). */
  | { readonly kind: "signal"; readonly nodeId: string; readonly when: "pass" | "fail" }
  | { readonly kind: "guard"; readonly nodeId: string }
  | { readonly kind: "ai"; readonly nodeId: string }
  | { readonly kind: "group"; readonly nodeId: string; readonly mode: "all" | "any"; readonly items: readonly Clause[];
    /** Gates of the same kind inside this one. They read as one group. */
    readonly merged: readonly string[] };

/** One path that ends in an order: a sizing block and everything that decides it. */
export interface RuleChain {
  readonly sizerId: string;
  /** Null when nothing can produce a buy. */
  readonly entry: Clause | null;
  /** Any one of these sells everything. Empty means the strategy never sells by itself. */
  readonly exits: readonly Clause[];
  /** The price block whose stock is traded. */
  readonly priceId: string | null;
}

export interface RuleFlow {
  readonly chains: readonly RuleChain[];
  /** Blocks that place orders by themselves: rebalance, rank and disclosure replay. */
  readonly standalone: readonly string[];
  readonly orders: readonly string[];
  readonly entryIds: ReadonlySet<string>;
  readonly exitIds: ReadonlySet<string>;
  /** Blocks that lead to an order. */
  readonly used: ReadonlySet<string>;
}

const CONDITIONS = new Set(["condition_filter", "formula_condition"]);
const STANDALONE = new Set(["rebalance_allocator", "universe_rank", "disclosure_replay"]);
export const isCondition = (type: string): boolean => CONDITIONS.has(type);

export function clauseIds(clause: Clause): string[] {
  return clause.kind === "group" ? [clause.nodeId, ...clause.merged, ...clause.items.flatMap(clauseIds)] : [clause.nodeId];
}

/** The conditions, guards and AI reviews of a clause, without its groups. */
export function leavesOf(clause: Clause | null): Exclude<Clause, { kind: "group" }>[] {
  if (!clause) return [];
  return clause.kind === "group" ? clause.items.flatMap(leavesOf) : [clause];
}

export function readRuleFlow(doc: EditorDoc, catalog: BlockCatalog): RuleFlow {
  const nodes = new Map(doc.nodes.map((node) => [node.id, node]));
  const read = (node: StrategyFlowNode, port: string) =>
    sourcesOf(doc, node, catalog.get(node.data.nodeType), port).filter((id) => nodes.has(id));

  function group(nodeId: string, mode: "all" | "any", items: readonly Clause[]): Clause | null {
    if (items.length < 2) return items[0] ?? null;
    const same = (item: Clause) => item.kind === "group" && item.mode === mode ? item : null;
    return {
      kind: "group", nodeId, mode, items: items.flatMap((item) => same(item)?.items ?? [item]),
      merged: items.flatMap((item) => { const inner = same(item); return inner && inner.nodeId !== nodeId ? [inner.nodeId, ...inner.merged] : inner?.merged ?? []; }),
    };
  }

  function entryOf(id: string | undefined, seen: readonly string[]): Clause | null {
    const node = id === undefined ? undefined : nodes.get(id);
    if (!node || seen.includes(node.id)) return null;
    const { nodeType, config } = node.data;
    const next = [...seen, node.id];
    if (isCondition(nodeType)) {
      if ((config.emit_direction ?? "bullish") === "bullish") return { kind: "signal", nodeId: node.id, when: "pass" };
      return config.else_direction === "bullish" ? { kind: "signal", nodeId: node.id, when: "fail" } : null;
    }
    if (nodeType === "position_guard") return entryOf(read(node, "source_node_id")[0], next);
    if (nodeType === "ai_signal") {
      const before = entryOf(read(node, "source_node_id")[0], next);
      const review: Clause = { kind: "ai", nodeId: node.id };
      if (!before) return config.require_upstream_bullish === true ? null : review;
      return group(node.id, "all", [before, review]);
    }
    if (nodeType === "logic_gate") {
      const parts = read(node, "source_node_ids").map((source) => entryOf(source, next));
      const able = parts.filter((part) => part !== null);
      if (config.operator === "or") return group(node.id, "any", able);
      return able.length === parts.length ? group(node.id, "all", able) : null;
    }
    return null;
  }

  function exitsOf(id: string | undefined, seen: readonly string[]): Clause[] {
    const node = id === undefined ? undefined : nodes.get(id);
    if (!node || seen.includes(node.id)) return [];
    const { nodeType, config } = node.data;
    const next = [...seen, node.id];
    if (isCondition(nodeType)) {
      if (config.emit_direction === "bearish") return [{ kind: "signal", nodeId: node.id, when: "pass" }];
      return config.else_direction === "bearish" ? [{ kind: "signal", nodeId: node.id, when: "fail" }] : [];
    }
    if (nodeType === "position_guard") {
      return [...exitsOf(read(node, "source_node_id")[0], next), { kind: "guard", nodeId: node.id }];
    }
    if (nodeType === "ai_signal") {
      const before = exitsOf(read(node, "source_node_id")[0], next);
      return config.non_inverting === false ? [...before, { kind: "ai", nodeId: node.id }] : before;
    }
    if (nodeType === "logic_gate") {
      const sources = read(node, "source_node_ids");
      const policy = config.bearish_policy ?? "any";
      if (policy === "none") return [];
      if (policy === "primary_only") return exitsOf(String(config.primary_node_id ?? ""), next);
      const parts = sources.map((source) => exitsOf(source, next));
      if (policy === "any") return parts.flat();
      if (parts.some((part) => !part.length)) return [];
      const all = group(node.id, "all", parts.flatMap((part) => group(node.id, "any", part) ?? []));
      return all ? [all] : [];
    }
    return [];
  }

  function priceOf(id: string | undefined, seen: readonly string[]): string | null {
    const node = id === undefined ? undefined : nodes.get(id);
    if (!node || seen.includes(node.id)) return null;
    if (node.data.nodeType === "ohlcv_data") return node.id;
    const next = [...seen, node.id];
    if (node.data.nodeType === "logic_gate") {
      const primary = node.data.config.primary_node_id;
      return priceOf(typeof primary === "string" ? primary : undefined, next);
    }
    const input = catalog.get(node.data.nodeType)?.inputs[0];
    return input ? priceOf(read(node, input.port)[0], next) : null;
  }

  const orders = doc.nodes.filter(({ data }) => data.nodeType === "order_intent").map(({ id }) => id);
  const standalone = doc.nodes.filter(({ data }) => STANDALONE.has(data.nodeType)).map(({ id }) => id);
  const chains = doc.nodes.filter(({ data }) => data.nodeType === "position_sizer").map((sizer): RuleChain => {
    const [source] = read(sizer, "signal_node_id");
    return {
      sizerId: sizer.id,
      entry: entryOf(source, []),
      exits: sizer.data.config.exit_on_bearish === false ? [] : exitsOf(source, []),
      priceId: priceOf(source, []),
    };
  });

  const used = new Set<string>([...orders, ...standalone]);
  const queue = [...used];
  const feeding = new Map<string, string[]>();
  for (const { source, target } of doc.edges) feeding.set(target, [...(feeding.get(target) ?? []), source]);
  for (let id = queue.pop(); id !== undefined; id = queue.pop()) {
    for (const source of feeding.get(id) ?? []) {
      if (used.has(source)) continue;
      used.add(source);
      queue.push(source);
    }
  }
  return {
    chains, standalone, orders, used,
    entryIds: new Set(chains.flatMap(({ entry }) => entry ? clauseIds(entry) : [])),
    exitIds: new Set(chains.flatMap(({ exits }) => exits.flatMap(clauseIds))),
  };
}
