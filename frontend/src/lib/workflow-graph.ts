import type { Edge, Node } from "@xyflow/react";

import { SymbolSchema } from "@/lib/schemas";

import type {
  ExecutionPolicy,
  NodeCategory,
  OHLCVBar,
  WorkflowGraph,
} from "@/lib/workflow-schemas";
import { WorkflowGraphSchema } from "@/lib/workflow-schemas";

export interface StrategyFlowNodeData extends Record<string, unknown> {
  nodeType: string;
  label: string;
  category: NodeCategory;
  config: Record<string, unknown>;
}

export type StrategyFlowNode = Node<StrategyFlowNodeData, "strategyNode">;
export type StrategyFlowEdge = Edge;

export interface WorkflowMeta {
  id: string;
  name: string;
  description: string;
  execution_policy: ExecutionPolicy;
}

export const NODE_CATEGORY_BY_TYPE: Record<string, NodeCategory> = {
  ohlcv_data: "data",
  indicator: "indicator",
  condition_filter: "signal",
  ai_signal: "signal",
  position_sizer: "sizing",
  order_intent: "execution",
  rebalance_allocator: "rebalance",
};

export function workflowGraphToFlow(graph: WorkflowGraph): {
  nodes: StrategyFlowNode[];
  edges: StrategyFlowEdge[];
} {
  const nodes: StrategyFlowNode[] = graph.nodes.map((spec) => ({
    id: spec.id,
    type: "strategyNode",
    position: {
      x: Math.round(spec.ui_position.x),
      y: Math.round(spec.ui_position.y),
    },
    data: {
      nodeType: spec.type,
      label: spec.id,
      category: NODE_CATEGORY_BY_TYPE[spec.type] ?? "data",
      config: { ...spec.config },
    },
  }));

  const edges: StrategyFlowEdge[] = graph.edges.map((edge) => ({
    id: edge.id,
    source: edge.source,
    sourceHandle: edge.source_handle,
    target: edge.target,
    targetHandle: edge.target_handle,
    animated: true,
  }));

  return { nodes, edges };
}

export function flowToWorkflowGraph(
  meta: WorkflowMeta,
  nodes: readonly StrategyFlowNode[],
  edges: readonly StrategyFlowEdge[],
): WorkflowGraph {
  return WorkflowGraphSchema.parse({
    schema_version: 1,
    id: meta.id.trim(),
    name: meta.name.trim(),
    description: meta.description.trim(),
    execution_policy: meta.execution_policy,
    nodes: nodes.map((n) => ({
      id: n.id,
      type: n.data.nodeType,
      config: n.data.config,
      ui_position: {
        x: Math.round(n.position.x),
        y: Math.round(n.position.y),
      },
    })),
    edges: edges.map((e) => ({
      id: e.id,
      source: e.source,
      source_handle: e.sourceHandle ?? "out",
      target: e.target,
      target_handle: e.targetHandle ?? "in",
    })),
  });
}

export function createDefaultConfigForNodeType(
  nodeType: string,
): Record<string, unknown> {
  switch (nodeType) {
    case "ohlcv_data":
      return {
        symbol: { exchange: "KRX", ticker: "005930" },
        lookback: 30,
      };
    case "indicator":
      return {
        indicator: "sma",
        period: 5,
      };
    case "condition_filter":
      return {
        left_node_id: "fast_sma",
        operator: "gt",
        threshold: "70000",
        emit_direction: "bullish",
        else_direction: "bearish",
      };
    case "ai_signal":
      return {
        source_node_id: "signal",
        prompt: "추세 강도와 하방 리스크를 평가해 상승 추세가 명확할 때만 bullish를 반환하세요.",
        model: "",
        min_confidence: "0.65",
        require_upstream_bullish: true,
        backtest_behavior: "pass_through",
      };
    case "position_sizer":
      return {
        sizing_mode: "percent_of_equity",
        equity_fraction: "0.50",
        exit_on_bearish: true,
      };
    case "order_intent":
      return {
        order_kind: "market",
        limit_offset_bps: "0",
      };
    case "rebalance_allocator":
      return {
        target_weights: { "NASDAQ:AAPL": "0.50", "NASDAQ:MSFT": "0.50" },
        drift_threshold: "0.05",
        order_kind: "market",
      };
    default:
      return {};
  }
}

function buildSampleBars(
  exchange: "KRX" | "NASDAQ",
  ticker: string,
  closes: readonly string[],
  startIsoDay: string,
  spread: bigint,
): OHLCVBar[] {
  const baseMs = Date.parse(`${startIsoDay}T06:00:00Z`);
  return closes.map((rawClose, idx) => {
    const open = closes[idx - 1] ?? rawClose;
    const closeUnits = BigInt(rawClose.replace(".", ""));
    const openUnits = BigInt(open.replace(".", ""));
    const high = (closeUnits > openUnits ? closeUnits : openUnits) + spread;
    const low = (closeUnits < openUnits ? closeUnits : openUnits) - spread;
    const fmt = (units: bigint) => exchange === "KRX" ? String(units)
      : `${units / 100n}.${String(units % 100n).padStart(2, "0")}`;
    const ts = new Date(baseMs + idx * 86_400_000).toISOString();
    return {
      symbol: { exchange, ticker },
      timestamp_utc: ts,
      open,
      high: fmt(high),
      low: fmt(low),
      close: rawClose,
      volume: 120_000 + idx * 2_500,
    };
  });
}

export interface StrategyPreset {
  key: string;
  labelKo: string;
  labelEn: string;
  summaryKo: string;
  summaryEn: string;
  currency: "KRW" | "USD";
  graph: WorkflowGraph;
  sampleBars: OHLCVBar[];
}

const KRX_SAMSUNG_CLOSES = [
  "74000", "73200", "72500", "71800", "71000",
  "70500", "71200", "72600", "74200", "75800",
  "77500", "78900", "80200", "81500", "80800",
  "79200", "77800", "76400", "75000", "74200",
  "74900", "76300", "78100", "79600", "81200",
  "82400", "83100", "82000", "83500", "84800",
];

const US_AAPL_CLOSES = [
  "198.00", "196.50", "195.00", "197.20", "200.50",
  "204.10", "207.80", "211.00", "214.20", "212.50",
  "209.00", "205.40", "202.10", "199.80", "201.50",
  "205.90", "210.40", "215.20", "219.00", "222.80",
  "221.00", "218.50", "216.00", "219.40", "224.00",
];

const US_MSFT_CLOSES = [
  "410.00", "412.50", "416.00", "414.00", "409.50",
  "405.00", "401.20", "398.00", "402.50", "408.00",
  "415.00", "421.50", "428.00", "432.00", "429.00",
  "424.00", "419.50", "422.00", "427.50", "433.00",
  "438.00", "441.50", "445.00", "442.00", "448.00",
];

export const STRATEGY_PRESETS: readonly StrategyPreset[] = [
  {
    key: "krx-sma-crossover",
    labelKo: "삼성전자 SMA 골든크로스 (KRX)",
    labelEn: "Samsung SMA Golden Cross (KRX)",
    summaryKo: "단기 SMA(2)가 장기 SMA(5)를 상향 돌파 시 60% 매수, 하향 이탈 시 청산",
    summaryEn: "Buy 60% equity when SMA(2) > SMA(5), exit when below",
    currency: "KRW",
    graph: WorkflowGraphSchema.parse({
      schema_version: 1,
      id: "krx-samsung-sma-cross",
      name: "삼성전자 SMA 추세 추종",
      description: "KRX:005930 단기 SMA(2) vs 장기 SMA(5) 기반 자동매매 전략",
      execution_policy: "AUTO",
      nodes: [
        {
          id: "data",
          type: "ohlcv_data",
          config: { symbol: { exchange: "KRX", ticker: "005930" }, lookback: 20 },
          ui_position: { x: 40, y: 120 },
        },
        {
          id: "fast_sma",
          type: "indicator",
          config: { source_node_id: "data", indicator: "sma", period: 2 },
          ui_position: { x: 300, y: 40 },
        },
        {
          id: "slow_sma",
          type: "indicator",
          config: { source_node_id: "data", indicator: "sma", period: 5 },
          ui_position: { x: 300, y: 200 },
        },
        {
          id: "signal",
          type: "condition_filter",
          config: {
            left_node_id: "fast_sma",
            operator: "gt",
            right_node_id: "slow_sma",
            emit_direction: "bullish",
            else_direction: "bearish",
            rationale: "SMA(2) vs SMA(5) trend regime",
          },
          ui_position: { x: 560, y: 120 },
        },
        {
          id: "sizer",
          type: "position_sizer",
          config: {
            signal_node_id: "signal",
            sizing_mode: "percent_of_equity",
            equity_fraction: "0.60",
            exit_on_bearish: true,
          },
          ui_position: { x: 820, y: 120 },
        },
        {
          id: "intent",
          type: "order_intent",
          config: { source_node_id: "sizer", order_kind: "market" },
          ui_position: { x: 1080, y: 120 },
        },
      ],
      edges: [
        { id: "e-data-fast", source: "data", target: "fast_sma" },
        { id: "e-data-slow", source: "data", target: "slow_sma" },
        { id: "e-fast-sig", source: "fast_sma", target: "signal" },
        { id: "e-slow-sig", source: "slow_sma", target: "signal" },
        { id: "e-sig-size", source: "signal", target: "sizer" },
        { id: "e-size-int", source: "sizer", target: "intent" },
      ],
    }),
    sampleBars: buildSampleBars("KRX", "005930", KRX_SAMSUNG_CLOSES, "2026-11-01", 600n),
  },
  {
    key: "us-aapl-momentum",
    labelKo: "미국 AAPL 모멘텀 전략 (NASDAQ)",
    labelEn: "US AAPL Momentum (NASDAQ)",
    summaryKo: "3일 수익률 모멘텀이 +1.5% 초과 시 50% 매수, 음전 시 청산",
    summaryEn: "Buy 50% equity when 3-bar momentum > 1.5%, exit otherwise",
    currency: "USD",
    graph: WorkflowGraphSchema.parse({
      schema_version: 1,
      id: "us-aapl-momentum",
      name: "AAPL 3일 모멘텀",
      description: "NASDAQ:AAPL 3봉 모멘텀 돌파 전략",
      execution_policy: "AUTO",
      nodes: [
        {
          id: "data",
          type: "ohlcv_data",
          config: { symbol: { exchange: "NASDAQ", ticker: "AAPL" }, lookback: 20 },
          ui_position: { x: 40, y: 120 },
        },
        {
          id: "mom",
          type: "indicator",
          config: { source_node_id: "data", indicator: "momentum_pct", period: 3 },
          ui_position: { x: 300, y: 120 },
        },
        {
          id: "signal",
          type: "condition_filter",
          config: {
            left_node_id: "mom",
            operator: "gt",
            threshold: "0.015",
            emit_direction: "bullish",
            else_direction: "bearish",
            rationale: "AAPL 3-bar momentum > 1.5%",
          },
          ui_position: { x: 560, y: 120 },
        },
        {
          id: "sizer",
          type: "position_sizer",
          config: {
            signal_node_id: "signal",
            sizing_mode: "percent_of_equity",
            equity_fraction: "0.50",
            exit_on_bearish: true,
          },
          ui_position: { x: 820, y: 120 },
        },
        {
          id: "intent",
          type: "order_intent",
          config: { source_node_id: "sizer", order_kind: "market" },
          ui_position: { x: 1080, y: 120 },
        },
      ],
      edges: [
        { id: "e-d-m", source: "data", target: "mom" },
        { id: "e-m-s", source: "mom", target: "signal" },
        { id: "e-s-z", source: "signal", target: "sizer" },
        { id: "e-z-i", source: "sizer", target: "intent" },
      ],
    }),
    sampleBars: buildSampleBars("NASDAQ", "AAPL", US_AAPL_CLOSES, "2026-11-01", 200n),
  },
  {
    key: "us-rebalance-50-50",
    labelKo: "미국 50:50 포트폴리오 리밸런싱 (AAPL/MSFT)",
    labelEn: "US 50/50 Portfolio Rebalance (AAPL/MSFT)",
    summaryKo: "AAPL 45% + MSFT 45% 목표 비중, 3% 괴리 초과 시 매도 우선 자동 리밸런싱",
    summaryEn: "Target 45% AAPL / 45% MSFT with 3% drift threshold, sell-first rebalancing",
    currency: "USD",
    graph: WorkflowGraphSchema.parse({
      schema_version: 1,
      id: "us-aapl-msft-rebalance",
      name: "AAPL/MSFT 비중 리밸런싱",
      description: "목표 비중 45/45 유지 및 현금 10% 버퍼",
      execution_policy: "AUTO",
      nodes: [
        {
          id: "rebalance",
          type: "rebalance_allocator",
          config: {
            target_weights: {
              "NASDAQ:AAPL": "0.45",
              "NASDAQ:MSFT": "0.45",
            },
            drift_threshold: "0.03",
            order_kind: "market",
          },
          ui_position: { x: 320, y: 120 },
        },
      ],
      edges: [],
    }),
    sampleBars: [
      ...buildSampleBars("NASDAQ", "AAPL", US_AAPL_CLOSES, "2026-11-01", 200n),
      ...buildSampleBars("NASDAQ", "MSFT", US_MSFT_CLOSES, "2026-11-01", 300n),
    ],
  },
  {
    key: "krx-samsung-ai-hybrid",
    labelKo: "삼성전자 AI 리서치 + 추세 하이브리드 (KRX)",
    labelEn: "KRX Samsung AI Research + Trend Hybrid",
    summaryKo: "단기·중기 이평선 상승 시 LiteLLM AI가 확신도 65% 이상으로 승인할 때만 15% 비중 매수 제안",
    summaryEn: "Confirms SMA trend via LiteLLM AI (>=65% confidence) before proposing a 15% position",
    currency: "KRW",
    graph: WorkflowGraphSchema.parse({
      schema_version: 1,
      id: "krx-samsung-ai-hybrid",
      name: "삼성전자 AI 하이브리드",
      description: "이평선 돌파 + AI 확신도 검증 후 승인 대기 주문",
      execution_policy: "APPROVAL_REQUIRED",
      nodes: [
        {
          id: "data",
          type: "ohlcv_data",
          config: { symbol: { exchange: "KRX", ticker: "005930" }, lookback: 30 },
          ui_position: { x: 40, y: 120 },
        },
        {
          id: "fast_sma",
          type: "indicator",
          config: { source_node_id: "data", indicator: "sma", period: 5 },
          ui_position: { x: 280, y: 40 },
        },
        {
          id: "slow_sma",
          type: "indicator",
          config: { source_node_id: "data", indicator: "sma", period: 20 },
          ui_position: { x: 280, y: 200 },
        },
        {
          id: "signal",
          type: "condition_filter",
          config: {
            left_node_id: "fast_sma",
            operator: "gt",
            right_node_id: "slow_sma",
            emit_direction: "bullish",
            else_direction: "bearish",
            rationale: "SMA(5) > SMA(20) trend filter",
          },
          ui_position: { x: 520, y: 120 },
        },
        {
          id: "ai_gate",
          type: "ai_signal",
          config: {
            source_node_id: "signal",
            prompt: "삼성전자 단기 추세와 리스크를 평가해 상승이 뚜렷할 때만 bullish로 승인하세요.",
            model: "",
            min_confidence: "0.65",
            require_upstream_bullish: true,
            backtest_behavior: "pass_through",
          },
          ui_position: { x: 760, y: 120 },
        },
        {
          id: "sizer",
          type: "position_sizer",
          config: {
            signal_node_id: "ai_gate",
            sizing_mode: "percent_of_equity",
            equity_fraction: "0.15",
            exit_on_bearish: true,
          },
          ui_position: { x: 1000, y: 120 },
        },
        {
          id: "intent",
          type: "order_intent",
          config: { source_node_id: "sizer", order_kind: "market" },
          ui_position: { x: 1240, y: 120 },
        },
      ],
      edges: [
        { id: "e-ai-data-fast", source: "data", target: "fast_sma" },
        { id: "e-ai-data-slow", source: "data", target: "slow_sma" },
        { id: "e-ai-fast-sig", source: "fast_sma", target: "signal" },
        { id: "e-ai-slow-sig", source: "slow_sma", target: "signal" },
        { id: "e-ai-sig-gate", source: "signal", target: "ai_gate" },
        { id: "e-ai-gate-size", source: "ai_gate", target: "sizer" },
        { id: "e-ai-size-int", source: "sizer", target: "intent" },
      ],
    }),
    sampleBars: buildSampleBars("KRX", "005930", KRX_SAMSUNG_CLOSES, "2026-11-01", 600n),
  },
];

function indexSamples() {
  const series = new Map<string, { currency: StrategyPreset["currency"]; bars: OHLCVBar[] }>();
  for (const preset of STRATEGY_PRESETS) {
    for (const bar of preset.sampleBars) {
      const key = `${bar.symbol.exchange}:${bar.symbol.ticker}`;
      if (series.has(key)) continue;
      series.set(key, {
        currency: preset.currency,
        bars: preset.sampleBars.filter(({ symbol }) => `${symbol.exchange}:${symbol.ticker}` === key),
      });
    }
  }
  return series;
}

const samples = indexSamples();

export function resolveGraphSymbols(nodes: readonly StrategyFlowNode[]) {
  const byKey = new Map<string, { exchange: "KRX" | "NXT" | "NASDAQ" | "NYSE" | "AMEX"; ticker: string }>();
  for (const { data: { nodeType, config } } of nodes) {
    if (nodeType === "ohlcv_data") {
      const symbol = SymbolSchema.safeParse(config.symbol);
      if (!symbol.success) return null;
      byKey.set(`${symbol.data.exchange}:${symbol.data.ticker}`, symbol.data);
    } else if (nodeType === "rebalance_allocator") {
      const weights = config.target_weights;
      if (!weights || typeof weights !== "object" || !Object.keys(weights).length) return null;
      for (const rawKey of Object.keys(weights)) {
        const [ex, ...rest] = rawKey.split(":");
        const ticker = rest.join(":");
        const parsed = SymbolSchema.safeParse({ exchange: ex, ticker });
        if (!parsed.success) return null;
        byKey.set(`${parsed.data.exchange}:${parsed.data.ticker}`, parsed.data);
      }
    }
  }
  if (!byKey.size) return null;
  let currency: StrategyPreset["currency"] | undefined;
  for (const sym of byKey.values()) {
    const nextCurrency: StrategyPreset["currency"] = sym.exchange === "KRX" || sym.exchange === "NXT" ? "KRW" : "USD";
    if (currency && currency !== nextCurrency) return null;
    currency = nextCurrency;
  }
  return currency ? { symbols: [...byKey.values()], keys: [...byKey.keys()], currency } : null;
}

export function resolveSamples(nodes: readonly StrategyFlowNode[]) {
  const symbols = new Set<string>();
  for (const { data: { nodeType, config } } of nodes) {
    if (nodeType === "ohlcv_data") {
      const symbol = SymbolSchema.safeParse(config.symbol);
      if (!symbol.success) return null;
      symbols.add(`${symbol.data.exchange}:${symbol.data.ticker}`);
    } else if (nodeType === "rebalance_allocator") {
      const weights = config.target_weights;
      if (!weights || typeof weights !== "object" || !Object.keys(weights).length) return null;
      for (const key of Object.keys(weights)) symbols.add(key);
    }
  }
  const bars: OHLCVBar[] = [];
  let currency: StrategyPreset["currency"] | undefined;
  for (const symbol of symbols) {
    const series = samples.get(symbol);
    if (!series || (currency && currency !== series.currency)) return null;
    currency = series.currency;
    bars.push(...series.bars);
  }
  return currency ? { symbols: [...symbols], bars, currency } : null;
}
