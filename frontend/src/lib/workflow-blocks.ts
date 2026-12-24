import type { NodeCategory, NodeInput, NodeTypeDescriptor } from "@/lib/workflow-schemas";

export interface LocalizedText {
  readonly ko: string;
  readonly en: string;
}

/** Everything the editor needs to offer, draw and wire one node type. */
export interface Block {
  readonly type: string;
  readonly category: NodeCategory;
  readonly label: LocalizedText;
  readonly description: LocalizedText;
  readonly keywords: string;
  readonly inputs: readonly NodeInput[];
}

export type BlockCatalog = ReadonlyMap<string, Block>;

export const localized = (text: LocalizedText, ko: boolean) => (ko ? text.ko : text.en);

const SIGNALS = ["condition_filter", "logic_gate", "position_guard", "ai_signal"];

function one(port: string, accepts: string[], required = true): NodeInput {
  return { port, accepts, required, many: false };
}

const BUILTIN: readonly Block[] = [
  {
    type: "ohlcv_data", category: "data",
    label: { ko: "시세 데이터", en: "Price data" },
    description: { ko: "분석할 종목의 가격을 불러와요. 대부분의 전략은 여기서 시작해요.", en: "Loads prices for one stock. Most strategies start here." },
    keywords: "주가 종목 가격 데이터 캔들 봉 ticker symbol candle price",
    inputs: [],
  },
  {
    type: "indicator", category: "indicator",
    label: { ko: "기술 지표", en: "Indicator" },
    description: { ko: "이동평균, RSI, MACD, 볼린저 밴드 같은 지표를 계산해요.", en: "Calculates a moving average, RSI, MACD, Bollinger Bands and more." },
    keywords: "이동평균 이평선 모멘텀 돈치안 낙폭 이격도 변동성 sma ema rsi macd bollinger donchian momentum drawdown atr",
    inputs: [one("source_node_id", ["ohlcv_data"])],
  },
  {
    type: "condition_filter", category: "signal",
    label: { ko: "매매 조건", en: "Condition" },
    description: { ko: "두 값을 비교해 사거나 팔 신호를 만들어요.", en: "Compares two values to make a buy or sell signal." },
    keywords: "비교 신호 돌파 골든크로스 기준값 if compare cross threshold signal",
    inputs: [
      one("left_node_id", ["ohlcv_data", "indicator", "ai_signal"]),
      one("right_node_id", ["ohlcv_data", "indicator", "ai_signal"], false),
    ],
  },
  {
    type: "logic_gate", category: "signal",
    label: { ko: "조건 결합 (AND/OR)", en: "Logic gate (AND/OR)" },
    description: { ko: "여러 신호가 모두 맞거나 하나라도 맞을 때만 통과시켜요.", en: "Passes when all, or any, of several signals agree." },
    keywords: "묶기 combine 그리고 또는 and or 모두 하나라도 결합 필터 logic gate",
    inputs: [{ port: "source_node_ids", accepts: SIGNALS, required: true, many: true }],
  },
  {
    type: "position_guard", category: "signal",
    label: { ko: "손절·익절 가드", en: "Stop-loss / take-profit guard" },
    description: { ko: "보유 종목이 정한 손실이나 이익에 닿으면 매도 신호를 내요.", en: "Signals a sale when a holding hits your loss or profit limit." },
    keywords: "손절 익절 추적 손절매 보호 리스크 stop loss take profit trailing guard risk",
    inputs: [one("source_node_id", SIGNALS)],
  },
  {
    type: "ai_signal", category: "signal",
    label: { ko: "AI 신호 검토", en: "AI review" },
    description: { ko: "AI가 신호를 한 번 더 검토해요. 직접 주문하지는 않아요.", en: "Asks AI to review the signal. It never places orders." },
    keywords: "인공지능 엘엘엠 검토 ai llm model gpt research",
    inputs: [one("source_node_id", ["ohlcv_data", "indicator", ...SIGNALS])],
  },
  {
    type: "position_sizer", category: "sizing",
    label: { ko: "주문 비중", en: "Position size" },
    description: { ko: "신호가 나오면 얼마나 살지 정해요. 분할 매수도 할 수 있어요.", en: "Decides how much to buy, including in steps." },
    keywords: "투자 규모 수량 비중 분할매수 물타기 금액 size quantity tranche fraction",
    inputs: [one("signal_node_id", SIGNALS)],
  },
  {
    type: "order_intent", category: "execution",
    label: { ko: "주문 생성", en: "Order" },
    description: { ko: "시장가나 지정가 주문을 제안해요. 위험 검사를 거친 뒤 실행돼요.", en: "Proposes a market or limit order, which must pass risk checks." },
    keywords: "매수 매도 시장가 지정가 order buy sell market limit",
    inputs: [one("source_node_id", ["position_sizer", "rebalance_allocator"])],
  },
  {
    type: "rebalance_allocator", category: "rebalance",
    label: { ko: "비중 리밸런싱", en: "Portfolio rebalance" },
    description: { ko: "여러 종목을 정한 비중대로 유지해요. 이 블록 하나로 완성돼요.", en: "Keeps several stocks at target weights. Works on its own." },
    keywords: "리밸런싱 자산배분 비중 포트폴리오 allocation weight",
    inputs: [],
  },
  {
    type: "disclosure_replay", category: "execution",
    label: { ko: "공시 재현", en: "Disclosure replay" },
    description: { ko: "공시가 나온 다음 거래일에 사서 정한 기간 뒤 파는 과거 실험용 블록이에요.", en: "Buys the trading day after a filing and sells after a set time. For testing the past." },
    keywords: "공시 따라하기 과거 실험 filing insider backtest",
    inputs: [],
  },
];

export const BUILTIN_BLOCKS: BlockCatalog = new Map(BUILTIN.map((block) => [block.type, block]));

// The gate's primary signal is a choice among its sources, never a separate connection.
const DERIVED_PORTS = new Set(["primary_node_id"]);

/** Server metadata wins where it exists; built-in copy covers older servers and outages. */
export function buildBlockCatalog(descriptors: readonly NodeTypeDescriptor[]): BlockCatalog {
  const merged = new Map(BUILTIN_BLOCKS);
  for (const item of descriptors) {
    const known = BUILTIN_BLOCKS.get(item.type);
    merged.set(item.type, {
      type: item.type,
      category: item.category,
      label: { ko: item.label_ko || known?.label.ko || item.title, en: item.label_en || known?.label.en || item.title },
      description: known?.description ?? { ko: item.description, en: item.description },
      keywords: known?.keywords ?? "",
      inputs: item.inputs?.filter(({ port }) => !DERIVED_PORTS.has(port)) ?? known?.inputs ?? [],
    });
  }
  return merged;
}

export function searchBlocks(blocks: readonly Block[], query: string): Block[] {
  const words = query.trim().toLowerCase().split(/\s+/).filter(Boolean);
  return blocks.filter(({ type, label, description, keywords }) => {
    const text = [type, label.ko, label.en, description.ko, description.en, keywords].join(" ").toLowerCase();
    return words.every((word) => text.includes(word));
  });
}

/** Block types that can directly read the output of `type`. */
export function blocksAfter(blocks: readonly Block[], type: string): Block[] {
  // A rebalance emits its own orders. An order block accepts its output but would do nothing.
  if (type === "rebalance_allocator") return [];
  return blocks.filter(({ inputs }) => inputs.some(({ accepts }) => accepts.includes(type)));
}

/** Starting settings for a new block. Connections are added by the editor, never guessed here. */
export function defaultConfig(type: string): Record<string, unknown> {
  switch (type) {
    case "ohlcv_data":
      return { symbol: { exchange: "KRX", ticker: "005930" }, lookback: 60 };
    case "indicator":
      return { indicator: "sma", period: 20 };
    case "condition_filter":
      return { operator: "gt", emit_direction: "bullish", else_direction: "bearish" };
    case "logic_gate":
      return { source_node_ids: [], operator: "and", bearish_policy: "any" };
    case "position_guard":
      return { stop_loss_pct: "0.05" };
    case "ai_signal":
      return {
        prompt: "추세 강도와 하방 리스크를 평가해 상승 추세가 명확할 때만 bullish를 반환하세요.",
        model: "",
        min_confidence: "0.65",
        require_upstream_bullish: true,
        backtest_behavior: "pass_through",
      };
    case "position_sizer":
      return { sizing_mode: "percent_of_equity", equity_fraction: "0.10", exit_on_bearish: true };
    case "order_intent":
      return { order_kind: "market", limit_offset_bps: "0" };
    case "rebalance_allocator":
      return {
        target_weights: { "NASDAQ:AAPL": "0.50", "NASDAQ:MSFT": "0.50" },
        drift_threshold: "0.05",
        order_kind: "limit",
      };
    case "disclosure_replay":
      return { symbol: { exchange: "KRX", ticker: "005930" }, allocation_weight: "0.10", hold_calendar_days: 90 };
    default:
      return {};
  }
}

/** Output fields a condition can compare, by the type of block that produces them. */
export const COMPARABLE_FIELDS: Readonly<Record<string, readonly string[]>> = {
  ohlcv_data: ["latest_close", "previous_close", "bar_count"],
  indicator: ["value", "previous_value", "latest_close", "previous_close"],
  ai_signal: ["confidence", "latest_close"],
};
