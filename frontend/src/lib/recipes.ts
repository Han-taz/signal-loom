import { STOCKS, type PlainRules } from "@/lib/plain-strategy";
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

export function recipeFor(ticker?: string, policy: ExecutionPolicy = "DRY_RUN", fraction = "0.60"): WorkflowGraph {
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
  return graph;
}
