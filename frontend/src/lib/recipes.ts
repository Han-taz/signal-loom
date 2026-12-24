import { STOCKS, type PlainRules } from "@/lib/plain-strategy";
import { SymbolSchema, type SymbolId } from "@/lib/schemas";
import { STRATEGY_PRESETS } from "@/lib/workflow-graph";
import { WorkflowGraphSchema, type ExecutionPolicy, type WorkflowGraph } from "@/lib/workflow-schemas";

export const PACES = [
  { key: "slow", pair: [5, 12], single: [7] },
  { key: "standard", pair: [2, 5], single: [3] },
  { key: "fast", pair: [1, 3], single: [1] },
] as const;

export type StrategyTechniqueKey =
  | "sma_cross"
  | "rsi_reversion"
  | "bollinger_reversion"
  | "macd_momentum"
  | "turtle_breakout"
  | "dip_buy"
  | "disparity_reversion"
  | "momentum";

export interface StrategyTechniqueMeta {
  key: StrategyTechniqueKey;
  labelKo: string;
  labelEn: string;
  hintKo: string;
  hintEn: string;
  supportsPace: boolean;
}

export const STRATEGY_TECHNIQUES: readonly StrategyTechniqueMeta[] = [
  {
    key: "sma_cross",
    labelKo: "골든크로스 추세 추종 (SMA)",
    labelEn: "Golden Cross Trend (SMA)",
    hintKo: "단기 이동평균이 장기 이동평균 위로 올라오면 매수, 내려가면 청산",
    hintEn: "Buy when short SMA rises above long SMA, exit when below",
    supportsPace: true,
  },
  {
    key: "rsi_reversion",
    labelKo: "RSI 과매도 저점 매수",
    labelEn: "RSI Oversold Reversion",
    hintKo: "14일 RSI가 35 이하로 과매도되면 저점 매수, 회복 시 청산",
    hintEn: "Buy oversold dips when RSI(14) <= 35, exit on recovery",
    supportsPace: false,
  },
  {
    key: "bollinger_reversion",
    labelKo: "볼린저 밴드 하단 반등 (%B)",
    labelEn: "Bollinger Band Lower Bounce (%B)",
    hintKo: "주가가 20일 볼린저 밴드 하단(%B ≤ 0.20)에 닿으면 반등 매수",
    hintEn: "Buy near 20-day Bollinger lower band (%B <= 0.20)",
    supportsPace: false,
  },
  {
    key: "macd_momentum",
    labelKo: "MACD 추세 전환 (12/26/9)",
    labelEn: "MACD Momentum Shift (12/26/9)",
    hintKo: "MACD 히스토그램이 0선 위로 양전하면 매수, 음전 시 손절·익절",
    hintEn: "Enter when MACD histogram turns positive, exit when negative",
    supportsPace: false,
  },
  {
    key: "turtle_breakout",
    labelKo: "터틀 20일 신고가 돌파 (돈치안)",
    labelEn: "Turtle 20-Day Breakout (Donchian)",
    hintKo: "종가가 최근 20일 최고가를 돌파하면 추세 탑승 (리처드 데니스 기법)",
    hintEn: "Classic Turtle breakout when close exceeds prior 20-day high",
    supportsPace: false,
  },
  {
    key: "dip_buy",
    labelKo: "고점 대비 -7% 눌림목 매수",
    labelEn: "Buy the Dip (-7% Drawdown)",
    hintKo: "최근 20일 고점 대비 -7% 이하로 조정받으면 저가 분할 매수",
    hintEn: "Buy pullbacks >= 7% below the 20-day rolling peak",
    supportsPace: false,
  },
  {
    key: "disparity_reversion",
    labelKo: "20일 이격도 과매도 반등 (-5%)",
    labelEn: "SMA Disparity Reversion (-5%)",
    hintKo: "20일 평균보다 -5% 이상 벌어지면 과매도 반등을 노려 매수",
    hintEn: "Buy when price drops >= 5% below its 20-day moving average",
    supportsPace: false,
  },
  {
    key: "momentum",
    labelKo: "단기 모멘텀 돌파 (+1.5%)",
    labelEn: "Short-Term Momentum (+1.5%)",
    hintKo: "단기 수익률 모멘텀이 +1.5%를 넘으면 상승세 탑승",
    hintEn: "Ride short-term momentum when return exceeds +1.5%",
    supportsPace: true,
  },
] as const;

export function detectTechnique(rules: PlainRules): StrategyTechniqueKey | null {
  const inds = rules.windows?.indicators;
  if (!inds?.length) return null;
  if (inds.length === 2 && inds[0]?.indicator === "sma" && inds[1]?.indicator === "sma") {
    return "sma_cross";
  }
  switch (inds[0]?.indicator) {
    case "rsi":
      return "rsi_reversion";
    case "bollinger_pct_b":
    case "bollinger_lower":
      return "bollinger_reversion";
    case "macd_hist":
      return "macd_momentum";
    case "donchian_high":
      return "turtle_breakout";
    case "drawdown_pct":
      return "dip_buy";
    case "disparity_pct":
      return "disparity_reversion";
    case "momentum_pct":
      return "momentum";
    default:
      return null;
  }
}

export function currentPace(rules: PlainRules) {
  const technique = detectTechnique(rules);
  if (technique !== "sma_cross" && technique !== "momentum") return null;
  const { windows } = rules;
  if (!windows) return null;
  return PACES.find((pace) => (windows.right ? pace.pair : pace.single)
    .every((period, index) => period === windows.indicators[index]?.period))?.key ?? null;
}

export function buildTechniqueGraph(
  technique: StrategyTechniqueKey,
  symbol: SymbolId,
  policy: ExecutionPolicy = "DRY_RUN",
  fraction = "0.10",
  aiModel: string | null = null,
  displayName?: string,
): WorkflowGraph {
  const orderKind = symbol.exchange === "KRX" ? "market" : "limit";
  const slug = symbol.ticker.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "") || "stock";
  const meta = STRATEGY_TECHNIQUES.find((t) => t.key === technique) ?? STRATEGY_TECHNIQUES[0]!;
  const baseName = displayName ? `${displayName} · ${meta.labelKo}` : `${symbol.ticker} · ${meta.labelKo}`;
  const baseId = `${symbol.exchange.toLowerCase()}-${slug}-${technique.replace(/_/g, "-")}`.slice(0, 64);

  if (technique === "sma_cross") {
    const graph = structuredClone(STRATEGY_PRESETS[0]!.graph);
    graph.id = baseId;
    graph.name = baseName;
    graph.description = `${symbol.exchange}:${symbol.ticker}`;
    graph.execution_policy = policy;
    for (const node of graph.nodes) {
      if (node.type === "ohlcv_data") node.config.symbol = { ...symbol };
      if (node.type === "position_sizer") node.config.equity_fraction = fraction;
      if (node.type === "order_intent") node.config.order_kind = orderKind;
      if (node.type === "condition_filter") delete node.config.rationale;
    }
    return aiModel !== null ? withAiGuard(graph, aiModel) : graph;
  }

  if (technique === "momentum") {
    const graph = structuredClone(STRATEGY_PRESETS[1]!.graph);
    graph.id = baseId;
    graph.name = baseName;
    graph.description = `${symbol.exchange}:${symbol.ticker}`;
    graph.execution_policy = policy;
    for (const node of graph.nodes) {
      if (node.type === "ohlcv_data") node.config.symbol = { ...symbol };
      if (node.type === "position_sizer") node.config.equity_fraction = fraction;
      if (node.type === "order_intent") node.config.order_kind = orderKind;
      if (node.type === "condition_filter") delete node.config.rationale;
    }
    return aiModel !== null ? withAiGuard(graph, aiModel) : graph;
  }

  if (technique === "turtle_breakout") {
    const graph = WorkflowGraphSchema.parse({
      schema_version: 1,
      id: baseId,
      name: baseName,
      description: `${symbol.exchange}:${symbol.ticker} · ${meta.hintKo}`,
      execution_policy: policy,
      nodes: [
        { id: "data", type: "ohlcv_data", config: { symbol: { ...symbol }, lookback: 40 }, ui_position: { x: 40, y: 120 } },
        { id: "dc_high", type: "indicator", config: { source_node_id: "data", indicator: "donchian_high", period: 20 }, ui_position: { x: 300, y: 180 } },
        {
          id: "signal",
          type: "condition_filter",
          config: {
            left_node_id: "data",
            left_field: "latest_close",
            operator: "gt",
            right_node_id: "dc_high",
            right_field: "value",
            emit_direction: "bullish",
            else_direction: "bearish",
          },
          ui_position: { x: 560, y: 120 },
        },
        { id: "sizer", type: "position_sizer", config: { signal_node_id: "signal", sizing_mode: "percent_of_equity", equity_fraction: fraction, exit_on_bearish: true }, ui_position: { x: 820, y: 120 } },
        { id: "intent", type: "order_intent", config: { source_node_id: "sizer", order_kind: orderKind }, ui_position: { x: 1080, y: 120 } },
      ],
      edges: [
        { id: "e-d-dc", source: "data", target: "dc_high" },
        { id: "e-d-sig", source: "data", target: "signal" },
        { id: "e-dc-sig", source: "dc_high", target: "signal" },
        { id: "e-sig-sz", source: "signal", target: "sizer" },
        { id: "e-sz-in", source: "sizer", target: "intent" },
      ],
    });
    return aiModel !== null ? withAiGuard(graph, aiModel) : graph;
  }

  const singleSpecs: Record<
    Exclude<StrategyTechniqueKey, "sma_cross" | "momentum" | "turtle_breakout">,
    { lookback: number; indicator: string; period: number; operator: "gt" | "gte" | "lt" | "lte"; threshold: string }
  > = {
    rsi_reversion: { lookback: 40, indicator: "rsi", period: 14, operator: "lte", threshold: "35" },
    bollinger_reversion: { lookback: 40, indicator: "bollinger_pct_b", period: 20, operator: "lte", threshold: "0.20" },
    macd_momentum: { lookback: 60, indicator: "macd_hist", period: 12, operator: "gt", threshold: "0" },
    dip_buy: { lookback: 40, indicator: "drawdown_pct", period: 20, operator: "lte", threshold: "-0.07" },
    disparity_reversion: { lookback: 40, indicator: "disparity_pct", period: 20, operator: "lte", threshold: "-0.05" },
  };
  const spec = singleSpecs[technique];
  const graph = WorkflowGraphSchema.parse({
    schema_version: 1,
    id: baseId,
    name: baseName,
    description: `${symbol.exchange}:${symbol.ticker} · ${meta.hintKo}`,
    execution_policy: policy,
    nodes: [
      { id: "data", type: "ohlcv_data", config: { symbol: { ...symbol }, lookback: spec.lookback }, ui_position: { x: 40, y: 120 } },
      { id: "ind", type: "indicator", config: { source_node_id: "data", indicator: spec.indicator, period: spec.period }, ui_position: { x: 300, y: 120 } },
      {
        id: "signal",
        type: "condition_filter",
        config: {
          left_node_id: "ind",
          operator: spec.operator,
          threshold: spec.threshold,
          emit_direction: "bullish",
          else_direction: "bearish",
        },
        ui_position: { x: 560, y: 120 },
      },
      { id: "sizer", type: "position_sizer", config: { signal_node_id: "signal", sizing_mode: "percent_of_equity", equity_fraction: fraction, exit_on_bearish: true }, ui_position: { x: 820, y: 120 } },
      { id: "intent", type: "order_intent", config: { source_node_id: "sizer", order_kind: orderKind }, ui_position: { x: 1080, y: 120 } },
    ],
    edges: [
      { id: "e-d-i", source: "data", target: "ind" },
      { id: "e-i-s", source: "ind", target: "signal" },
      { id: "e-s-z", source: "signal", target: "sizer" },
      { id: "e-z-i", source: "sizer", target: "intent" },
    ],
  });
  return aiModel !== null ? withAiGuard(graph, aiModel) : graph;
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
  fraction = "0.10",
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

export interface StudioQuery {
  stock?: string | string[];
  ticker?: string | string[];
  exchange?: string | string[];
  technique?: string | string[];
}

/**
 * Resolves the `/studio` link contract. A bare ticker must be a built-in stock; any other
 * stock needs its exchange. Values it cannot honor set `rejected` so the page can say so
 * instead of presenting the starter recipe as the requested strategy.
 */
export function recipeFromQuery(query: StudioQuery): { graph: WorkflowGraph; rejected: boolean } {
  const ticker = firstParam(query.stock) ?? firstParam(query.ticker);
  const exchange = firstParam(query.exchange);
  const requestedTechnique = firstParam(query.technique);
  const technique = STRATEGY_TECHNIQUES.find(({ key }) => key === requestedTechnique)?.key;

  const known = STOCKS.find((item) => item.ticker === (ticker ?? STOCKS[0].ticker)
    && (exchange === undefined || item.exchange === exchange));
  const custom = ticker && /^[A-Z0-9.-]+$/.test(ticker) ? SymbolSchema.safeParse({ exchange, ticker }) : null;
  const symbol: SymbolId | undefined = known
    ? { exchange: known.exchange, ticker: known.ticker }
    : custom?.data;
  if (!symbol) return { graph: recipeFor(), rejected: true };

  return {
    graph: technique
      ? buildTechniqueGraph(technique, symbol, "DRY_RUN", "0.10", null, known?.ko)
      : recipeForSymbol(symbol),
    rejected: requestedTechnique !== undefined && !technique,
  };
}

function firstParam(value: string | string[] | undefined): string | undefined {
  return (Array.isArray(value) ? value[0] : value) || undefined;
}

export function recipeFor(
  ticker?: string,
  policy: ExecutionPolicy = "DRY_RUN",
  fraction = "0.10",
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
