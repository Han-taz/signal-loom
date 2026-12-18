import { STOCKS, type PlainRules } from "@/lib/plain-strategy";
import type { SymbolId } from "@/lib/schemas";
import { STRATEGY_PRESETS } from "@/lib/workflow-graph";
import type { ExecutionPolicy, WorkflowGraph } from "@/lib/workflow-schemas";

export const PACES = [
  { key: "slow", pair: [5, 12], single: [7] },
  { key: "standard", pair: [2, 5], single: [3] },
  { key: "fast", pair: [1, 3], single: [1] },
] as const;

export function currentPace({ windows }: PlainRules) {
  if (!windows) return null;
  return PACES.find((pace) => (windows.right ? pace.pair : pace.single)
    .every((period, index) => period === windows.indicators[index]?.period))?.key ?? null;
}

export function withAiGuard(graph: WorkflowGraph, model: string | null): WorkflowGraph {
  const next = structuredClone(graph);
  const signal = next.nodes.find((n) => n.type === "condition_filter");
  const sizer = next.nodes.find((n) => n.type === "position_sizer");
  const existingAi = next.nodes.find((n) => n.type === "ai_signal");
  if (!signal || !sizer) return next;

  if (model === null) {
    if (!existingAi) return next;
    next.nodes = next.nodes.filter((n) => n.id !== existingAi.id);
    next.edges = next.edges.filter((e) => e.source !== existingAi.id && e.target !== existingAi.id);
    if (!next.edges.some((e) => e.source === signal.id && e.target === sizer.id)) {
      next.edges.push({
        id: `e-${signal.id}-${sizer.id}`,
        source: signal.id,
        source_handle: "out",
        target: sizer.id,
        target_handle: "in",
      });
    }
    sizer.config = { ...sizer.config, signal_node_id: signal.id };
    return next;
  }

  const trimmed = model.trim();
  if (existingAi) {
    existingAi.config = { ...existingAi.config, model: trimmed };
    return next;
  }

  const aiId = "ai_guard";
  const aiNode = {
    id: aiId,
    type: "ai_signal",
    config: {
      source_node_id: signal.id,
      prompt: "추세 강도와 변동성 리스크를 검토해 상승 추세가 명확할 때만 bullish를 반환하세요.",
      model: trimmed,
      min_confidence: "0.65",
      require_upstream_bullish: true,
      backtest_behavior: "pass_through",
    },
    ui_position: {
      x: Math.round((signal.ui_position.x + sizer.ui_position.x) / 2),
      y: signal.ui_position.y,
    },
  };
  const sizerIndex = next.nodes.findIndex((n) => n.id === sizer.id);
  next.nodes.splice(sizerIndex >= 0 ? sizerIndex : next.nodes.length, 0, aiNode);
  next.edges = next.edges.filter((e) => !(e.source === signal.id && e.target === sizer.id));
  next.edges.push(
    {
      id: `e-${signal.id}-${aiId}`,
      source: signal.id,
      source_handle: "out",
      target: aiId,
      target_handle: "in",
    },
    {
      id: `e-${aiId}-${sizer.id}`,
      source: aiId,
      source_handle: "out",
      target: sizer.id,
      target_handle: "in",
    },
  );
  sizer.config = { ...sizer.config, signal_node_id: aiId };
  return next;
}

export function recipeForSymbol(
  symbol: SymbolId,
  policy: ExecutionPolicy = "DRY_RUN",
  fraction = "0.60",
  aiModel: string | null = null,
  displayName?: string,
): WorkflowGraph {
  const known = STOCKS.find(
    (item) => item.exchange === symbol.exchange && item.ticker === symbol.ticker,
  );
  if (known) {
    return recipeFor(known.ticker, policy, fraction, aiModel);
  }
  const source = STRATEGY_PRESETS[0]!.graph;
  const graph = structuredClone(source);
  const slug = symbol.ticker.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "") || "stock";
  graph.id = `${symbol.exchange.toLowerCase()}-${slug}-sma`;
  graph.name = displayName ? `${displayName} 추세 추종` : `${symbol.ticker} 추세 추종`;
  graph.description = `${symbol.exchange}:${symbol.ticker}`;
  graph.execution_policy = policy;
  for (const node of graph.nodes) {
    if (node.type === "ohlcv_data") node.config.symbol = { exchange: symbol.exchange, ticker: symbol.ticker };
    if (node.type === "position_sizer") node.config.equity_fraction = fraction;
    if (node.type === "order_intent") node.config.order_kind = symbol.exchange === "KRX" ? "market" : "limit";
    if (node.type === "condition_filter") delete node.config.rationale;
  }
  return aiModel !== null ? withAiGuard(graph, aiModel) : graph;
}

export function recipeFor(
  ticker?: string,
  policy: ExecutionPolicy = "DRY_RUN",
  fraction = "0.60",
  aiModel: string | null = null,
): WorkflowGraph {
  const stock = STOCKS.find((item) => item.ticker === ticker) ?? STOCKS[0];
  const source = STRATEGY_PRESETS[stock.ticker === "AAPL" ? 1 : 0]!.graph;
  const graph = structuredClone(source);
  graph.execution_policy = policy;
  if (stock.ticker === "MSFT") {
    graph.id = "us-msft-sma-cross";
    graph.name = "마이크로소프트 추세 추종";
    graph.description = "NASDAQ:MSFT";
  }
  for (const node of graph.nodes) {
    if (node.type === "ohlcv_data") node.config.symbol = { exchange: stock.exchange, ticker: stock.ticker };
    if (node.type === "position_sizer") node.config.equity_fraction = fraction;
    if (node.type === "order_intent" && stock.exchange !== "KRX") node.config.order_kind = "limit";
    if (node.type === "condition_filter") delete node.config.rationale;
  }
  return aiModel !== null ? withAiGuard(graph, aiModel) : graph;
}
