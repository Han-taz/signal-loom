import type { Edge, Node } from "@xyflow/react";

import { sampleBars } from "@/lib/sample-bars";
import { SymbolSchema } from "@/lib/schemas";
import { STRATEGY_LIBRARY, type PresetCategory } from "@/lib/strategy-library";
import { BUILTIN_BLOCKS } from "@/lib/workflow-blocks";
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
      category: BUILTIN_BLOCKS.get(spec.type)?.category ?? "data",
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

export interface StrategyPreset {
  key: string;
  category: PresetCategory;
  labelKo: string;
  labelEn: string;
  summaryKo: string;
  summaryEn: string;
  currency: "KRW" | "USD";
  graph: WorkflowGraph;
  sampleBars: OHLCVBar[];
}

/** The original presets. Their stocks replay on sample prices by default; other stocks use real ones. */
export const STARTER_PRESETS: readonly StrategyPreset[] = [
  {
    key: "krx-sma-crossover",
    category: "trend",
    labelKo: "삼성전자 SMA 골든크로스 (KRX)",
    labelEn: "Samsung SMA Golden Cross (KRX)",
    summaryKo: "2일 평균(SMA 2)이 5일 평균(SMA 5)보다 높은 동안 계좌의 5%까지 보유하고, 같거나 낮아지면 전부 매도",
    summaryEn: "Hold up to 5% of equity while SMA(2) is above SMA(5). Sell all when it is not.",
    currency: "KRW",
    graph: WorkflowGraphSchema.parse({
      schema_version: 1,
      id: "krx-samsung-sma-cross",
      name: "삼성전자 SMA 추세 추종",
      description: "KRX:005930 단기 SMA(2) vs 장기 SMA(5) 기반 추세 추종 전략",
      execution_policy: "APPROVAL_REQUIRED",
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
            equity_fraction: "0.05",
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
    sampleBars: sampleBars("KRX:005930"),
  },
  {
    key: "us-aapl-momentum",
    category: "trend",
    labelKo: "미국 AAPL 모멘텀 전략 (NASDAQ)",
    labelEn: "US AAPL Momentum (NASDAQ)",
    summaryKo: "3일 수익률이 1.5%를 넘으면 계좌의 5%까지 매수, 1.5% 이하면 전부 매도",
    summaryEn: "Buy up to 5% of equity when the 3-day return is above 1.5%. Sell all at 1.5% or below.",
    currency: "USD",
    graph: WorkflowGraphSchema.parse({
      schema_version: 1,
      id: "us-aapl-momentum",
      name: "AAPL 3일 모멘텀",
      description: "NASDAQ:AAPL 3봉 모멘텀 돌파 전략",
      execution_policy: "APPROVAL_REQUIRED",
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
            equity_fraction: "0.05",
            exit_on_bearish: true,
          },
          ui_position: { x: 820, y: 120 },
        },
        {
          id: "intent",
          type: "order_intent",
          config: { source_node_id: "sizer", order_kind: "limit" },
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
    sampleBars: sampleBars("NASDAQ:AAPL"),
  },
  {
    key: "us-rebalance-50-50",
    category: "allocation",
    labelKo: "미국 2종목 균등 분산 축소판 (AAPL·MSFT)",
    labelEn: "US Two-Stock Equal Weight, Scaled Down (AAPL/MSFT)",
    summaryKo: "AAPL과 MSFT를 각 10%씩, 나머지 80%는 현금. 목표에서 2%p 이상 벗어난 종목은 목표 비중으로 조정",
    summaryEn: "10% each in AAPL and MSFT, with 80% cash. Trades a stock back to target when it is 2 points or more off.",
    currency: "USD",
    graph: WorkflowGraphSchema.parse({
      schema_version: 1,
      id: "us-aapl-msft-rebalance",
      name: "AAPL/MSFT 비중 리밸런싱",
      description: "AAPL 10% + MSFT 10% 목표 비중, 나머지 80%는 현금",
      execution_policy: "APPROVAL_REQUIRED",
      nodes: [
        {
          id: "rebalance",
          type: "rebalance_allocator",
          config: {
            target_weights: {
              "NASDAQ:AAPL": "0.10",
              "NASDAQ:MSFT": "0.10",
            },
            drift_threshold: "0.02",
            order_kind: "limit",
          },
          ui_position: { x: 320, y: 120 },
        },
      ],
      edges: [],
    }),
    sampleBars: [
      ...sampleBars("NASDAQ:AAPL"),
      ...sampleBars("NASDAQ:MSFT"),
    ],
  },
  {
    key: "krx-samsung-ai-hybrid",
    category: "filter",
    labelKo: "삼성전자 AI 리서치 + 추세 하이브리드 (KRX)",
    labelEn: "KRX Samsung AI Research + Trend Hybrid",
    summaryKo: "5일 평균이 20일 평균보다 높고 LiteLLM AI가 확신도 65% 이상으로 승인할 때만 계좌의 5%까지 매수 제안, 5일 평균이 20일 평균 이하가 되면 전부 매도",
    summaryEn: "Proposes buying up to 5% of equity only when SMA(5) is above SMA(20) and a LiteLLM AI approves with 65% confidence or more. Sells all when SMA(5) is not above SMA(20).",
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
            equity_fraction: "0.05",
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
    sampleBars: sampleBars("KRX:005930"),
  },
  {
    key: "krx-rsi-oversold",
    category: "reversion",
    labelKo: "RSI(14) 과매도 저점 매수 (삼성전자 · KRX)",
    labelEn: "RSI(14) Oversold Mean Reversion (KRX)",
    summaryKo: "14일 RSI가 35 이하면 계좌의 5%까지 매수, 35를 넘어 회복하면 전부 매도",
    summaryEn: "Buy up to 5% of equity when the 14-day RSI is at or below 35. Sell all once it recovers above 35.",
    currency: "KRW",
    graph: WorkflowGraphSchema.parse({
      schema_version: 1,
      id: "krx-samsung-rsi-oversold",
      name: "삼성전자 RSI 과매도 반등",
      description: "RSI(14) <= 35 역추세 저점 매수 전략",
      execution_policy: "APPROVAL_REQUIRED",
      nodes: [
        { id: "data", type: "ohlcv_data", config: { symbol: { exchange: "KRX", ticker: "005930" }, lookback: 40 }, ui_position: { x: 40, y: 120 } },
        { id: "rsi14", type: "indicator", config: { source_node_id: "data", indicator: "rsi", period: 14 }, ui_position: { x: 300, y: 120 } },
        { id: "signal", type: "condition_filter", config: { left_node_id: "rsi14", operator: "lte", threshold: "35", emit_direction: "bullish", else_direction: "bearish", rationale: "RSI(14) <= 35 oversold" }, ui_position: { x: 560, y: 120 } },
        { id: "sizer", type: "position_sizer", config: { signal_node_id: "signal", sizing_mode: "percent_of_equity", equity_fraction: "0.05", exit_on_bearish: true }, ui_position: { x: 820, y: 120 } },
        { id: "intent", type: "order_intent", config: { source_node_id: "sizer", order_kind: "market" }, ui_position: { x: 1080, y: 120 } },
      ],
      edges: [
        { id: "e-r-1", source: "data", target: "rsi14" },
        { id: "e-r-2", source: "rsi14", target: "signal" },
        { id: "e-r-3", source: "signal", target: "sizer" },
        { id: "e-r-4", source: "sizer", target: "intent" },
      ],
    }),
    sampleBars: sampleBars("KRX:005930"),
  },
  {
    key: "krx-bollinger-reversion",
    category: "reversion",
    labelKo: "볼린저 밴드 하단 반등 (%B · KRX)",
    labelEn: "Bollinger Band Lower Bounce (%B · KRX)",
    summaryKo: "20일 볼린저 밴드 하단 근처(%B 0.20 이하)면 계좌의 5%까지 매수, 0.20을 넘으면 전부 매도",
    summaryEn: "Buy up to 5% of equity when the 20-day Bollinger %B is at or below 0.20. Sell all above 0.20.",
    currency: "KRW",
    graph: WorkflowGraphSchema.parse({
      schema_version: 1,
      id: "krx-samsung-bollinger",
      name: "삼성전자 볼린저 하단 반등",
      description: "20일 볼린저 밴드(2σ) %B 하단 역추세 전략",
      execution_policy: "APPROVAL_REQUIRED",
      nodes: [
        { id: "data", type: "ohlcv_data", config: { symbol: { exchange: "KRX", ticker: "005930" }, lookback: 40 }, ui_position: { x: 40, y: 120 } },
        { id: "bb", type: "indicator", config: { source_node_id: "data", indicator: "bollinger_pct_b", period: 20 }, ui_position: { x: 300, y: 120 } },
        { id: "signal", type: "condition_filter", config: { left_node_id: "bb", operator: "lte", threshold: "0.20", emit_direction: "bullish", else_direction: "bearish", rationale: "Bollinger %B <= 0.20" }, ui_position: { x: 560, y: 120 } },
        { id: "sizer", type: "position_sizer", config: { signal_node_id: "signal", sizing_mode: "percent_of_equity", equity_fraction: "0.05", exit_on_bearish: true }, ui_position: { x: 820, y: 120 } },
        { id: "intent", type: "order_intent", config: { source_node_id: "sizer", order_kind: "market" }, ui_position: { x: 1080, y: 120 } },
      ],
      edges: [
        { id: "e-bb-1", source: "data", target: "bb" },
        { id: "e-bb-2", source: "bb", target: "signal" },
        { id: "e-bb-3", source: "signal", target: "sizer" },
        { id: "e-bb-4", source: "sizer", target: "intent" },
      ],
    }),
    sampleBars: sampleBars("KRX:005930"),
  },
  {
    key: "us-nvda-macd-trend",
    category: "trend",
    labelKo: "엔비디아 MACD 추세 전환 (NASDAQ)",
    labelEn: "NVIDIA MACD Momentum Shift (NASDAQ)",
    summaryKo: "MACD(12/26/9) 히스토그램이 0보다 크면 계좌의 5%까지 매수, 0 이하면 전부 매도",
    summaryEn: "Buy up to 5% of equity in NVDA while the MACD (12/26/9) histogram is above 0. Sell all at 0 or below.",
    currency: "USD",
    graph: WorkflowGraphSchema.parse({
      schema_version: 1,
      id: "us-nvda-macd-trend",
      name: "엔비디아 MACD 추세 전환",
      description: "NASDAQ:NVDA MACD(12/26/9) 히스토그램 돌파 전략",
      execution_policy: "APPROVAL_REQUIRED",
      nodes: [
        { id: "data", type: "ohlcv_data", config: { symbol: { exchange: "NASDAQ", ticker: "NVDA" }, lookback: 60 }, ui_position: { x: 40, y: 120 } },
        { id: "macd", type: "indicator", config: { source_node_id: "data", indicator: "macd_hist", period: 12 }, ui_position: { x: 300, y: 120 } },
        { id: "signal", type: "condition_filter", config: { left_node_id: "macd", operator: "gt", threshold: "0", emit_direction: "bullish", else_direction: "bearish", rationale: "MACD(12/26/9) histogram > 0" }, ui_position: { x: 560, y: 120 } },
        { id: "sizer", type: "position_sizer", config: { signal_node_id: "signal", sizing_mode: "percent_of_equity", equity_fraction: "0.05", exit_on_bearish: true }, ui_position: { x: 820, y: 120 } },
        { id: "intent", type: "order_intent", config: { source_node_id: "sizer", order_kind: "limit" }, ui_position: { x: 1080, y: 120 } },
      ],
      edges: [
        { id: "e-m-1", source: "data", target: "macd" },
        { id: "e-m-2", source: "macd", target: "signal" },
        { id: "e-m-3", source: "signal", target: "sizer" },
        { id: "e-m-4", source: "sizer", target: "intent" },
      ],
    }),
    sampleBars: sampleBars("NASDAQ:NVDA"),
  },
  {
    key: "us-nvda-turtle-breakout",
    category: "breakout",
    labelKo: "엔비디아 터틀 20일 신고가 돌파 (돈치안 · NASDAQ)",
    labelEn: "NVIDIA Turtle 20-Day Breakout (Donchian · NASDAQ)",
    summaryKo: "종가가 직전 20일 최고가를 넘으면 계좌의 5%까지 매수, 다음 확인 때 넘지 못한 상태면 전부 매도",
    summaryEn: "Buy up to 5% of equity when the close is above the prior 20-day high. Sell all as soon as it is not.",
    currency: "USD",
    graph: WorkflowGraphSchema.parse({
      schema_version: 1,
      id: "us-nvda-turtle-breakout",
      name: "엔비디아 터틀 20일 돌파",
      description: "NASDAQ:NVDA 20일 돈치안 채널 상단 돌파 전략",
      execution_policy: "APPROVAL_REQUIRED",
      nodes: [
        { id: "data", type: "ohlcv_data", config: { symbol: { exchange: "NASDAQ", ticker: "NVDA" }, lookback: 40 }, ui_position: { x: 40, y: 120 } },
        { id: "dc_high", type: "indicator", config: { source_node_id: "data", indicator: "donchian_high", period: 20 }, ui_position: { x: 300, y: 180 } },
        { id: "signal", type: "condition_filter", config: { left_node_id: "data", left_field: "latest_close", operator: "gt", right_node_id: "dc_high", right_field: "value", emit_direction: "bullish", else_direction: "bearish", rationale: "Close > 20-day Donchian high" }, ui_position: { x: 560, y: 120 } },
        { id: "sizer", type: "position_sizer", config: { signal_node_id: "signal", sizing_mode: "percent_of_equity", equity_fraction: "0.05", exit_on_bearish: true }, ui_position: { x: 820, y: 120 } },
        { id: "intent", type: "order_intent", config: { source_node_id: "sizer", order_kind: "limit" }, ui_position: { x: 1080, y: 120 } },
      ],
      edges: [
        { id: "e-t-1", source: "data", target: "dc_high" },
        { id: "e-t-2", source: "data", target: "signal" },
        { id: "e-t-3", source: "dc_high", target: "signal" },
        { id: "e-t-4", source: "signal", target: "sizer" },
        { id: "e-t-5", source: "sizer", target: "intent" },
      ],
    }),
    sampleBars: sampleBars("NASDAQ:NVDA"),
  },
  {
    key: "krx-hynix-dip-buy",
    category: "dip",
    labelKo: "SK하이닉스 고점 대비 -7% 눌림목 매수 (KRX)",
    labelEn: "SK Hynix Buy the Dip -7% (KRX)",
    summaryKo: "최근 20일 최고가보다 7% 이상 낮으면 계좌의 5%까지 매수, 자동 매도 없음",
    summaryEn: "Buy up to 5% of equity in SK Hynix when it is at least 7% below its 20-day high. No automatic sale.",
    currency: "KRW",
    graph: WorkflowGraphSchema.parse({
      schema_version: 1,
      id: "krx-hynix-dip-buy",
      name: "SK하이닉스 -7% 눌림목 매수",
      description: "KRX:000660 20일 고점 대비 -7% 눌림목 매수 전략",
      execution_policy: "APPROVAL_REQUIRED",
      nodes: [
        { id: "data", type: "ohlcv_data", config: { symbol: { exchange: "KRX", ticker: "000660" }, lookback: 40 }, ui_position: { x: 40, y: 120 } },
        { id: "dd", type: "indicator", config: { source_node_id: "data", indicator: "drawdown_pct", period: 20 }, ui_position: { x: 300, y: 120 } },
        { id: "signal", type: "condition_filter", config: { left_node_id: "dd", operator: "lte", threshold: "-0.07", emit_direction: "bullish", else_direction: "neutral", rationale: "20-day drawdown <= -7%" }, ui_position: { x: 560, y: 120 } },
        { id: "sizer", type: "position_sizer", config: { signal_node_id: "signal", sizing_mode: "percent_of_equity", equity_fraction: "0.05", exit_on_bearish: false }, ui_position: { x: 820, y: 120 } },
        { id: "intent", type: "order_intent", config: { source_node_id: "sizer", order_kind: "market" }, ui_position: { x: 1080, y: 120 } },
      ],
      edges: [
        { id: "e-dd-1", source: "data", target: "dd" },
        { id: "e-dd-2", source: "dd", target: "signal" },
        { id: "e-dd-3", source: "signal", target: "sizer" },
        { id: "e-dd-4", source: "sizer", target: "intent" },
      ],
    }),
    sampleBars: sampleBars("KRX:000660"),
  },
  {
    key: "us-all-weather",
    category: "allocation",
    labelKo: "올웨더 자산 균등 분산 축소판 (SPY·TLT·GLD·QQQ)",
    labelEn: "All-Weather Assets, Equal Weight, Scaled Down (SPY/TLT/GLD/QQQ)",
    summaryKo: "원래 올웨더 비중이 아닌 균등 비중. SPY, TLT, GLD, QQQ를 각 10%씩, 나머지 60%는 현금. 목표에서 2%p 이상 벗어난 종목은 목표 비중으로 조정",
    summaryEn: "10% each in SPY, TLT, GLD and QQQ (equal weights, not the original All-Weather mix), with 60% cash. Trades a fund back to target when it is 2 points or more off.",
    currency: "USD",
    graph: WorkflowGraphSchema.parse({
      schema_version: 1,
      id: "us-all-weather-rebalance",
      name: "올웨더 자산 균등 분산 축소판",
      description: "SPY·TLT·GLD·QQQ 각 10%, 나머지 60%는 현금",
      execution_policy: "APPROVAL_REQUIRED",
      nodes: [
        {
          id: "rebalance",
          type: "rebalance_allocator",
          config: {
            target_weights: {
              "AMEX:SPY": "0.10",
              "NASDAQ:TLT": "0.10",
              "AMEX:GLD": "0.10",
              "NASDAQ:QQQ": "0.10",
            },
            drift_threshold: "0.02",
            order_kind: "limit",
          },
          ui_position: { x: 320, y: 120 },
        },
      ],
      edges: [],
    }),
    sampleBars: [
      ...sampleBars("AMEX:SPY"),
      ...sampleBars("NASDAQ:TLT"),
      ...sampleBars("AMEX:GLD"),
      ...sampleBars("NASDAQ:QQQ"),
    ],
  },
  {
    key: "us-60-40-classic",
    category: "allocation",
    labelKo: "미국 주식·채권 분산 축소판 (VOO·TLT)",
    labelEn: "US Stocks and Bonds, Scaled Down (VOO/TLT)",
    summaryKo: "S&P500(VOO)과 미국 장기채(TLT)를 각 10%씩, 나머지 80%는 현금. 목표에서 2%p 이상 벗어난 종목은 목표 비중으로 조정",
    summaryEn: "10% each in the S&P 500 (VOO) and long US Treasuries (TLT), with 80% cash. Trades a fund back to target when it is 2 points or more off.",
    currency: "USD",
    graph: WorkflowGraphSchema.parse({
      schema_version: 1,
      id: "us-stock-bond-lite",
      name: "미국 주식·채권 분산 축소판",
      description: "VOO 10% + TLT 10%, 나머지 80%는 현금",
      execution_policy: "APPROVAL_REQUIRED",
      nodes: [
        {
          id: "rebalance",
          type: "rebalance_allocator",
          config: {
            target_weights: { "AMEX:VOO": "0.10", "NASDAQ:TLT": "0.10" },
            drift_threshold: "0.02",
            order_kind: "limit",
          },
          ui_position: { x: 320, y: 120 },
        },
      ],
      edges: [],
    }),
    sampleBars: [
      ...sampleBars("AMEX:VOO"),
      ...sampleBars("NASDAQ:TLT"),
    ],
  },
  {
    key: "us-dividend-growth",
    category: "allocation",
    labelKo: "미국 배당+성장 분산 축소판 (SCHD·QQQ·리얼티인컴)",
    labelEn: "US Dividend + Growth, Scaled Down (SCHD/QQQ/O)",
    summaryKo: "SCHD, QQQ, 리얼티인컴(O)을 각 10%씩, 나머지 70%는 현금. 목표에서 2%p 이상 벗어난 종목은 목표 비중으로 조정",
    summaryEn: "10% each in SCHD (dividend growth), QQQ (tech growth) and O (monthly REIT), with 70% cash. Trades a fund back to target when it is 2 points or more off.",
    currency: "USD",
    graph: WorkflowGraphSchema.parse({
      schema_version: 1,
      id: "us-dividend-growth-blend",
      name: "배당+성장 분산 축소판",
      description: "SCHD·QQQ·O 각 10%, 나머지 70%는 현금",
      execution_policy: "APPROVAL_REQUIRED",
      nodes: [
        {
          id: "rebalance",
          type: "rebalance_allocator",
          config: {
            target_weights: {
              "AMEX:SCHD": "0.10",
              "NASDAQ:QQQ": "0.10",
              "NYSE:O": "0.10",
            },
            drift_threshold: "0.02",
            order_kind: "limit",
          },
          ui_position: { x: 320, y: 120 },
        },
      ],
      edges: [],
    }),
    sampleBars: [
      ...sampleBars("AMEX:SCHD"),
      ...sampleBars("NASDAQ:QQQ"),
      ...sampleBars("NYSE:O"),
    ],
  },
  {
    key: "krx-core-rebalance",
    category: "allocation",
    labelKo: "한국 핵심 분산 축소판 (삼성전자·SK하이닉스·S&P500)",
    labelEn: "Korea Core Blend, Scaled Down (Samsung / SK Hynix / TIGER S&P500)",
    summaryKo: "삼성전자, SK하이닉스, TIGER 미국S&P500을 각 10%씩, 나머지 70%는 현금. 목표에서 2%p 이상 벗어난 종목은 목표 비중으로 조정",
    summaryEn: "10% each in Samsung Electronics, SK Hynix and TIGER US S&P500, with 70% cash. Trades a holding back to target when it is 2 points or more off.",
    currency: "KRW",
    graph: WorkflowGraphSchema.parse({
      schema_version: 1,
      id: "krx-core-rebalance",
      name: "한국 핵심 분산 축소판",
      description: "삼성전자·SK하이닉스·TIGER 미국S&P500 각 10%, 나머지 70%는 현금",
      execution_policy: "APPROVAL_REQUIRED",
      nodes: [
        {
          id: "rebalance",
          type: "rebalance_allocator",
          config: {
            target_weights: {
              "KRX:005930": "0.10",
              "KRX:000660": "0.10",
              "KRX:360750": "0.10",
            },
            drift_threshold: "0.02",
            order_kind: "market",
          },
          ui_position: { x: 320, y: 120 },
        },
      ],
      edges: [],
    }),
    sampleBars: [
      ...sampleBars("KRX:005930"),
      ...sampleBars("KRX:000660"),
      ...sampleBars("KRX:360750"),
    ],
  },
];

export const STRATEGY_PRESETS: readonly StrategyPreset[] = [...STARTER_PRESETS, ...STRATEGY_LIBRARY];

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

const starterSymbols = new Set(STARTER_PRESETS.flatMap(({ sampleBars: bars }) =>
  bars.map(({ symbol }) => `${symbol.exchange}:${symbol.ticker}`)));

/** Whether every stock is one the starters ship samples for. */
export function usesStarterSamples(nodes: readonly StrategyFlowNode[]): boolean {
  return resolveSamples(nodes)?.symbols.every((symbol) => starterSymbols.has(symbol)) ?? false;
}

/** The API serves at most this many daily bars. */
const MAX_DAILY_BARS = 365;

/** Real daily bars to replay: enough history for the longest rule to become ready, plus days to trade. */
export function replayDays(nodes: readonly StrategyFlowNode[]): number {
  const lookbacks = nodes.map(({ data: { config } }) => typeof config.lookback === "number" ? config.lookback : 0);
  return Math.min(MAX_DAILY_BARS, Math.max(120, ...lookbacks.map((bars) => bars + 60)));
}

/** The shipped preset whose blocks and settings are exactly those of `graph`. */
export function matchingPreset(graph: WorkflowGraph): StrategyPreset | undefined {
  const rules = ({ nodes }: WorkflowGraph) => JSON.stringify(nodes.map(({ id, type, config }) => [id, type, config]));
  const wanted = rules(graph);
  return STRATEGY_PRESETS.find((preset) => rules(preset.graph) === wanted);
}
