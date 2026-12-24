/**
 * Ready-made strategies beyond the original starters in workflow-graph.ts.
 *
 * Sizes fit the default risk limits on a 10,000,000 KRW / 10,000 USD account: 20% per symbol
 * and 1,000,000 KRW / 1,000 USD per order. The per-order limit also applies when selling, so
 * signal strategies buy 5%, which leaves room for a position to double before its exit.
 */
import { sampleBars, type SampleSymbol } from "@/lib/sample-bars";
import type { StrategyPreset } from "@/lib/workflow-graph";
import { WorkflowGraphSchema, type WorkflowGraph } from "@/lib/workflow-schemas";

export const PRESET_CATEGORIES = [
  { key: "trend", ko: "추세 추종", en: "Trend following" },
  { key: "reversion", ko: "과매도 반등", en: "Mean reversion" },
  { key: "breakout", ko: "신고가 돌파", en: "Breakout" },
  { key: "dip", ko: "눌림목·저점 매수", en: "Dip buying" },
  { key: "volatility", ko: "변동성", en: "Volatility" },
  { key: "filter", ko: "필터 결합", en: "Filtered entries" },
  { key: "guard", ko: "손절·익절", en: "Stop-loss and take-profit" },
  { key: "allocation", ko: "자산배분", en: "Asset allocation" },
] as const;
export type PresetCategory = (typeof PRESET_CATEGORIES)[number]["key"];

type IndicatorKind =
  | "sma" | "ema" | "rsi" | "momentum_pct" | "bollinger_upper" | "bollinger_lower" | "bollinger_pct_b"
  | "macd_hist" | "donchian_high" | "donchian_low" | "drawdown_pct" | "disparity_pct" | "atr_pct";
type Operator = "gt" | "gte" | "lt" | "lte" | "crosses_above" | "crosses_below";

/** A daily close or an indicator, of the traded stock unless `of` names another one. */
interface Reading {
  readonly kind: "close" | IndicatorKind;
  readonly period: number;
  readonly of?: SampleSymbol;
}
type Rule = readonly [left: Reading, operator: Operator, right: Reading | string];

const close = (of?: SampleSymbol): Reading => ({ kind: "close", period: 1, of });
const ind = (kind: IndicatorKind, period: number, of?: SampleSymbol): Reading => ({ kind, period, of });

interface SignalRules {
  readonly symbol: SampleSymbol;
  /** Buys when these and every `hold` rule are true. Turning false does not sell. */
  readonly enter?: readonly Rule[];
  /** Needed to buy, and sells as soon as one turns false. */
  readonly hold?: readonly Rule[];
  /** Sells as soon as one is true. */
  readonly exit?: readonly Rule[];
  readonly guard?: { stop_loss_pct?: string; take_profit_pct?: string; trailing_stop_pct?: string };
  readonly sizing?: Record<string, string>;
}

/** Recursive averages need several periods of history before their starting point stops mattering. */
function lookbackFor({ kind, period }: Reading): number {
  switch (kind) {
    case "ema": return period * 4;
    case "rsi": return Math.max(30, period * 7);
    case "macd_hist": return period * 10;
    default: return period + 2;
  }
}

function signalGraph(id: string, name: string, description: string, rules: SignalRules): WorkflowGraph {
  const nodes: { id: string; type: string; config: Record<string, unknown>; ui_position: { x: number; y: number } }[] = [];
  const edges = new Map<string, { id: string; source: string; target: string }>();
  const heights = new Map<number, number>();
  const add = (nodeId: string, type: string, config: Record<string, unknown>, column: number) => {
    if (nodes.some((node) => node.id === nodeId)) return nodeId;
    const row = heights.get(column) ?? 0;
    heights.set(column, row + 1);
    nodes.push({ id: nodeId, type, config, ui_position: { x: 40 + column * 260, y: 40 + row * 140 } });
    return nodeId;
  };
  const link = (source: string, target: string) => {
    const edgeId = `e-${source}-${target}`;
    edges.set(edgeId, { id: edgeId, source, target });
  };

  const { enter = [], hold = [], exit = [] } = rules;
  const conditions = [
    ...enter.map((rule) => ({ role: "enter", rule, pass: "bullish", fail: "neutral" })),
    ...hold.map((rule) => ({ role: "hold", rule, pass: "bullish", fail: "bearish" })),
    ...exit.map((rule) => ({ role: "exit", rule, pass: "bearish", fail: "bullish" })),
  ];
  const readings = conditions.flatMap(({ rule: [left, , right] }) => typeof right === "string" ? [left] : [left, right]);
  const lookback = Math.max(...readings.map(lookbackFor));
  const isTraded = ({ of }: Reading) => of === undefined || of === rules.symbol;

  const read = (reading: Reading): string => {
    const prefix = isTraded(reading) ? "" : "market_";
    const [exchange, ticker] = (reading.of ?? rules.symbol).split(":");
    const data = add(`${prefix}data`, "ohlcv_data", { symbol: { exchange, ticker }, lookback }, 0);
    if (reading.kind === "close") return data;
    const indicator = add(`${prefix}${reading.kind}_${reading.period}`, "indicator",
      { source_node_id: data, indicator: reading.kind, period: reading.period }, 1);
    link(data, indicator);
    return indicator;
  };
  const field = ({ kind }: Reading) => kind === "close" ? "latest_close" : "value";

  const signals = conditions.map(({ role, rule: [left, operator, right], pass, fail }, index) => {
    const nth = conditions.slice(0, index).filter((other) => other.role === role).length;
    const target = nth ? `${role}_${nth + 1}` : role;
    const leftId = read(left);
    const rightId = typeof right === "string" ? null : read(right);
    add(target, "condition_filter", {
      left_node_id: leftId,
      left_field: field(left),
      operator,
      ...(typeof right === "string" ? { threshold: right } : { right_node_id: rightId, right_field: field(right) }),
      emit_direction: pass,
      else_direction: fail,
    }, 2);
    link(leftId, target);
    if (rightId) link(rightId, target);
    return target;
  });

  let last = signals[0]!;
  let column = 3;
  if (signals.length > 1) {
    const gate = add("gate", "logic_gate", {
      source_node_ids: signals, primary_node_id: last, operator: "and", bearish_policy: "any",
    }, column++);
    for (const signal of signals) link(signal, gate);
    last = gate;
  }
  if (rules.guard) {
    const guard = add("guard", "position_guard", { source_node_id: last, ...rules.guard }, column++);
    link(last, guard);
    last = guard;
  }
  add("sizer", "position_sizer", {
    signal_node_id: last,
    ...(rules.sizing ?? { sizing_mode: "percent_of_equity", equity_fraction: "0.05" }),
    exit_on_bearish: true,
  }, column++);
  link(last, "sizer");
  // US market orders are not supported.
  add("intent", "order_intent", {
    source_node_id: "sizer", order_kind: rules.symbol.startsWith("KRX:") ? "market" : "limit",
  }, column);
  link("sizer", "intent");

  return WorkflowGraphSchema.parse({
    schema_version: 1, id, name, description, execution_policy: "APPROVAL_REQUIRED", nodes, edges: [...edges.values()],
  });
}

function allocationGraph(id: string, name: string, description: string, weights: Record<SampleSymbol, string>, drift: string) {
  return WorkflowGraphSchema.parse({
    schema_version: 1, id, name, description, execution_policy: "APPROVAL_REQUIRED",
    nodes: [{
      id: "rebalance",
      type: "rebalance_allocator",
      config: {
        target_weights: weights, drift_threshold: drift,
        order_kind: Object.keys(weights)[0]!.startsWith("KRX:") ? "market" : "limit",
      },
      ui_position: { x: 320, y: 120 },
    }],
    edges: [],
  });
}

type Text = readonly [label: string, summary: string];

function describe(key: string, category: PresetCategory, ko: Text, en: Text, symbols: readonly SampleSymbol[], graph: WorkflowGraph): StrategyPreset {
  return {
    key, category, labelKo: ko[0], labelEn: en[0], summaryKo: ko[1], summaryEn: en[1],
    currency: symbols[0]!.startsWith("KRX:") ? "KRW" : "USD",
    graph,
    sampleBars: symbols.flatMap(sampleBars),
  };
}

function signal(key: string, category: PresetCategory, ko: Text, en: Text, rules: SignalRules): StrategyPreset {
  const readings = [...rules.enter ?? [], ...rules.hold ?? [], ...rules.exit ?? []].flatMap(([left, , right]) => [left, right]);
  const others = readings.flatMap((item) => typeof item === "object" && item.of ? [item.of] : []);
  return describe(key, category, ko, en, [...new Set([rules.symbol, ...others])], signalGraph(key, ko[0], ko[1], rules));
}

function allocation(key: string, ko: Text, en: Text, weights: Record<SampleSymbol, string>, drift = "0.02"): StrategyPreset {
  return describe(key, "allocation", ko, en, Object.keys(weights) as SampleSymbol[], allocationGraph(key, ko[0], ko[1], weights, drift));
}

/** Both track the S&P 500. One SPY share costs more than 5% of a 10,000 USD account, so SPYM is the one bought. */
const SPY = "AMEX:SPY";
const SPYM = "AMEX:SPYM";
const KODEX200 = "KRX:069500";

export const STRATEGY_LIBRARY: readonly StrategyPreset[] = [
  signal("us-sp500-golden-cross-50-200", "trend",
    ["S&P500 50·200일 골든크로스 (SPYM)", "SPYM 50일 평균이 200일 평균보다 높은 동안 계좌의 5%까지 보유하고, 같거나 낮아지면(데드크로스) 전부 매도"],
    ["S&P 500 50/200-Day Golden Cross (SPYM)", "Hold up to 5% of equity in SPYM while its 50-day average is above its 200-day average. Sell all on the death cross."],
    { symbol: SPYM, hold: [[ind("sma", 50), "gt", ind("sma", 200)]] }),
  signal("us-nasdaq-200-day-line", "trend",
    ["나스닥100 200일선 추세 (QQQM)", "QQQM 종가가 200일 평균보다 높은 동안 계좌의 5%까지 보유하고, 200일선 이하로 내려오면 전부 매도"],
    ["Nasdaq 100 200-Day Line (QQQM)", "Hold up to 5% of equity in QQQM while it closes above its 200-day average. Sell all at or below it."],
    { symbol: "NASDAQ:QQQM", hold: [[close(), "gt", ind("sma", 200)]] }),
  signal("us-googl-ema-12-26", "trend",
    ["구글 EMA 12·26 추세", "GOOGL 12일 지수평균이 26일 지수평균보다 높은 동안 계좌의 5%까지 보유하고, 같거나 낮아지면 전부 매도"],
    ["Alphabet EMA 12/26 Trend", "Hold up to 5% of equity in GOOGL while the 12-day EMA is above the 26-day EMA. Sell all when it is not."],
    { symbol: "NASDAQ:GOOGL", hold: [[ind("ema", 12), "gt", ind("ema", 26)]] }),
  signal("krx-hyundai-aligned-averages", "trend",
    ["현대차 이동평균 정배열 (5·20·60일)", "5일 평균 > 20일 평균 > 60일 평균인 동안 계좌의 5%까지 보유하고, 정배열이 하나라도 깨지면 전부 매도"],
    ["Hyundai Motor Aligned Averages (5/20/60)", "Hold up to 5% of equity while the 5-day average is above the 20-day and the 20-day is above the 60-day. Sell all when either breaks."],
    { symbol: "KRX:005380", hold: [[ind("sma", 5), "gt", ind("sma", 20)], [ind("sma", 20), "gt", ind("sma", 60)]] }),
  signal("krx-sp500-12-month-momentum", "trend",
    ["S&P500 12개월 절대 모멘텀 (TIGER 미국S&P500)", "최근 252거래일(약 12개월) 수익률이 0%보다 높은 동안 계좌의 5%까지 보유하고, 0% 이하가 되면 전부 매도"],
    ["S&P 500 12-Month Absolute Momentum (TIGER US S&P500)", "Hold up to 5% of equity while the 252-day (about 12-month) return is above 0%. Sell all at 0% or below."],
    { symbol: "KRX:360750", hold: [[ind("momentum_pct", 252), "gt", "0"]] }),
  signal("us-amzn-macd-200-day", "trend",
    ["아마존 MACD 상향 전환 + 200일선", "종가가 200일 평균 위일 때 MACD(12/26/9) 히스토그램이 0 위로 올라서면 계좌의 5%까지 매수, 0 아래로 내려가면 전부 매도"],
    ["Amazon MACD Turn Above 200-Day Line", "Buy up to 5% of equity when the MACD (12/26/9) histogram crosses above 0 with the close above the 200-day average. Sell all when it is below 0."],
    { symbol: "NASDAQ:AMZN", enter: [[ind("macd_hist", 12), "crosses_above", "0"], [close(), "gt", ind("sma", 200)]], exit: [[ind("macd_hist", 12), "lt", "0"]] }),

  signal("us-sp500-connors-rsi2", "reversion",
    ["코너스 RSI(2) 단기 반등 (SPYM)", "종가가 200일 평균 위이고 2일 RSI가 10 이하면 계좌의 5%까지 매수, 종가가 5일 평균 위로 오르면 전부 매도"],
    ["Connors RSI(2) Pullback (SPYM)", "Buy up to 5% of equity when the 2-day RSI is at or below 10 and the close is above the 200-day average. Sell all when the close is above the 5-day average."],
    { symbol: SPYM, enter: [[ind("rsi", 2), "lte", "10"], [close(), "gt", ind("sma", 200)]], exit: [[close(), "gt", ind("sma", 5)]] }),
  signal("krx-naver-rsi-30-70", "reversion",
    ["네이버 RSI 30·70", "14일 RSI가 30 위로 다시 올라서는 날 계좌의 5%까지 매수, RSI가 70 이상이면 전부 매도. 손절은 없음"],
    ["Naver RSI 30/70", "Buy up to 5% of equity on the day the 14-day RSI crosses back above 30. Sell all when it reaches 70. No stop-loss."],
    { symbol: "KRX:035420", enter: [[ind("rsi", 14), "crosses_above", "30"]], exit: [[ind("rsi", 14), "gte", "70"]] }),
  signal("krx-kb-bollinger-to-middle", "reversion",
    ["KB금융 볼린저 하단 → 중심선", "종가가 20일 볼린저 하단(2σ)보다 낮으면 계좌의 5%까지 매수, 중심선인 20일 평균 이상으로 돌아오면 전부 매도"],
    ["KB Financial Bollinger Low to Middle", "Buy up to 5% of equity when the close is below the 20-day lower Bollinger band (2σ). Sell all when it is back at or above the 20-day average."],
    { symbol: "KRX:105560", enter: [[close(), "lt", ind("bollinger_lower", 20)]], exit: [[close(), "gte", ind("sma", 20)]] }),
  signal("krx-celltrion-disparity", "reversion",
    ["셀트리온 이격도 과매도", "종가가 20일 평균보다 8% 이상 낮으면 계좌의 5%까지 매수, 20일 평균(0%) 이상으로 회복하면 전부 매도"],
    ["Celltrion Oversold vs 20-Day Average", "Buy up to 5% of equity when the close is at least 8% below its 20-day average. Sell all once the gap is back to 0% or higher."],
    { symbol: "KRX:068270", enter: [[ind("disparity_pct", 20), "lte", "-0.08"]], exit: [[ind("disparity_pct", 20), "gte", "0"]] }),
  signal("us-dis-rsi-bollinger", "reversion",
    ["디즈니 RSI + 볼린저 이중 과매도", "14일 RSI가 30 이하이면서 20일 볼린저 %B도 0 이하일 때만 계좌의 5%까지 매수, RSI가 50 이상이면 전부 매도"],
    ["Disney RSI + Bollinger Double Oversold", "Buy up to 5% of equity only when the 14-day RSI is at or below 30 and the 20-day Bollinger %B is at or below 0. Sell all when RSI reaches 50."],
    { symbol: "NYSE:DIS", enter: [[ind("rsi", 14), "lte", "30"], [ind("bollinger_pct_b", 20), "lte", "0"]], exit: [[ind("rsi", 14), "gte", "50"]] }),

  signal("krx-nasdaq-turtle-55-20", "breakout",
    ["터틀 시스템 2 (TIGER 미국나스닥100)", "종가가 직전 55일 최고가를 넘으면 계좌의 5%까지 매수, 직전 20일 최저가보다 낮아지면 전부 매도"],
    ["Turtle System 2 (TIGER US Nasdaq 100)", "Buy up to 5% of equity when the close exceeds the prior 55-day high. Sell all when it falls below the prior 20-day low."],
    { symbol: "KRX:133690", enter: [[close(), "gt", ind("donchian_high", 55)]], exit: [[close(), "lt", ind("donchian_low", 20)]] }),
  signal("krx-semiconductor-52-week-high", "breakout",
    ["미국 반도체 52주 신고가 (TIGER 필라델피아반도체)", "종가가 직전 252일(52주) 최고가를 넘으면 계좌의 5%까지 매수, 매수 후 고점에서 10% 이상 내려오면 전부 매도"],
    ["US Semiconductors 52-Week High (TIGER PHLX)", "Buy up to 5% of equity when the close exceeds the prior 252-day (52-week) high. Sell all after a 10% fall from the highest price since buying."],
    { symbol: "KRX:381180", enter: [[close(), "gt", ind("donchian_high", 252)]], guard: { trailing_stop_pct: "0.10" } }),

  signal("us-nflx-20-day-pullback", "dip",
    ["넷플릭스 상승 추세 눌림목", "종가가 60일 평균 위이면서 20일 평균보다 2% 이상 낮으면 계좌의 5%까지 매수, 20일 평균보다 5% 이상 높아지거나 60일 평균 아래로 내려가면 전부 매도"],
    ["Netflix Pullback in an Uptrend", "Buy up to 5% of equity when the close is above the 60-day average but at least 2% below the 20-day. Sell all at 5% above the 20-day average, or below the 60-day."],
    { symbol: "NASDAQ:NFLX", enter: [[ind("disparity_pct", 20), "lte", "-0.02"], [close(), "gt", ind("sma", 60)]], exit: [[ind("disparity_pct", 20), "gte", "0.05"], [close(), "lt", ind("sma", 60)]] }),
  signal("krx-kospi200-split-buy", "dip",
    ["코스피200 분할 매수 (KODEX 200)", "60일 고점보다 10% 이상 낮으면 계좌의 2%씩 매수하고, 평균 단가보다 5% 이상 더 내릴 때마다 추가해 최대 6%까지 보유. 평균 단가보다 10% 오르면 전부 매도"],
    ["KOSPI 200 Split Buying (KODEX 200)", "At 10% or more below the 60-day high, buy 2% of equity. Add 2% each time the price is another 5% below average cost, up to 6%. Sell all at 10% above average cost."],
    { symbol: KODEX200, enter: [[ind("drawdown_pct", 60), "lte", "-0.10"]], guard: { take_profit_pct: "0.10" },
      sizing: { sizing_mode: "tranche_of_equity", tranche_fraction: "0.02", max_equity_fraction: "0.06", min_drop_from_avg_cost_pct: "0.05" } }),
  signal("us-nasdaq-bear-market-buy", "dip",
    ["나스닥100 약세장 매수 (QQQM -20%)", "QQQM가 252일(52주) 고점보다 20% 이상 낮으면 계좌의 5%까지 매수, 고점과의 차이가 5% 이내로 줄면 전부 매도. 손절은 없음"],
    ["Nasdaq 100 Bear-Market Buy (QQQM -20%)", "Buy up to 5% of equity when QQQM is at least 20% below its 252-day (52-week) high. Sell all once it is within 5% of that high. No stop-loss."],
    { symbol: "NASDAQ:QQQM", enter: [[ind("drawdown_pct", 252), "lte", "-0.20"]], exit: [[ind("drawdown_pct", 252), "gte", "-0.05"]] }),
  signal("us-intc-5-day-plunge", "dip",
    ["인텔 5일 급락 반등", "5일 수익률이 -10% 아래로 막 내려간 날 계좌의 5%까지 매수, 평균 단가보다 7% 오르거나 7% 내리면 전부 매도"],
    ["Intel 5-Day Plunge Rebound", "Buy up to 5% of equity on the day the 5-day return crosses below -10%. Sell all at 7% above or 7% below average cost."],
    { symbol: "NASDAQ:INTC", enter: [[ind("momentum_pct", 5), "crosses_below", "-0.10"]], guard: { stop_loss_pct: "0.07", take_profit_pct: "0.07" } }),

  signal("us-sp500-calm-market", "volatility",
    ["변동성 낮을 때만 S&P500 (SPYM)", "20일 평균 변동폭(ATR)이 주가의 1.5% 이하면 계좌의 5%까지 매수, 2% 이상으로 커지면 전부 매도"],
    ["S&P 500 Only in Calm Markets (SPYM)", "Buy up to 5% of equity when the 20-day average true range is 1.5% of price or less. Sell all when it reaches 2%."],
    { symbol: SPYM, enter: [[ind("atr_pct", 20), "lte", "0.015"]], exit: [[ind("atr_pct", 20), "gte", "0.02"]] }),
  signal("krx-kia-squeeze-breakout", "volatility",
    ["기아 변동성 수축 후 돌파", "10일 평균 변동폭(ATR)이 60일보다 작을 때 종가가 20일 볼린저 상단을 넘으면 계좌의 5%까지 매수, 종가가 20일 평균보다 낮아지면 전부 매도"],
    ["Kia Volatility Squeeze Breakout", "Buy up to 5% of equity when the close is above the 20-day upper Bollinger band while the 10-day ATR is below the 60-day ATR. Sell all below the 20-day average."],
    { symbol: "KRX:000270", enter: [[close(), "gt", ind("bollinger_upper", 20)], [ind("atr_pct", 10), "lt", ind("atr_pct", 60)]], exit: [[close(), "lt", ind("sma", 20)]] }),
  signal("us-avgo-volatility-expansion", "volatility",
    ["브로드컴 변동성 확장 돌파", "5일 평균 변동폭(ATR)이 20일보다 클 때 종가가 직전 20일 최고가를 넘으면 계좌의 5%까지 매수, 종가가 20일 평균보다 낮아지면 전부 매도"],
    ["Broadcom Volatility Expansion Breakout", "Buy up to 5% of equity when the close exceeds the prior 20-day high while the 5-day ATR is above the 20-day ATR. Sell all below the 20-day average."],
    { symbol: "NASDAQ:AVGO", enter: [[close(), "gt", ind("donchian_high", 20)], [ind("atr_pct", 5), "gt", ind("atr_pct", 20)]], exit: [[close(), "lt", ind("sma", 20)]] }),

  signal("us-nvda-breakout-spy-filter", "filter",
    ["엔비디아 돌파 + S&P500 200일선", "SPY가 200일 평균 위일 때만 NVDA가 직전 20일 최고가를 넘으면 계좌의 5%까지 매수, 직전 10일 최저가보다 낮아지거나 SPY가 200일선 이하가 되면 전부 매도"],
    ["NVIDIA Breakout with S&P 500 Filter", "Buy up to 5% of equity when NVDA closes above its prior 20-day high and SPY is above its 200-day average. Sell all below the prior 10-day low, or when SPY is not above its line."],
    { symbol: "NASDAQ:NVDA", enter: [[close(), "gt", ind("donchian_high", 20)]], hold: [[close(SPY), "gt", ind("sma", 200, SPY)]], exit: [[close(), "lt", ind("donchian_low", 10)]] }),
  signal("krx-doosan-cross-kospi-filter", "filter",
    ["두산에너빌리티 골든크로스 + 코스피200 60일선", "KODEX 200이 60일 평균 위일 때 5일 평균이 20일 평균 위로 올라서면 계좌의 5%까지 매수, 5일 평균이 20일 평균보다 낮아지거나 KODEX 200이 60일선 이하가 되면 전부 매도"],
    ["Doosan Enerbility Cross with KOSPI 200 Filter", "Buy up to 5% of equity when the 5-day average crosses above the 20-day and KODEX 200 is above its 60-day average. Sell all when the 5-day is below the 20-day, or KODEX 200 is not above its line."],
    { symbol: "KRX:034020", enter: [[ind("sma", 5), "crosses_above", ind("sma", 20)]], hold: [[close(KODEX200), "gt", ind("sma", 60, KODEX200)]], exit: [[ind("sma", 5), "lt", ind("sma", 20)]] }),
  signal("us-sp500-efa-dual-momentum", "filter",
    ["듀얼 모멘텀: 미국 vs 선진국 (SPYM·EFA)", "SPYM의 252일(약 12개월) 수익률이 0%보다 높고 EFA보다도 높은 동안 SPYM을 계좌의 5%까지 보유하고, 하나라도 아니면 전부 매도해 현금 보유. EFA는 비교만 하고 사지 않음"],
    ["Dual Momentum: US vs Developed (SPYM/EFA)", "Hold up to 5% of equity in SPYM while its 252-day (about 12-month) return is above both 0% and EFA's. Otherwise sell all and stay in cash. EFA is only compared, never bought."],
    { symbol: SPYM, hold: [[ind("momentum_pct", 252), "gt", ind("momentum_pct", 252, "AMEX:EFA")], [ind("momentum_pct", 252), "gt", "0"]] }),
  signal("krx-gold-relative-strength", "filter",
    ["금 상대강도: 금 vs 코스피200", "금(ACE KRX금현물)의 60일 수익률이 0%보다 높고 KODEX 200보다도 높은 동안 금을 계좌의 5%까지 보유하고, 하나라도 아니면 전부 매도. KODEX 200은 비교만 하고 사지 않음"],
    ["Gold Relative Strength vs KOSPI 200", "Hold up to 5% of equity in gold (ACE KRX Gold) while its 60-day return is above both 0% and KODEX 200's. Otherwise sell all. KODEX 200 is only compared, never bought."],
    { symbol: "KRX:411060", hold: [[ind("momentum_pct", 60), "gt", ind("momentum_pct", 60, KODEX200)], [ind("momentum_pct", 60), "gt", "0"]] }),

  signal("krx-lg-cross-stop-5-take-15", "guard",
    ["LG전자 EMA 교차 + 손절 5%·익절 15%", "5일 지수평균이 20일 지수평균 위로 올라서는 날 계좌의 5%까지 매수, 평균 단가보다 5% 내리면 손절하고 15% 오르면 익절해 전부 매도"],
    ["LG Electronics EMA Cross, 5% Stop / 15% Target", "Buy up to 5% of equity on the day the 5-day EMA crosses above the 20-day EMA. Sell all at 5% below or 15% above average cost."],
    { symbol: "KRX:066570", enter: [[ind("ema", 5), "crosses_above", ind("ema", 20)]], guard: { stop_loss_pct: "0.05", take_profit_pct: "0.15" } }),
  signal("us-pltr-oneil-breakout", "guard",
    ["팔란티어 오닐식 돌파 (손절 8%·익절 20%)", "종가가 직전 50일 최고가 위로 올라서는 날 계좌의 5%까지 매수, 평균 단가보다 8% 내리거나 20% 오르면 전부 매도. 오닐의 가격 규칙만 쓰고 실적·거래량은 보지 않음"],
    ["Palantir O'Neil-Style Breakout (8% Stop / 20% Target)", "Buy up to 5% of equity on the day the close crosses above the prior 50-day high. Sell all at 8% below or 20% above average cost. Price rules only; earnings and volume are not checked."],
    { symbol: "NASDAQ:PLTR", enter: [[close(), "crosses_above", ind("donchian_high", 50)]], guard: { stop_loss_pct: "0.08", take_profit_pct: "0.20" } }),
  signal("krx-kosdaq-macd-trailing-stop", "guard",
    ["코스닥150 MACD + 추적 손절 8%", "MACD(12/26/9) 히스토그램이 0 위로 올라서는 날 계좌의 5%까지 매수, 매수 후 고점에서 8% 이상 내려오면 전부 매도. MACD가 다시 꺾여도 팔지 않음"],
    ["KOSDAQ 150 MACD with 8% Trailing Stop", "Buy up to 5% of equity on the day the MACD (12/26/9) histogram crosses above 0. Sell all after an 8% fall from the highest price since buying. A falling MACD alone does not sell."],
    { symbol: "KRX:229200", enter: [[ind("macd_hist", 12), "crosses_above", "0"]], guard: { trailing_stop_pct: "0.08" } }),

  allocation("us-permanent-portfolio-lite",
    ["영구 포트폴리오 축소판 (VTI·TLT·GLD·SHY)", "주식 VTI, 장기국채 TLT, 금 GLD, 단기국채 SHY를 각 10%씩 같은 비중으로, 나머지 60%는 현금. 목표에서 2%p 이상 벗어난 종목은 목표 비중으로 조정"],
    ["Permanent Portfolio, Scaled Down (VTI/TLT/GLD/SHY)", "Equal 10% in stocks (VTI), long Treasuries (TLT), gold (GLD) and short Treasuries (SHY), with 60% cash. Trades a fund back to target when it is 2 points or more off."],
    { "AMEX:VTI": "0.10", "NASDAQ:TLT": "0.10", "AMEX:GLD": "0.10", "NASDAQ:SHY": "0.10" }),
  allocation("us-golden-butterfly-lite",
    ["황금나비 축소판 (VTI·IWN·TLT·SHY·GLD)", "미국 전체 주식 VTI, 소형 가치주 IWN, 장기국채 TLT, 단기국채 SHY, 금 GLD를 각 10%씩, 나머지 50%는 현금. 목표에서 2%p 이상 벗어난 종목은 목표 비중으로 조정"],
    ["Golden Butterfly, Scaled Down (VTI/IWN/TLT/SHY/GLD)", "Equal 10% in US stocks (VTI), small-cap value (IWN), long (TLT) and short (SHY) Treasuries and gold (GLD), with 50% cash. Trades a fund back to target when it is 2 points or more off."],
    { "AMEX:VTI": "0.10", "AMEX:IWN": "0.10", "NASDAQ:TLT": "0.10", "NASDAQ:SHY": "0.10", "AMEX:GLD": "0.10" }),
  allocation("us-equal-weight-sectors",
    ["미국 9개 업종 균등 분산", "기술·금융·헬스케어·에너지·임의소비·필수소비·산업재·유틸리티·소재 업종 ETF를 각 10%씩, 나머지 10%는 현금. 목표에서 2%p 이상 벗어난 종목은 목표 비중으로 조정"],
    ["Nine US Sectors, Equal Weight", "10% each in technology, financials, health care, energy, discretionary, staples, industrials, utilities and materials ETFs, with 10% cash. Trades a fund back to target when it is 2 points or more off."],
    { "AMEX:XLK": "0.10", "AMEX:XLF": "0.10", "AMEX:XLV": "0.10", "AMEX:XLE": "0.10", "AMEX:XLY": "0.10", "AMEX:XLP": "0.10", "AMEX:XLI": "0.10", "AMEX:XLU": "0.10", "AMEX:XLB": "0.10" }),
  allocation("krx-multi-asset",
    ["국내 상장 ETF 자산배분 (한·미 주식·채권·금)", "KODEX 200, TIGER 미국S&P500, KIWOOM 국고채10년, TIGER 미국채10년선물, ACE KRX금현물, KODEX 단기채권을 각 10%씩, 나머지 40%는 현금. 목표에서 2%p 이상 벗어난 종목은 목표 비중으로 조정"],
    ["Korea-Listed Multi-Asset (Stocks, Bonds, Gold)", "10% each in KODEX 200, TIGER US S&P500, KIWOOM KTB 10Y, TIGER US Treasury 10Y Futures, ACE KRX Gold and KODEX Short-Term Bond, with 40% cash. Trades a fund back to target when it is 2 points or more off."],
    { "KRX:069500": "0.10", "KRX:360750": "0.10", "KRX:148070": "0.10", "KRX:305080": "0.10", "KRX:411060": "0.10", "KRX:153130": "0.10" }),
  allocation("krx-dividend-income",
    ["국내 상장 배당·리츠 분산", "PLUS 고배당주, TIGER 미국배당다우존스, TIGER 리츠부동산인프라, KODEX 단기채권을 각 10%씩, 나머지 60%는 현금. 목표에서 2%p 이상 벗어난 종목은 목표 비중으로 조정"],
    ["Korea-Listed Dividends and REITs", "10% each in PLUS High Dividend, TIGER US Dividend Dow Jones, TIGER REITs & Infrastructure and KODEX Short-Term Bond, with 60% cash. Trades a fund back to target when it is 2 points or more off."],
    { "KRX:161510": "0.10", "KRX:458730": "0.10", "KRX:329200": "0.10", "KRX:153130": "0.10" }),
];

const MARKET_WORDS = { KRW: "한국 국내 korea kr krx", USD: "미국 해외 us usa" } as const;

/** Presets whose name, summary, category, market or symbols contain every word of `query`. */
export function searchPresets(presets: readonly StrategyPreset[], query: string): StrategyPreset[] {
  const words = query.toLowerCase().split(/\s+/).filter(Boolean);
  return presets.filter((preset) => {
    const category = PRESET_CATEGORIES.find(({ key }) => key === preset.category)!;
    const symbols = new Set(preset.sampleBars.map(({ symbol }) => `${symbol.exchange}:${symbol.ticker}`));
    const text = [preset.labelKo, preset.labelEn, preset.summaryKo, preset.summaryEn, category.ko, category.en,
      MARKET_WORDS[preset.currency], ...symbols].join(" ").toLowerCase();
    return words.every((word) => text.includes(word));
  });
}
