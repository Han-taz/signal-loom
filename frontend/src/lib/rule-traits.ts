/** What the test page says about a rule, read from its blocks and never from its name or IDs. */
import { decimalSign, compareDecimal } from "@/lib/format";
import { fieldName, type Copy } from "@/lib/quant-text";
import { readRuleFlow, clauseIds, type Clause } from "@/lib/rule-flow";
import { indicatorText, operandText, symbolText, type TextContext } from "@/lib/rule-text";
import { DecimalStringSchema, SymbolSchema } from "@/lib/schemas";
import { symbolKey } from "@/lib/symbols";
import { BUILTIN_BLOCKS } from "@/lib/workflow-blocks";
import { docFromGraph, type EditorDoc } from "@/lib/workflow-editor";
import type { StrategyFlowNode } from "@/lib/workflow-graph";
import type { WorkflowGraph } from "@/lib/workflow-schemas";

const roleText = (buys: boolean, sells: boolean, t: Copy): string =>
  buys && sells ? t("사고파는 조건", "Buy and sell condition:") : buys ? t("사는 조건", "Buy condition:") : sells ? t("파는 조건", "Sell condition:") : t("조건", "Condition:");

/** "파는 조건 14일 RSI 기준값" for a setting that a test can vary. `names` holds stock names by `KRX:005930`. */
export function settingName({ node_id, field }: { node_id: string; field: string }, graph: WorkflowGraph | null, names: ReadonlyMap<string, string>, t: Copy): string {
  const setting = fieldName(field, t);
  const doc = graph && docFromGraph(graph);
  const node = doc?.nodes.find(({ id }) => id === node_id);
  if (!doc || !node) return setting;
  const { nodeType, config } = node.data;
  const flow = readRuleFlow(doc, BUILTIN_BLOCKS);
  const priceOf = (id: string | null) => SymbolSchema.safeParse(doc.nodes.find((item) => item.id === id)?.data.config.symbol).data;
  const stocks = new Set(flow.chains.flatMap(({ priceId }) => { const symbol = priceOf(priceId); return symbol ? [symbolKey(symbol)] : []; }));
  const context: TextContext = { ko: t("ko", "en") === "ko", doc, names, traded: stocks.size === 1 ? [...stocks][0]! : null };
  // A sell condition that lets buying go on while it is false is still a sell condition.
  const buying = (id: string) => flow.entryIds.has(id) && doc.nodes.find((item) => item.id === id)?.data.config.emit_direction !== "bearish";
  const role = (ids: readonly string[]) => roleText(ids.some(buying), ids.some((id) => flow.exitIds.has(id)), t);
  const readers = (id: string) => doc.nodes.filter(({ data }) => data.config.left_node_id === id || data.config.right_node_id === id).map((reader) => reader.id);

  if (nodeType === "indicator") {
    const reading = indicatorText(context, node);
    const twin = doc.nodes.some((other) => other.id !== node_id && other.data.nodeType === "indicator" && indicatorText(context, other) === reading);
    return [...(twin ? [role(readers(node_id))] : []), reading, setting].join(" ");
  }
  if (nodeType === "condition_filter") {
    return [role([node_id]), operandText(context, config.left_node_id, config.left_field ?? "value"), setting].join(" ");
  }
  const chain = flow.chains.find(({ exits }) => exits.some((exit) => clauseIds(exit).includes(node_id)));
  const symbol = stocks.size > 1 && chain ? priceOf(chain.priceId) : undefined;
  return symbol ? `${symbolText(symbol, names, context.ko)} ${setting}` : setting;
}

type Direction = "strength" | "weakness" | "neither";
type Side = "above" | "below";

const PASSED: Record<string, Side> = { gt: "above", gte: "above", crosses_above: "above", lt: "below", lte: "below", crosses_below: "below" };
/** A cross that did not happen says nothing about where the price is. */
const FAILED: Record<string, Side> = { gt: "below", gte: "below", lt: "above", lte: "above" };
/** The value that separates rising from falling. */
const MIDDLE: Record<string, string> = { momentum_pct: "0", macd_hist: "0", disparity_pct: "0", rsi: "50", bollinger_pct_b: "0.5" };
const AVERAGES = new Set(["sma", "ema"]);

/** Days a price or an average looks back: 0 for the close itself. Null for anything that is not a price level. */
function smoothing({ kind, period }: Operand): number | null {
  return kind === "close" ? 0 : AVERAGES.has(kind) ? period : null;
}

interface Operand { kind: string; period: number }

function operand(doc: EditorDoc, id: unknown, field: unknown): Operand | null {
  if (field === "latest_close") return { kind: "close", period: 0 };
  const node = doc.nodes.find((item) => item.id === id);
  if ((field ?? "value") !== "value" || node?.data.nodeType !== "indicator") return null;
  return { kind: String(node.data.config.indicator), period: Number(node.data.config.period) };
}

/** Whether a condition holds while prices rise (`strength`), while they fall, or tells neither. */
function conditionDirection(doc: EditorDoc, { data: { nodeType, config } }: StrategyFlowNode, when: "pass" | "fail"): Direction {
  if (nodeType !== "condition_filter") return "neither";
  const side = (when === "pass" ? PASSED : FAILED)[String(config.operator)];
  const left = operand(doc, config.left_node_id, config.left_field);
  if (!side || !left) return "neither";
  if (!config.right_node_id) {
    const threshold = DecimalStringSchema.safeParse(String(config.threshold)).data;
    if (threshold === undefined) return "neither";
    if (left.kind === "drawdown_pct") return side === "below" && decimalSign(threshold) < 0 ? "weakness" : "neither";
    const middle = MIDDLE[left.kind];
    if (middle === undefined) return "neither";
    const from = compareDecimal(threshold, middle);
    return side === "above" && from >= 0 ? "strength" : side === "below" && from <= 0 ? "weakness" : "neither";
  }
  const right = operand(doc, config.right_node_id, config.right_field);
  if (!right) return "neither";
  const [fast, slow] = [smoothing(left), smoothing(right)];
  if (fast !== null && slow !== null) return fast === slow ? "neither" : (fast < slow) === (side === "above") ? "strength" : "weakness";
  // Relative strength: one return against another.
  if (left.kind === "momentum_pct" && right.kind === "momentum_pct") return side === "above" ? "strength" : "weakness";
  if (left.kind !== "close") return "neither";
  if (side === "above") return right.kind === "donchian_high" || right.kind === "bollinger_upper" ? "strength" : "neither";
  return right.kind === "donchian_low" || right.kind === "bollinger_lower" ? "weakness" : "neither";
}

function clauseDirection(doc: EditorDoc, clause: Clause): Direction {
  if (clause.kind === "signal") {
    const node = doc.nodes.find(({ id }) => id === clause.nodeId);
    return node ? conditionDirection(doc, node, clause.when) : "neither";
  }
  if (clause.kind !== "group") return "neither";
  const found = clause.items.map((item) => clauseDirection(doc, item));
  const told = found.filter((direction) => direction !== "neither");
  const [first] = told;
  if (!first || told.some((direction) => direction !== first)) return "neither";
  // Any of the conditions can act alone, so one that tells nothing spoils the group.
  return clause.mode === "any" && told.length < found.length ? "neither" : first;
}

/**
 * True when every order buys strength, sells only on weakness or a stop, and never at a fixed
 * profit. Only such a rule normally lives on many small losses and a few large gains.
 */
export function followsTrend(graph: WorkflowGraph): boolean {
  const doc = docFromGraph(graph);
  const { chains, standalone } = readRuleFlow(doc, BUILTIN_BLOCKS);
  const letsProfitsRun = (exit: Clause): boolean => {
    if (exit.kind !== "guard") return clauseDirection(doc, exit) === "weakness";
    const config = doc.nodes.find(({ id }) => id === exit.nodeId)?.data.config;
    return config !== undefined && (config.take_profit_pct ?? null) === null;
  };
  return standalone.length === 0 && chains.length > 0 && chains.every(({ entry, exits }) =>
    entry !== null && clauseDirection(doc, entry) === "strength" && exits.length > 0 && exits.every(letsProfitsRun));
}
