import { compactDecimal } from "@/lib/format";
import { STOCKS, type PlainRules } from "@/lib/plain-strategy";
import { SymbolSchema, type SymbolId } from "@/lib/schemas";
import type { PresetCategory } from "@/lib/strategy-library";
import { STRATEGY_PRESETS } from "@/lib/workflow-graph";
import { WorkflowGraphSchema, type ExecutionPolicy, type WorkflowGraph } from "@/lib/workflow-schemas";

export const PACES = [
  { key: "slow", pair: [5, 12], single: [7] },
  { key: "standard", pair: [2, 5], single: [3] },
  { key: "fast", pair: [1, 3], single: [1] },
] as const;

type TechniqueReading = readonly [indicator: string, period: number];

/** One comparison: buys while it is true and sells everything when it is not. */
interface TechniqueRule {
  /** `null` reads the daily close. */
  readonly left: TechniqueReading | null;
  readonly operator: "gt" | "gte" | "lt" | "lte";
  readonly right: TechniqueReading | string;
  readonly lookback: number;
}

interface TechniqueSpec {
  readonly key: string;
  readonly category: PresetCategory;
  readonly labelKo: string;
  readonly labelEn: string;
  readonly hintKo: string;
  readonly hintEn: string;
  /** The periods follow the chosen pace, so any period still counts as this technique. */
  readonly supportsPace: boolean;
  readonly rule: TechniqueRule;
}

export const STRATEGY_TECHNIQUES = [
  {
    key: "sma_cross",
    category: "trend",
    labelKo: "골든크로스 추세 추종 (SMA)",
    labelEn: "Golden Cross Trend (SMA)",
    hintKo: "단기 이동평균이 장기 이동평균보다 높으면 매수, 같거나 낮아지면 전부 매도",
    hintEn: "Buy while the short average is above the long average, sell all when it is not",
    supportsPace: true,
    rule: { left: ["sma", 2], operator: "gt", right: ["sma", 5], lookback: 20 },
  },
  {
    key: "ema_cross",
    category: "trend",
    labelKo: "지수평균 추세 추종 (EMA 12·26)",
    labelEn: "EMA Trend (12/26)",
    hintKo: "최근 가격에 더 무게를 둔 12일 평균이 26일 평균보다 높으면 매수, 같거나 낮아지면 전부 매도",
    hintEn: "Buy while the 12-day EMA is above the 26-day EMA, sell all when it is not",
    supportsPace: false,
    rule: { left: ["ema", 12], operator: "gt", right: ["ema", 26], lookback: 104 },
  },
  {
    key: "price_above_60",
    category: "trend",
    labelKo: "60일선 위에서만 보유",
    labelEn: "Hold Above the 60-Day Line",
    hintKo: "종가가 60일 평균보다 높으면 매수, 60일 평균 이하로 내려오면 전부 매도",
    hintEn: "Buy while the close is above its 60-day average, sell all at or below it",
    supportsPace: false,
    rule: { left: null, operator: "gt", right: ["sma", 60], lookback: 62 },
  },
  {
    key: "macd_momentum",
    category: "trend",
    labelKo: "MACD 추세 전환 (12/26/9)",
    labelEn: "MACD Momentum Shift (12/26/9)",
    hintKo: "MACD 히스토그램이 0보다 크면 매수, 0 이하면 전부 매도",
    hintEn: "Buy while the MACD histogram is above 0, sell all at 0 or below",
    supportsPace: false,
    rule: { left: ["macd_hist", 12], operator: "gt", right: "0", lookback: 60 },
  },
  {
    key: "momentum",
    category: "trend",
    labelKo: "단기 모멘텀 (+1.5%)",
    labelEn: "Short-Term Momentum (+1.5%)",
    hintKo: "단기 수익률이 1.5%를 넘으면 매수, 1.5% 이하면 전부 매도",
    hintEn: "Buy while the short-term return is above 1.5%, sell all at 1.5% or below",
    supportsPace: true,
    rule: { left: ["momentum_pct", 3], operator: "gt", right: "0.015", lookback: 20 },
  },
  {
    key: "momentum_60",
    category: "trend",
    labelKo: "3개월 절대 모멘텀 (60일)",
    labelEn: "3-Month Absolute Momentum (60-Day)",
    hintKo: "최근 60거래일 수익률이 0%보다 높으면 매수, 0% 이하면 전부 매도",
    hintEn: "Buy while the 60-day return is above 0%, sell all at 0% or below",
    supportsPace: false,
    rule: { left: ["momentum_pct", 60], operator: "gt", right: "0", lookback: 62 },
  },
  {
    key: "rsi_trend",
    category: "trend",
    labelKo: "RSI 50 위 상승 추세",
    labelEn: "RSI Above 50 Trend",
    hintKo: "14일 RSI가 50을 넘으면 매수, 50 이하면 전부 매도",
    hintEn: "Buy while the 14-day RSI is above 50, sell all at 50 or below",
    supportsPace: false,
    rule: { left: ["rsi", 14], operator: "gt", right: "50", lookback: 98 },
  },
  {
    key: "rsi_reversion",
    category: "reversion",
    labelKo: "RSI 과매도 저점 매수",
    labelEn: "RSI Oversold Reversion",
    hintKo: "14일 RSI가 35 이하면 매수, 35를 넘어 회복하면 전부 매도",
    hintEn: "Buy while the 14-day RSI is at or below 35, sell all once it recovers above 35",
    supportsPace: false,
    rule: { left: ["rsi", 14], operator: "lte", right: "35", lookback: 40 },
  },
  {
    key: "rsi2_reversion",
    category: "reversion",
    labelKo: "RSI(2) 초단기 과매도",
    labelEn: "RSI(2) Very Short-Term Dip",
    hintKo: "2일 RSI가 10 이하면 매수, 10을 넘으면 전부 매도. 보통 며칠 안에 팔아요",
    hintEn: "Buy while the 2-day RSI is at or below 10, sell all above 10. Usually held for days",
    supportsPace: false,
    rule: { left: ["rsi", 2], operator: "lte", right: "10", lookback: 30 },
  },
  {
    key: "bollinger_reversion",
    category: "reversion",
    labelKo: "볼린저 밴드 하단 반등 (%B)",
    labelEn: "Bollinger Band Lower Bounce (%B)",
    hintKo: "종가가 20일 볼린저 밴드 하단 근처(%B 0.20 이하)면 매수, 0.20을 넘으면 전부 매도",
    hintEn: "Buy near the 20-day lower Bollinger band (%B at or below 0.20), sell all above 0.20",
    supportsPace: false,
    rule: { left: ["bollinger_pct_b", 20], operator: "lte", right: "0.20", lookback: 40 },
  },
  {
    key: "disparity_reversion",
    category: "reversion",
    labelKo: "20일 이격도 과매도 반등 (-5%)",
    labelEn: "SMA Disparity Reversion (-5%)",
    hintKo: "종가가 20일 평균보다 5% 이상 낮으면 매수, 차이가 5% 안으로 줄면 전부 매도",
    hintEn: "Buy while the close is 5% or more below its 20-day average, sell all once the gap is smaller",
    supportsPace: false,
    rule: { left: ["disparity_pct", 20], operator: "lte", right: "-0.05", lookback: 40 },
  },
  {
    key: "turtle_breakout",
    category: "breakout",
    labelKo: "터틀 20일 신고가 돌파 (돈치안)",
    labelEn: "Turtle 20-Day Breakout (Donchian)",
    hintKo: "종가가 직전 20일 최고가를 넘으면 매수, 넘지 못한 날 전부 매도",
    hintEn: "Buy while the close is above the prior 20-day high, sell all when it is not",
    supportsPace: false,
    rule: { left: null, operator: "gt", right: ["donchian_high", 20], lookback: 40 },
  },
  {
    key: "bollinger_ride",
    category: "breakout",
    labelKo: "볼린저 상단 밴드 타기 (%B)",
    labelEn: "Bollinger Upper Band Ride (%B)",
    hintKo: "종가가 20일 볼린저 밴드 상단 근처(%B 0.80 이상)면 매수, 0.80보다 낮아지면 전부 매도",
    hintEn: "Buy near the 20-day upper Bollinger band (%B at or above 0.80), sell all below 0.80",
    supportsPace: false,
    rule: { left: ["bollinger_pct_b", 20], operator: "gte", right: "0.80", lookback: 40 },
  },
  {
    key: "dip_buy",
    category: "dip",
    labelKo: "고점 대비 -7% 눌림목 매수",
    labelEn: "Buy the Dip (-7% Drawdown)",
    hintKo: "최근 20일 고점보다 7% 이상 낮으면 매수, 차이가 7% 안으로 줄면 전부 매도",
    hintEn: "Buy while the close is 7% or more below the 20-day high, sell all once the gap is smaller",
    supportsPace: false,
    rule: { left: ["drawdown_pct", 20], operator: "lte", right: "-0.07", lookback: 40 },
  },
] as const satisfies readonly TechniqueSpec[];

export type StrategyTechniqueKey = (typeof STRATEGY_TECHNIQUES)[number]["key"];

/** The technique whose rule is exactly the one configured. An edited rule is a custom one. */
export function detectTechnique(rules: PlainRules): StrategyTechniqueKey | null {
  const { condition, windows } = rules;
  if (!condition?.holdsWhileTrue || !windows) return null;
  const technique = STRATEGY_TECHNIQUES.find((spec) => {
    const { left, operator, right }: TechniqueRule = spec.rule;
    const readings = [left, right].filter((side): side is TechniqueReading => side !== null && typeof side !== "string");
    return condition.closeOnLeft === (left === null)
      && condition.operator === operator
      && (typeof right === "string"
        ? condition.threshold !== null && compactDecimal(condition.threshold) === compactDecimal(right)
        : condition.threshold === null)
      && windows.indicators.length === readings.length
      && readings.every(([indicator, period], index) => windows.indicators[index]?.indicator === indicator
        && (spec.supportsPace || windows.indicators[index]?.period === period));
  });
  return technique?.key ?? null;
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

  const { left, operator, right, lookback }: TechniqueRule = meta.rule;
  const readings = [left, right].filter((side): side is TechniqueReading => side !== null && typeof side !== "string");
  const readingId = ([indicator, period]: TechniqueReading) => `${indicator}_${period}`;
  const graph = WorkflowGraphSchema.parse({
    schema_version: 1,
    id: baseId,
    name: baseName,
    description: `${symbol.exchange}:${symbol.ticker} · ${meta.hintKo}`,
    execution_policy: policy,
    nodes: [
      { id: "data", type: "ohlcv_data", config: { symbol: { ...symbol }, lookback }, ui_position: { x: 40, y: 120 } },
      ...readings.map((reading, index) => ({
        id: readingId(reading),
        type: "indicator",
        config: { source_node_id: "data", indicator: reading[0], period: reading[1] },
        ui_position: { x: 300, y: 120 + index * 140 },
      })),
      {
        id: "signal",
        type: "condition_filter",
        config: {
          ...(left ? { left_node_id: readingId(left) } : { left_node_id: "data", left_field: "latest_close" }),
          operator,
          ...(typeof right === "string" ? { threshold: right } : { right_node_id: readingId(right), right_field: "value" }),
          emit_direction: "bullish",
          else_direction: "bearish",
        },
        ui_position: { x: 560, y: 120 },
      },
      { id: "sizer", type: "position_sizer", config: { signal_node_id: "signal", sizing_mode: "percent_of_equity", equity_fraction: fraction, exit_on_bearish: true }, ui_position: { x: 820, y: 120 } },
      { id: "intent", type: "order_intent", config: { source_node_id: "sizer", order_kind: orderKind }, ui_position: { x: 1080, y: 120 } },
    ],
    edges: [
      ...readings.flatMap((reading) => [
        { id: `e-data-${readingId(reading)}`, source: "data", target: readingId(reading) },
        { id: `e-${readingId(reading)}-signal`, source: readingId(reading), target: "signal" },
      ]),
      ...(left ? [] : [{ id: "e-data-signal", source: "data", target: "signal" }]),
      { id: "e-signal-sizer", source: "signal", target: "sizer" },
      { id: "e-sizer-intent", source: "sizer", target: "intent" },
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
