/** Edits that people think of as one step, such as "stop at a 7% loss", made of block edits. */
import { SymbolSchema, type SymbolId } from "@/lib/schemas";
import { leavesOf, readRuleFlow, type RuleChain } from "@/lib/rule-flow";
import { withEnoughHistory } from "@/lib/rule-text";
import type { BlockCatalog, LocalizedText } from "@/lib/workflow-blocks";
import { insertBlock, linksInto, removeNodes, setSources, sourcesOf, updateConfig, type EditorDoc, type Link } from "@/lib/workflow-editor";
import { WorkflowGraphSchema, type WorkflowGraph } from "@/lib/workflow-schemas";

export interface ActionResult { readonly doc: EditorDoc; readonly id: string }

const nodeOf = (doc: EditorDoc, id: string) => doc.nodes.find((node) => node.id === id);

/** A strategy that only knows its stock. */
export function blankGraph(symbol: SymbolId, name: string, id: string): WorkflowGraph {
  return WorkflowGraphSchema.parse({
    id, name, execution_policy: "APPROVAL_REQUIRED",
    nodes: [{ id: "data", type: "ohlcv_data", config: { symbol, lookback: 60 }, ui_position: { x: 0, y: 0 } }],
  });
}

const signalLink = (doc: EditorDoc, catalog: BlockCatalog, id: string): Link | null => {
  const node = nodeOf(doc, id);
  return node ? linksInto(doc, node, catalog)[0] ?? null : null;
};

/** The line where new conditions join: above any guard and AI review. */
function joinPoint(doc: EditorDoc, catalog: BlockCatalog, sizerId: string): Link | null {
  let link = signalLink(doc, catalog, sizerId);
  for (let count = 0; link && count < doc.nodes.length; count += 1) {
    const type = nodeOf(doc, link.source)?.data.nodeType;
    if (type !== "position_guard" && type !== "ai_signal") return link;
    const above = signalLink(doc, catalog, link.source);
    if (!above || catalog.get(nodeOf(doc, above.source)?.data.nodeType ?? "")?.category !== "signal") return link;
    link = above;
  }
  return link;
}

/** Steps over gates that only add selling, down to the line that decides buying. */
function entryPoint(doc: EditorDoc, catalog: BlockCatalog, chain: RuleChain, from: Link): Link {
  const wanted = leavesOf(chain.entry).map(({ nodeId }) => nodeId);
  if (!wanted.length) return from;
  const feeding = (id: string, seen = new Set<string>()): Set<string> => {
    if (seen.has(id)) return seen;
    seen.add(id);
    doc.edges.forEach(({ source, target }) => { if (target === id) feeding(source, seen); });
    return seen;
  };
  let link = from;
  for (let count = 0; count < doc.nodes.length; count += 1) {
    const gate = nodeOf(doc, link.source);
    if (gate?.data.nodeType !== "logic_gate" || gate.data.config.operator !== "or") return link;
    const buying = linksInto(doc, gate, catalog).filter(({ source }) => { const found = feeding(source); return wanted.every((id) => found.has(id)); });
    const [only] = buying;
    if (!only || buying.length > 1) return link;
    link = only;
  }
  return link;
}

/** Adds what is missing between a signal and an order. */
function finish(doc: EditorDoc, catalog: BlockCatalog, signalId: string): EditorDoc {
  const loose = doc.nodes.find((node) => node.data.nodeType === "position_sizer" && !linksInto(doc, node, catalog).length);
  const sized = loose
    ? { doc: setSources(doc, catalog, loose.id, "signal_node_id", [signalId]), id: loose.id }
    : insertBlock(doc, catalog, { type: "position_sizer", after: signalId });
  if (sized.doc.edges.some(({ source }) => source === sized.id)) return sized.doc;
  return insertBlock(sized.doc, catalog, { type: "order_intent", after: sized.id }).doc;
}

export type ConditionRole = "entry" | "exit";

/** A condition people start from. Every value can be changed afterwards where it stands. */
export interface ConditionStart {
  readonly key: string;
  readonly role: ConditionRole;
  readonly label: LocalizedText;
  readonly words: string;
  /** A formula instead of an indicator. */
  readonly expression?: string;
  readonly indicator?: string;
  readonly period?: number;
  readonly operator?: string;
  /** Compares the indicator with this number. Without it, the close is compared with the indicator. */
  readonly threshold?: string;
}

export const CONDITION_STARTS: readonly ConditionStart[] = [
  { key: "buy-rsi", role: "entry", label: { ko: "RSI가 30 이하면 사기", en: "Buy when RSI is 30 or less" }, words: "과매도 rsi oversold", indicator: "rsi", period: 14, operator: "lte", threshold: "30" },
  { key: "buy-average", role: "entry", label: { ko: "종가가 20일 평균보다 높으면 사기", en: "Buy above the 20-day average" }, words: "이동평균 추세 sma trend", indicator: "sma", period: 20, operator: "gt" },
  { key: "buy-high", role: "entry", label: { ko: "20일 최고가를 넘으면 사기", en: "Buy above the 20-day high" }, words: "신고가 돌파 breakout", indicator: "donchian_high", period: 20, operator: "gt" },
  { key: "buy-dip", role: "entry", label: { ko: "20일 고점보다 7% 내리면 사기", en: "Buy 7% below the 20-day high" }, words: "눌림목 하락 dip drawdown", indicator: "drawdown_pct", period: 20, operator: "lte", threshold: "-0.07" },
  { key: "buy-momentum", role: "entry", label: { ko: "60일 수익률이 0%보다 높으면 사기", en: "Buy when the 60-day return is positive" }, words: "모멘텀 momentum", indicator: "momentum_pct", period: 60, operator: "gt", threshold: "0" },
  { key: "buy-macd", role: "entry", label: { ko: "MACD 힘이 0보다 높으면 사기", en: "Buy when MACD is above 0" }, words: "macd", indicator: "macd_hist", period: 12, operator: "gt", threshold: "0" },
  { key: "buy-volume", role: "entry", label: { ko: "거래량이 20일 평균의 2배를 넘으면 사기", en: "Buy when volume is over twice its 20-day average" }, words: "거래량 급증 폭증 volume", expression: "volume > 2 * sma(volume, 20)[1]" },
  { key: "buy-formula", role: "entry", label: { ko: "직접 쓴 수식이 맞으면 사기", en: "Buy when my formula is true" }, words: "수식 formula", expression: "close > sma(close, 20)" },
  { key: "sell-rsi", role: "exit", label: { ko: "RSI가 70 이상이면 팔기", en: "Sell when RSI is 70 or more" }, words: "과매수 rsi overbought", indicator: "rsi", period: 14, operator: "gte", threshold: "70" },
  { key: "sell-average", role: "exit", label: { ko: "종가가 20일 평균보다 낮으면 팔기", en: "Sell below the 20-day average" }, words: "이동평균 추세 sma trend", indicator: "sma", period: 20, operator: "lt" },
  { key: "sell-low", role: "exit", label: { ko: "10일 최저가보다 낮으면 팔기", en: "Sell below the 10-day low" }, words: "이탈 저가 low", indicator: "donchian_low", period: 10, operator: "lt" },
  { key: "sell-macd", role: "exit", label: { ko: "MACD 힘이 0보다 낮으면 팔기", en: "Sell when MACD is below 0" }, words: "macd", indicator: "macd_hist", period: 12, operator: "lt", threshold: "0" },
  { key: "sell-formula", role: "exit", label: { ko: "직접 쓴 수식이 맞으면 팔기", en: "Sell when my formula is true" }, words: "수식 formula", expression: "close < sma(close, 20)" },
];

/** Adds the block that decides, with the indicator it reads. An indicator that is already there is shared. */
function placeCondition(doc: EditorDoc, catalog: BlockCatalog, price: string, start: ConditionStart): ActionResult {
  const { expression, indicator, period, operator, threshold } = start;
  if (indicator === undefined) {
    const added = insertBlock(doc, catalog, { type: "formula_condition", after: price, splice: false });
    return { ...added, doc: updateConfig(added.doc, added.id, { expression }) };
  }
  const known = doc.nodes.find(({ data: { nodeType, config } }) =>
    nodeType === "indicator" && config.source_node_id === price && config.indicator === indicator && config.period === period);
  let next = doc;
  let reading = known?.id;
  if (!reading) {
    const added = insertBlock(next, catalog, { type: "indicator", after: price, splice: false });
    next = withEnoughHistory(updateConfig(added.doc, added.id, { indicator, period }));
    reading = added.id;
  }
  const condition = insertBlock(next, catalog, { type: "condition_filter", after: price, splice: false });
  next = setSources(condition.doc, catalog, condition.id, "right_node_id", threshold === undefined ? [reading] : []);
  if (threshold !== undefined) next = setSources(next, catalog, condition.id, "left_node_id", [reading]);
  return { doc: updateConfig(next, condition.id, { operator, threshold }), id: condition.id };
}

/** Adds one condition to what buys or to what sells. Everything already there keeps working. */
export function addCondition(doc: EditorDoc, catalog: BlockCatalog, start: ConditionStart, chain: RuleChain | undefined): ActionResult {
  const { role } = start;
  let next = doc;
  let price = chain?.priceId ?? doc.nodes.find(({ data }) => data.nodeType === "ohlcv_data")?.id;
  if (!price) {
    const added = insertBlock(next, catalog, { type: "ohlcv_data" });
    next = added.doc;
    price = added.id;
  }
  const added = placeCondition(next, catalog, price, start);
  // A strategy that sells when its buying rule ends keeps doing so with one more condition.
  const holds = chain ? leavesOf(chain.entry).some(({ nodeId }) =>
    chain.exits.flatMap(leavesOf).some((exit) => exit.kind === "signal" && exit.when === "fail" && exit.nodeId === nodeId)) : false;
  next = updateConfig(added.doc, added.id, role === "entry"
    ? { emit_direction: "bullish", else_direction: holds ? "bearish" : "neutral" }
    : { emit_direction: "bearish", else_direction: "neutral" });
  const joint = chain && joinPoint(next, catalog, chain.sizerId);
  const link = joint && role === "entry" ? entryPoint(next, catalog, chain, joint) : joint;
  if (!chain) return { doc: finish(next, catalog, added.id), id: added.id };
  if (!link) return { doc: setSources(next, catalog, chain.sizerId, "signal_node_id", [added.id]), id: added.id };

  const head = nodeOf(next, link.source);
  const wanted = role === "entry" ? "and" : "or";
  const sources = head ? sourcesOf(next, head, catalog.get(head.data.nodeType), "source_node_ids") : [];
  const joins = head?.data.nodeType === "logic_gate" && head.data.config.operator === wanted && sources.length < 8
    && (role === "entry" || head.data.config.bearish_policy === "any");
  if (head && joins) {
    next = setSources(next, catalog, head.id, "source_node_ids", [...sources, added.id]);
  } else {
    const gate = insertBlock(next, catalog, { type: "logic_gate" });
    next = setSources(gate.doc, catalog, gate.id, "source_node_ids", [link.source, added.id]);
    next = updateConfig(next, gate.id, { operator: wanted, primary_node_id: link.source, bearish_policy: "any" });
    const reader = nodeOf(next, link.target);
    const many = reader && catalog.get(reader.data.nodeType)?.inputs.find(({ port }) => port === link.port)?.many;
    const kept = many ? sourcesOf(next, reader, catalog.get(reader.data.nodeType), link.port).filter((id) => id !== link.source) : [];
    next = setSources(next, catalog, link.target, link.port, [...kept, gate.id]);
  }
  if (role === "exit") next = updateConfig(next, chain.sizerId, { exit_on_bearish: true });
  return { doc: next, id: added.id };
}

export type GuardField = "stop_loss_pct" | "take_profit_pct" | "trailing_stop_pct";
const GUARD_START: Readonly<Record<GuardField, string>> = { stop_loss_pct: "0.07", take_profit_pct: "0.20", trailing_stop_pct: "0.10" };

export function addGuard(doc: EditorDoc, catalog: BlockCatalog, chain: RuleChain, field: GuardField): ActionResult | null {
  const link = signalLink(doc, catalog, chain.sizerId);
  if (!link) return null;
  const current = nodeOf(doc, link.source);
  const added = current?.data.nodeType === "position_guard" ? { doc, id: current.id }
    : insertBlock(doc, catalog, { type: "position_guard", after: link.source, between: link });
  const cleared = current?.id === added.id ? {} : { stop_loss_pct: undefined };
  const next = updateConfig(added.doc, added.id, { ...cleared, [field]: GUARD_START[field] });
  return { doc: updateConfig(next, chain.sizerId, { exit_on_bearish: true }), id: added.id };
}

/** Removes one limit, and the block once it has none left. */
export function removeGuard(doc: EditorDoc, catalog: BlockCatalog, id: string, field: string): EditorDoc {
  const next = updateConfig(doc, id, { [field]: undefined });
  const config = nodeOf(next, id)?.data.config ?? {};
  const left = Object.keys(GUARD_START).some((key) => config[key] !== undefined && config[key] !== null);
  return left ? next : removeNodes(doc, catalog, [id]);
}

/** Sells everything once the buying rule stops being true. */
export function sellWhenEntryFails(doc: EditorDoc, catalog: BlockCatalog, chain: RuleChain): EditorDoc {
  let next = updateConfig(doc, chain.sizerId, { exit_on_bearish: true });
  for (const leaf of leavesOf(chain.entry)) {
    if (leaf.kind === "signal" && leaf.when === "pass") next = updateConfig(next, leaf.nodeId, { else_direction: "bearish" });
  }
  const seen = new Set<string>();
  const queue = [signalLink(next, catalog, chain.sizerId)?.source];
  for (let id = queue.pop(); id !== undefined; id = queue.pop()) {
    const node = nodeOf(next, id);
    if (!node || seen.has(id)) continue;
    seen.add(id);
    if (node.data.nodeType === "logic_gate") next = updateConfig(next, id, { bearish_policy: node.data.config.operator === "or" ? "all" : "any" });
    queue.push(...linksInto(next, node, catalog).map(({ source }) => source));
  }
  return next;
}

/** Stops a condition from selling when it is no longer true. It still buys. */
export const keepWhenFalse = (doc: EditorDoc, id: string): EditorDoc => updateConfig(doc, id, { else_direction: "neutral" });

/** Points every price block that is traded, or was not named, at another stock. */
export function changeStock(doc: EditorDoc, catalog: BlockCatalog, symbol: SymbolId): EditorDoc {
  const { chains } = readRuleFlow(doc, catalog);
  const traded = new Set(chains.map(({ priceId }) => priceId));
  return doc.nodes.reduce((next, { id, data: { nodeType } }) => {
    if (nodeType === "ohlcv_data" && traded.has(id)) return updateConfig(next, id, { symbol: SymbolSchema.parse(symbol) });
    return next;
  }, doc);
}
