import { z } from "zod";

import type { Locale } from "@/design-system/i18n";
import { compactDecimal, decimalSign, formatAmount, parseScaled, percent, ratio } from "@/lib/format";
import { DecimalStringSchema, SymbolSchema, type Currency, type SymbolId } from "@/lib/schemas";
import type { BacktestFillTiming, OHLCVBar, SimulatedFill, WorkflowGraph, WorkflowNodeSpec } from "@/lib/workflow-schemas";

export const STOCKS = [
  { exchange: "KRX", ticker: "005930", ko: "삼성전자", en: "Samsung Electronics" },
  { exchange: "NASDAQ", ticker: "AAPL", ko: "애플", en: "Apple" },
  { exchange: "NASDAQ", ticker: "MSFT", ko: "마이크로소프트", en: "Microsoft" },
] as const;

export function stockName(symbol: SymbolId, locale: Locale) {
  return STOCKS.find(({ exchange, ticker }) => symbol.exchange === exchange && symbol.ticker === ticker)?.[locale] ?? symbol.ticker;
}

const indicatorSchema = z.object({
  indicator: z.enum([
    "sma",
    "ema",
    "momentum_pct",
    "rsi",
    "bollinger_upper",
    "bollinger_lower",
    "bollinger_pct_b",
    "macd_hist",
    "donchian_high",
    "donchian_low",
    "drawdown_pct",
    "disparity_pct",
    "atr_pct",
  ]),
  period: z.number().int().min(1).max(500),
  source_node_id: z.string().nullish(),
});
const direction = z.enum(["bullish", "bearish", "neutral"]);
const conditionSchema = z.object({
  left_node_id: z.string(), right_node_id: z.string().nullish(),
  left_field: z.enum(["value", "latest_close"]).optional(),
  right_field: z.enum(["value", "latest_close"]).optional(),
  operator: z.enum(["gt", "gte", "lt", "lte", "crosses_above", "crosses_below"]),
  threshold: DecimalStringSchema.nullish(),
  emit_direction: direction.default("bullish"), else_direction: direction.default("neutral"),
});
const positive = DecimalStringSchema.refine((raw) => decimalSign(raw) > 0);
const fraction = positive.pipe(z.string().refine((raw) => {
  const amount = parseScaled(raw);
  return amount.value <= 10n ** BigInt(amount.scale);
}));
const sizeSchema = z.object({
  sizing_mode: z.enum(["fixed_qty", "percent_of_equity"]).default("percent_of_equity"),
  equity_fraction: fraction.nullish(), fixed_quantity: positive.nullish(),
  exit_on_bearish: z.boolean().default(true), own_shares_only: z.boolean().default(true), signal_node_id: z.string().nullish(),
});

export interface PlainRules {
  supported: boolean;
  summary: string;
  buy: string;
  size: string;
  sell: string;
  tag: string;
  symbol?: SymbolId;
  fraction?: string;
  /** The single comparison behind the signal, as configured. */
  condition?: {
    closeOnLeft: boolean;
    operator: z.infer<typeof conditionSchema>["operator"];
    threshold: string | null;
    /** Buys when true and sells everything when not. */
    holdsWhileTrue: boolean;
  };
  windows?: { left: string; right?: string; indicators: z.infer<typeof indicatorSchema>[] };
  orderKind?: "market" | "limit";
  aiEnabled?: boolean;
  aiModel?: string;
}

function rebalance(node: WorkflowNodeSpec, locale: Locale): PlainRules | null {
  const parsed = z.object({
    target_weights: z.record(DecimalStringSchema), drift_threshold: DecimalStringSchema.default("0.02"),
  }).safeParse(node.config);
  if (!parsed.success) return null;
  const ko = locale === "ko";
  const weights = Object.entries(parsed.data.target_weights);
  const scale = Math.max(1, ...weights.map(([, weight]) => parseScaled(weight).scale));
  const unit = 10n ** BigInt(scale);
  let total = 0n;
  const targets: string[] = [];
  for (const [key, weight] of weights) {
    const [exchange, ticker, extra] = key.split(":");
    const symbol = SymbolSchema.safeParse({ exchange, ticker });
    if (!symbol.success || extra !== undefined || decimalSign(weight) < 0) return null;
    const amount = parseScaled(weight);
    total += amount.value * 10n ** BigInt(scale - amount.scale);
    targets.push(`${stockName(symbol.data, locale)} ${percent(weight)}`);
  }
  const drift = parseScaled(parsed.data.drift_threshold);
  if (!targets.length || total > unit || drift.value < 0n || drift.value * 2n > 10n ** BigInt(drift.scale)) return null;
  const gap = percent(parsed.data.drift_threshold).slice(0, -1);
  const size = targets.join(" · ");
  return {
    supported: true, tag: ko ? "비중 맞추기" : "Rebalancing", size,
    summary: ko ? `${size} 목표에서 ${gap}%p 이상 벗어나면 비중을 맞춰요.` : `Rebalance ${size} at a gap of ${gap} percentage points or more.`,
    buy: ko ? `목표보다 ${gap}%p 이상 부족한 종목을 사요.` : `Buy when under target by at least ${gap} percentage points.`,
    sell: ko ? `목표보다 ${gap}%p 이상 많은 종목부터 팔아요.` : `Sell overweight holdings first at a gap of at least ${gap} percentage points.`,
  };
}

function indicatorName({ indicator, period }: z.infer<typeof indicatorSchema>, ko: boolean) {
  const words = ko
    ? {
        sma: "평균",
        ema: "지수평균",
        rsi: "상승 강도(RSI)",
        momentum_pct: "수익률",
        bollinger_upper: "볼린저 상단",
        bollinger_lower: "볼린저 하단",
        bollinger_pct_b: "볼린저 밴드 위치(%B)",
        macd_hist: "MACD 추세 강도",
        donchian_high: "최고가(돈치안 상단)",
        donchian_low: "최저가(돈치안 하단)",
        drawdown_pct: "고점 대비 낙폭",
        disparity_pct: "이격도",
        atr_pct: "평균 변동폭(ATR)",
      }
    : {
        sma: "average",
        ema: "exponential average",
        rsi: "relative strength index",
        momentum_pct: "return",
        bollinger_upper: "Bollinger upper band",
        bollinger_lower: "Bollinger lower band",
        bollinger_pct_b: "Bollinger %B",
        macd_hist: "MACD histogram",
        donchian_high: "Donchian high",
        donchian_low: "Donchian low",
        drawdown_pct: "drawdown from high",
        disparity_pct: "SMA disparity",
        atr_pct: "ATR volatility",
      };
  return `${period}${ko ? "일" : "-day"} ${words[indicator]}`;
}

/** Korean subject particle for the last Hangul syllable, ignoring a trailing "(...)". */
function withSubjectParticle(noun: string) {
  const last = noun.replace(/\s*\([^)]*\)$/, "").at(-1)!.charCodeAt(0);
  return `${noun}${last >= 0xac00 && last <= 0xd7a3 && (last - 0xac00) % 28 === 0 ? "가" : "이"}`;
}

function comparison(left: string, right: string, operator: z.infer<typeof conditionSchema>["operator"], ko: boolean, pass: boolean) {
  if (ko && right.endsWith("평균") && operator === "gt") {
    return `${withSubjectParticle(left)} ${right}${pass ? "보다 높을 때" : "과 같거나 낮을 때"}`;
  }
  const words = ko ? {
    gt: ["초과", "이하"], gte: ["이상", "미만"], lt: ["미만", "이상"], lte: ["이하", "초과"],
    crosses_above: ["위로 막 올라섰을 때", "위로 막 올라선 경우가 아닐 때"],
    crosses_below: ["아래로 막 내려갔을 때", "아래로 막 내려간 경우가 아닐 때"],
  } : {
    gt: ["is above", "is at or below"], gte: ["is at or above", "is below"],
    lt: ["is below", "is at or above"], lte: ["is at or below", "is above"],
    crosses_above: ["crosses above", "does not cross above"], crosses_below: ["crosses below", "does not cross below"],
  };
  const verb = words[operator][pass ? 0 : 1];
  return ko ? `${withSubjectParticle(left)} ${right} ${verb}${operator.startsWith("crosses") ? "" : "일 때"}` : `${left} ${verb} ${right}`;
}

export function translateStrategy(graph: WorkflowGraph | null, locale: Locale): PlainRules {
  const ko = locale === "ko";
  const review = ko ? "전문가 모드에서 확인해 주세요." : "Review in Expert mode.";
  const unknown = { supported: false, summary: ko ? "이 맞춤 규칙은 자동으로 설명할 수 없어요." : "This custom rule cannot be translated reliably.",
    buy: review, size: review, sell: review, tag: ko ? "직접 설정" : "Custom" };
  if (!graph) return unknown;
  const { nodes, edges } = graph;
  const first = nodes[0];
  if (nodes.length === 1 && first?.type === "rebalance_allocator" && !edges.length) return rebalance(first, locale) ?? unknown;
  const find = (type: string) => nodes.find((node) => node.type === type);
  const data = find("ohlcv_data");
  const signal = find("condition_filter");
  const ai = find("ai_signal");
  const sizer = find("position_sizer");
  const intent = find("order_intent");
  if (!data || !signal || !sizer || !intent || new Set(nodes.map(({ id }) => id)).size !== nodes.length) return unknown;
  const symbol = SymbolSchema.safeParse(data.config.symbol);
  const lookback = z.number().int().min(2).max(2000).default(60).safeParse(data.config.lookback);
  const kind = z.enum(["market", "limit"]).default("market").safeParse(intent.config.order_kind);
  const condition = conditionSchema.safeParse(signal.config);
  const sizing = sizeSchema.safeParse(sizer.config);
  if (!symbol.success || !condition.success || !sizing.success || !lookback.success || !kind.success) return unknown;
  const rule = condition.data;
  const sizeConfig = sizing.data;
  const connected = (source: WorkflowNodeSpec, target: WorkflowNodeSpec, ref?: unknown) =>
    (ref == null || ref === source.id) && edges.some((edge) => edge.source === source.id && edge.target === target.id);
  const signalOut = ai ?? signal;
  if (ai && !connected(signal, ai, ai.config.source_node_id)) return unknown;
  if (!connected(signalOut, sizer, sizeConfig.signal_node_id) || !connected(sizer, intent, intent.config.source_node_id)) return unknown;
  const readIndicator = (id: string) => {
    const node = nodes.find((candidate) => candidate.id === id && candidate.type === "indicator");
    const spec = indicatorSchema.safeParse(node?.config);
    if (!node || !spec.success || !connected(data, node, spec.data.source_node_id) || !connected(node, signal)) return null;
    const ind = spec.data.indicator;
    const minBars =
      ind === "macd_hist"
        ? Math.max(spec.data.period + 1, Math.floor((spec.data.period * 26 + 6) / 12)) +
          Math.max(2, Math.floor((spec.data.period * 9 + 6) / 12)) -
          1
        : spec.data.period +
          (ind === "momentum_pct" || ind === "rsi" || ind === "donchian_high" || ind === "donchian_low" || ind === "atr_pct"
            ? 1
            : 0);
    if (minBars + (rule.operator.startsWith("crosses") ? 1 : 0) > lookback.data) return null;
    return spec.data;
  };
  const leftIsClose = rule.left_node_id === data.id && rule.left_field === "latest_close";
  const left = leftIsClose ? null : readIndicator(rule.left_node_id);
  const right = rule.right_node_id != null ? readIndicator(rule.right_node_id) : null;
  const indicatorCount = (left ? 1 : 0) + (right ? 1 : 0);
  const expectedNodes = 4 + indicatorCount + (ai ? 1 : 0);
  const expectedEdges = (leftIsClose ? 1 : 0) + indicatorCount * 2 + 2 + (ai ? 1 : 0);
  if ((!left && !leftIsClose) || (leftIsClose && !connected(data, signal))
    || (rule.right_node_id != null && !right) || (right !== null) === (rule.threshold != null)
    || nodes.length !== expectedNodes || edges.length !== expectedEdges || rule.left_node_id === rule.right_node_id) return unknown;
  const target = sizeConfig.sizing_mode === "percent_of_equity" ? sizeConfig.equity_fraction : null;
  if (!target && (sizeConfig.sizing_mode !== "fixed_qty" || !sizeConfig.fixed_quantity)) return unknown;
  const size = target ? (ko ? `계좌 평가액의 ${percent(target)}까지` : `up to ${percent(target)} of account equity`)
    : (ko ? `총 ${sizeConfig.fixed_quantity}주까지` : `up to ${sizeConfig.fixed_quantity} shares`);
  const name = stockName(symbol.data, locale);
  const pctIndicators = new Set(["momentum_pct", "drawdown_pct", "disparity_pct", "atr_pct"]);
  const leftLabel = leftIsClose ? (ko ? "종가" : "closing price") : indicatorName(left!, ko);
  const rhs = right
    ? indicatorName(right, ko)
    : left && pctIndicators.has(left.indicator)
      ? percent(rule.threshold!)
      : compactDecimal(rule.threshold!);
  function when(action: "bullish" | "bearish") {
    const pass = rule.emit_direction === action;
    const fail = rule.else_direction === action;
    if (!pass && !fail) return null;
    if (pass && fail) return ko ? "가격 자료가 충분할 때마다" : "enough prices are available";
    return comparison(leftLabel, rhs, rule.operator, ko, pass);
  }
  const entry = when("bullish");
  const exit = sizeConfig.exit_on_bearish && when("bearish");
  const aiModel = ai && typeof ai.config.model === "string" ? ai.config.model.trim() : "";
  const aiLabel = aiModel || (ko ? "기본 AI" : "default AI");
  const buy = entry
    ? ai
      ? (ko ? `${entry} AI(${aiLabel})가 동의할 때 사요.` : `Buy when the ${entry} and AI (${aiLabel}) confirms.`)
      : (ko ? `${entry} 사요.` : `Buy when the ${entry}.`)
    : (ko ? "자동으로 사지 않아요." : "No automatic purchase.");
  const sell = exit ? sizeConfig.own_shares_only
    ? (ko ? `${exit} 이 전략이 산 주식을 모두 팔아요.` : `Sell all shares this strategy bought when the ${exit}.`)
    : (ko ? `${exit} 직접 산 주식까지 모두 팔아요.` : `Sell the whole position, including your own purchases, when the ${exit}.`) : (ko ? "자동으로 팔지 않아요." : "No automatic sale.");
  const indicators = [...(left ? [left] : []), ...(right ? [right] : [])];
  const primaryInd = left?.indicator ?? right?.indicator;
  const horizon = Math.max(...indicators.map(({ period }) => period));
  const tag = ai
    ? (ko ? "AI 하이브리드" : "AI Hybrid")
    : primaryInd === "rsi"
      ? (rule.operator.startsWith("g") ? (ko ? "RSI 추세" : "RSI Trend") : (ko ? "RSI 역추세" : "RSI Mean Reversion"))
      : primaryInd === "bollinger_pct_b" || primaryInd === "bollinger_lower" || primaryInd === "bollinger_upper"
        ? (ko ? "볼린저 밴드" : "Bollinger Bands")
        : primaryInd === "macd_hist"
          ? (ko ? "MACD 모멘텀" : "MACD Trend")
          : primaryInd === "donchian_high" || primaryInd === "donchian_low"
            ? (ko ? "터틀 돌파" : "Turtle Breakout")
            : primaryInd === "drawdown_pct"
              ? (ko ? "눌림목 매수" : "Buy the Dip")
              : primaryInd === "disparity_pct"
                ? (ko ? "이격도 반등" : "Disparity Reversion")
                : horizon >= (right ? 10 : 6)
                  ? (ko ? "입문용 · 천천히" : "Beginner · Slow")
                  : horizon <= (right ? 3 : 1)
                    ? (ko ? "적극 추세형" : "Fast trend")
                    : (ko ? "균형형" : "Balanced");
  return {
    supported: true, symbol: symbol.data, tag, buy, size, sell, fraction: target ?? undefined,
    windows: left ? { left: rule.left_node_id, right: rule.right_node_id ?? undefined, indicators }
      : right ? { left: rule.right_node_id!, indicators } : undefined,
    condition: {
      closeOnLeft: leftIsClose, operator: rule.operator, threshold: rule.threshold ?? null,
      holdsWhileTrue: rule.emit_direction === "bullish" && rule.else_direction === "bearish" && sizeConfig.exit_on_bearish,
    },
    orderKind: kind.data,
    aiEnabled: Boolean(ai),
    aiModel: ai ? aiModel : undefined,
    summary: ko ? `${name} · ${entry ? `${entry}${ai ? ` AI(${aiLabel}) 확인 후` : ""} ${size} 사고, ` : `${buy} `}${sell}`
      : `${name} · ${entry ? `When the ${entry}${ai ? ` and AI (${aiLabel}) confirms` : ""}, buy ${size}.` : buy} ${sell}`,
  };
}

export function signalEvidence(rules: PlainRules, bars: OHLCVBar[], fill: Pick<SimulatedFill, "symbol" | "filled_at_utc">,
  timing: BacktestFillTiming, currency: Currency, locale: Locale) {
  if (!rules.windows || rules.symbol?.ticker !== fill.symbol.ticker || rules.symbol.exchange !== fill.symbol.exchange) return null;
  const fillIndex = bars.findIndex((bar) => Date.parse(bar.timestamp_utc) === Date.parse(fill.filled_at_utc));
  const index = timing === "next_open" ? fillIndex - 1 : fillIndex;
  const signal = bars[index];
  if (!signal) return null;
  const ko = locale === "ko";
  const evidence = [signal.timestamp_utc.slice(0, 10)];
  for (const spec of rules.windows.indicators) {
    const { indicator, period } = spec;
    const count = indicator === "momentum_pct" ? period + 1 : period;
    if (index + 1 < count) return null;
    const closes = bars.slice(index + 1 - count, index + 1).map((bar) => parseScaled(bar.close));
    const scale = Math.max(...closes.map((item) => item.scale));
    const units = closes.map((item) => item.value * 10n ** BigInt(scale - item.scale));
    let value: string;
    if (indicator === "sma") {
      const average = ratio(units.reduce((sum, price) => sum + price, 0n), BigInt(period) * 10n ** BigInt(scale));
      value = formatAmount(average, currency, ko ? "ko" : "en");
    } else if (indicator === "momentum_pct" && units[0]! > 0n) {
      value = percent(ratio(units[period]! - units[0]!, units[0]!));
    } else return null;
    evidence.push(`${indicatorName(spec, ko)} ${value}`);
  }
  return evidence.join(" · ");
}
