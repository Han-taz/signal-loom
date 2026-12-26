/**
 * Every block as a sentence whose values can be edited in place. The graph and the outline draw the
 * same parts, so a value reads and changes the same way in both.
 */
import { plainFormula } from "@/lib/plain-formula";
import { percent, shiftDecimal } from "@/lib/format";
import { stockName } from "@/lib/plain-strategy";
import { DecimalStringSchema, SymbolSchema, type SymbolId } from "@/lib/schemas";
import { symbolKey } from "@/lib/symbols";
import { sizingChanges, type LocalizedText } from "@/lib/workflow-blocks";
import { updateConfig, type EditorDoc } from "@/lib/workflow-editor";
import type { StrategyFlowNode } from "@/lib/workflow-graph";
import { barsNeeded } from "@/lib/workflow-validate";

export type ValueEdit =
  | { readonly control: "integer"; readonly min: number; readonly max: number }
  | { readonly control: "decimal" }
  /** Shown and typed as a percentage. `places` is how far the stored number is from it: 2 for a fraction, -2 for basis points. */
  | { readonly control: "percent"; readonly places: number }
  | { readonly control: "choice"; readonly options: readonly { readonly value: string; readonly label: string }[] }
  | { readonly control: "symbol" };

export interface ValuePart {
  readonly kind: "value";
  readonly nodeId: string;
  /** Config key, or a path such as `factors/0/lookback`. */
  readonly field: string;
  /** What it means, for screen readers and the tooltip. */
  readonly name: string;
  readonly text: string;
  /** What the input starts with. Null when the setting is missing. */
  readonly raw: string | null;
  readonly edit: ValueEdit;
  /** Joins the word before it, as a Korean ending does. */
  readonly tight?: boolean;
}
export type Part = { readonly kind: "text"; readonly text: string; readonly tight?: boolean } | ValuePart;

export interface TextContext {
  readonly ko: boolean;
  readonly doc: EditorDoc;
  /** Known stock names by `KRX:005930`. */
  readonly names: ReadonlyMap<string, string>;
  /** The stock being traded, so its prices read as plain "종가". */
  readonly traded: string | null;
}

export const partsText = (parts: readonly Part[]): string =>
  parts.reduce((text, part) => `${text}${text && !part.tight ? " " : ""}${part.text}`, "");

interface IndicatorText extends LocalizedText { readonly hint: LocalizedText; readonly percent?: true }

/** Shown wherever an indicator is named, with one line on how to read it. */
export const INDICATORS: Readonly<Record<string, IndicatorText>> = {
  sma: { ko: "평균", en: "average", hint: { ko: "기간 동안의 종가 평균(이동평균)", en: "Average close over the period (SMA)" } },
  ema: { ko: "지수평균", en: "exponential average", hint: { ko: "최근 가격을 더 크게 본 평균(EMA)", en: "Average that weighs recent prices more (EMA)" } },
  rsi: { ko: "RSI", en: "RSI", hint: { ko: "0~100. 낮을수록 최근에 많이 내린 상태", en: "0 to 100. Low means it fell a lot recently" } },
  momentum_pct: { ko: "수익률", en: "return", percent: true, hint: { ko: "기간 전 종가와 비교한 등락률", en: "Change from the close that many days ago" } },
  bollinger_upper: { ko: "볼린저 상단", en: "upper Bollinger band", hint: { ko: "평균보다 표준편차 2배 위의 가격", en: "Two standard deviations above the average" } },
  bollinger_lower: { ko: "볼린저 하단", en: "lower Bollinger band", hint: { ko: "평균보다 표준편차 2배 아래의 가격", en: "Two standard deviations below the average" } },
  bollinger_pct_b: { ko: "볼린저 위치(%B)", en: "Bollinger %B", hint: { ko: "0이면 볼린저 하단, 1이면 상단에 있음", en: "0 is the lower band, 1 is the upper band" } },
  macd_hist: { ko: "MACD 힘", en: "MACD histogram", hint: { ko: "0보다 크면 상승 힘이 커지는 중. 나머지 기간은 26, 9 비율로 맞춤", en: "Above 0, upward force is growing. Other periods keep the 12/26/9 ratio" } },
  donchian_high: { ko: "최고가", en: "high", hint: { ko: "오늘을 뺀 직전 기간의 최고가", en: "Highest price of the period before today" } },
  donchian_low: { ko: "최저가", en: "low", hint: { ko: "오늘을 뺀 직전 기간의 최저가", en: "Lowest price of the period before today" } },
  drawdown_pct: { ko: "고점 대비 등락률", en: "change from the high", percent: true, hint: { ko: "기간 최고가에서 얼마나 내려왔는지. -7%면 7% 하락", en: "How far below the period high. -7% is a 7% fall" } },
  disparity_pct: { ko: "평균과의 차이", en: "gap to the average", percent: true, hint: { ko: "이동평균보다 몇 % 위나 아래인지(이격도)", en: "How far above or below its average" } },
  atr_pct: { ko: "하루 변동폭", en: "daily range", percent: true, hint: { ko: "하루에 움직이는 폭의 평균(ATR)을 가격으로 나눈 값", en: "Average daily range (ATR) divided by the price" } },
};

const RANK_FACTORS: Readonly<Record<string, LocalizedText>> = {
  momentum: { ko: "수익률", en: "return" },
  low_volatility: { ko: "낮은 변동성", en: "low volatility" },
  drawdown: { ko: "고점에 가까운 정도", en: "closeness to the high" },
  trend_distance: { ko: "평균 위로 벗어난 정도", en: "distance above the average" },
};
export const rankFactorName = (kind: string, ko: boolean): string => RANK_FACTORS[kind]?.[ko ? "ko" : "en"] ?? (ko ? "다른 기준" : "another factor");

const text = (value: string, tight = false): Part => ({ kind: "text", text: value, tight });

const decimal = (value: unknown): string | null => {
  const candidate = typeof value === "number" && Number.isInteger(value) ? String(value) : value;
  return DecimalStringSchema.safeParse(candidate).data ?? null;
};

export function symbolText(symbol: SymbolId, names: ReadonlyMap<string, string>, ko: boolean): string {
  return names.get(symbolKey(symbol)) ?? stockName(symbol, ko ? "ko" : "en");
}

function readPath(config: unknown, path: string): unknown {
  return path.split("/").reduce<unknown>((value, key) => typeof value === "object" && value !== null ? Reflect.get(value, key) : undefined, config);
}

function writePath(current: unknown, [key, ...rest]: readonly string[], value: unknown): unknown {
  if (key === undefined) return value;
  if (Array.isArray(current)) return current.map((item, index) => index === Number(key) ? writePath(item, rest, value) : item);
  const fields = typeof current === "object" && current !== null ? current : {};
  return { ...fields, [key]: writePath(Reflect.get(fields, key), rest, value) };
}

export function valueParts(context: TextContext, node: StrategyFlowNode) {
  const { ko } = context;
  const { config } = node.data;
  const value = (field: string, name: string, shown: string | null, raw: string | null, edit: ValueEdit, tight?: boolean): Part =>
    ({ kind: "value", nodeId: node.id, field, name, text: shown ?? (ko ? "정하기" : "set"), raw, edit, tight });
  return {
    integer(field: string, name: string, min: number, max: number, fallback?: number): Part {
      const raw = decimal(readPath(config, field) ?? fallback);
      return value(field, name, raw, raw, { control: "integer", min, max });
    },
    decimal(field: string, name: string, fallback?: string): Part {
      const raw = decimal(readPath(config, field) ?? fallback);
      return value(field, name, raw, raw, { control: "decimal" });
    },
    percent(field: string, name: string, fallback?: string): Part {
      const raw = decimal(readPath(config, field) ?? fallback);
      return value(field, name, raw === null ? null : percent(raw), raw === null ? null : shiftDecimal(raw, 2), { control: "percent", places: 2 });
    },
    basisPoints(field: string, name: string): Part {
      const shown = shiftDecimal(decimal(readPath(config, field)) ?? "0", -2);
      return value(field, name, `${shown}%`, shown, { control: "percent", places: -2 });
    },
    choice(field: string, name: string, options: Readonly<Record<string, string>>, fallback: string, tight?: boolean): Part {
      const raw = String(readPath(config, field) ?? fallback);
      return value(field, name, options[raw] ?? (ko ? "고르기" : "Choose"), raw, {
        control: "choice", options: Object.entries(options).map(([code, label]) => ({ value: code, label })),
      }, tight);
    },
    symbol(): Part {
      const symbol = SymbolSchema.safeParse(config.symbol).data;
      return value("symbol", ko ? "종목" : "Stock", symbol ? symbolText(symbol, context.names, ko) : (ko ? "종목 고르기" : "Choose a stock"),
        symbol ? symbolKey(symbol) : null, { control: "symbol" });
    },
  };
}

const PASS: Readonly<Record<string, LocalizedText>> = {
  gt: { ko: "보다 높으면", en: "is above" }, gte: { ko: "이상이면", en: "is at or above" },
  lt: { ko: "보다 낮으면", en: "is below" }, lte: { ko: "이하면", en: "is at or below" },
  crosses_above: { ko: "위로 올라서면", en: "crosses above" }, crosses_below: { ko: "아래로 내려가면", en: "crosses below" },
};
const FAIL: Readonly<Record<string, LocalizedText>> = {
  gt: { ko: "이하면", en: "is at or below" }, gte: { ko: "보다 낮으면", en: "is below" },
  lt: { ko: "이상이면", en: "is at or above" }, lte: { ko: "보다 높으면", en: "is above" },
  crosses_above: { ko: "위로 올라선 날이 아니면", en: "does not cross above" },
  crosses_below: { ko: "아래로 내려간 날이 아니면", en: "does not cross below" },
};

/** Whether the last syllable ends in a consonant, ignoring a trailing "(...)". */
function closed(noun: string): boolean {
  const last = noun.replace(/\s*\([^)]*\)$/, "").at(-1)?.charCodeAt(0) ?? 0;
  return last >= 0xac00 && last <= 0xd7a3 && (last - 0xac00) % 28 !== 0;
}

/** Korean particles that follow `noun`. */
export const subject = (noun: string): string => closed(noun) ? "이" : "가";
export const object = (noun: string): string => closed(noun) ? "을" : "를";
export const and = (noun: string): string => closed(noun) ? "과" : "와";

/** The stock a price or an indicator is read from, as `KRX:005930`. */
function stockOf(doc: EditorDoc, id: unknown): string | null {
  const node = doc.nodes.find((item) => item.id === id);
  const source = node?.data.nodeType === "indicator" ? doc.nodes.find((item) => item.id === node.data.config.source_node_id) : node;
  const symbol = SymbolSchema.safeParse(source?.data.config.symbol).data;
  return symbol ? symbolKey(symbol) : null;
}

function ofStock(context: TextContext, node: StrategyFlowNode): string {
  const symbol = SymbolSchema.safeParse(node.data.config.symbol).data;
  if (!symbol || symbolKey(symbol) === context.traded) return "";
  return `${symbolText(symbol, context.names, context.ko)} `;
}

function indicatorParts(context: TextContext, node: StrategyFlowNode): Part[] {
  const { ko, doc } = context;
  const at = valueParts(context, node);
  const source = doc.nodes.find(({ id }) => id === node.data.config.source_node_id);
  const owner = source ? ofStock(context, source).trim() : "";
  const names = Object.fromEntries(Object.entries(INDICATORS).map(([code, label]) => [code, ko ? label.ko : label.en]));
  return [
    ...(owner ? [text(owner)] : []),
    at.integer("period", ko ? "기간(거래일)" : "Period in trading days", 1, 500),
    text(ko ? "일" : "-day", true),
    at.choice("indicator", ko ? "지표" : "Indicator", names, "sma"),
  ];
}

function operandParts(context: TextContext, id: unknown, field: unknown): { parts: Part[]; percent: boolean } {
  const { ko, doc } = context;
  const node = doc.nodes.find((item) => item.id === id);
  if (!node) return { parts: [text(ko ? "(연결 안 됨)" : "(not connected)")], percent: false };
  const previous = field === "previous_value" || field === "previous_close";
  const day = previous ? (ko ? "어제 " : "yesterday's ") : "";
  const { nodeType, config } = node.data;
  if (field === "latest_close" || field === "previous_close") {
    const source = nodeType === "ohlcv_data" ? node : doc.nodes.find((item) => item.id === config.source_node_id) ?? node;
    const owner = ofStock(context, source);
    return { parts: [text(`${owner}${day}${ko ? "종가" : owner || day ? "close" : "the close"}`)], percent: false };
  }
  if (nodeType === "indicator") {
    return { parts: [...(day ? [text(day.trim())] : []), ...indicatorParts(context, node)], percent: INDICATORS[String(config.indicator)]?.percent === true };
  }
  if (nodeType === "ai_signal") return { parts: [text(ko ? "AI 확신도" : "AI confidence")], percent: true };
  if (field === "bar_count") return { parts: [text(ko ? "불러온 일봉 수" : "days loaded")], percent: false };
  return { parts: [text(ko ? "다른 블록의 값" : "a value of another block")], percent: false };
}

/** "14일 RSI", as the rule itself names it. */
export const indicatorText = (context: TextContext, node: StrategyFlowNode): string => partsText(indicatorParts(context, node));
export const operandText = (context: TextContext, id: unknown, field: unknown): string => partsText(operandParts(context, id, field).parts);

/** `when` is `fail` for the sentence that says when the condition stops holding. */
export function conditionParts(context: TextContext, node: StrategyFlowNode, when: "pass" | "fail"): Part[] {
  const { ko } = context;
  const { config, nodeType } = node.data;
  const at = valueParts(context, node);
  if (nodeType === "formula_condition") {
    const expression = typeof config.expression === "string" && config.expression ? config.expression : (ko ? "(수식 없음)" : "(no formula)");
    const plain = plainFormula(expression, ko, when);
    if (plain !== null) return [text(plain)];
    return [text(expression), text(when === "pass" ? (ko ? "이 맞으면" : "is true") : (ko ? "이 맞지 않으면" : "is not true"), ko)];
  }
  const operator = String(config.operator ?? "gt");
  const left = operandParts(context, config.left_node_id, config.left_field ?? "value");
  // The stock is named once when both sides read the same one.
  const right = config.right_node_id
    ? operandParts({ ...context, traded: stockOf(context.doc, config.left_node_id) ?? context.traded }, config.right_node_id, config.right_field ?? "value").parts
    : [left.percent ? at.percent("threshold", ko ? "기준값" : "Threshold") : at.decimal("threshold", ko ? "기준값" : "Threshold")];
  const words = (table: typeof PASS) => Object.fromEntries(Object.entries(table).map(([code, label]) => [code, ko ? label.ko : label.en]));
  const joined = ko && /^보다/.test((when === "pass" ? PASS : FAIL)[operator]?.ko ?? "");
  const compare = when === "pass"
    ? at.choice("operator", ko ? "비교" : "Comparison", words(PASS), "gt", joined)
    : text(words(FAIL)[operator] ?? (ko ? "비교" : "compared with"), joined);
  if (!ko) return [...left.parts, compare, ...right];
  return [...left.parts, text(subject(partsText(left.parts)), true), ...right, compare];
}

type GuardLineKey = "stop_loss_pct" | "take_profit_pct" | "trailing_stop_pct";

export function guardLines(context: TextContext, node: StrategyFlowNode): { key: GuardLineKey; parts: Part[] }[] {
  const { ko } = context;
  const { config } = node.data;
  const at = valueParts(context, node);
  const set = (key: string) => config[key] !== undefined && config[key] !== null;
  return [
    ...(set("stop_loss_pct") ? [{ key: "stop_loss_pct" as const, parts: ko
      ? [text("산 가격보다"), at.percent("stop_loss_pct", "손절 기준"), text("내리면 (손절)")]
      : [text("it falls"), at.percent("stop_loss_pct", "Stop-loss"), text("below cost (stop-loss)")] }] : []),
    ...(set("take_profit_pct") ? [{ key: "take_profit_pct" as const, parts: ko
      ? [text("산 가격보다"), at.percent("take_profit_pct", "익절 기준"), text("오르면 (익절)")]
      : [text("it rises"), at.percent("take_profit_pct", "Take-profit"), text("above cost (take-profit)")] }] : []),
    ...(set("trailing_stop_pct") ? [{ key: "trailing_stop_pct" as const, parts: ko
      ? [text("산 뒤 최고가보다"), at.percent("trailing_stop_pct", "추적 손절 기준"), text("내리면 (추적 손절)")]
      : [text("it falls"), at.percent("trailing_stop_pct", "Trailing stop"), text("from its high since buying (trailing stop)")] }] : []),
  ];
}

/** What a missing `reentry_cooldown_bars` means on the server. */
export const DEFAULT_COOLDOWN_BARS = 3;

/** The server never buys on the day of a stop or target, whatever the number of days is. */
export function cooldownParts(context: TextContext, node: StrategyFlowNode): Part[] {
  const wait = valueParts(context, node).integer("reentry_cooldown_bars", context.ko ? "다시 사기 전 쉬는 날(거래일)" : "Days before buying again", 0, 60, DEFAULT_COOLDOWN_BARS);
  return context.ko ? [text("손절이나 익절로 판 날은 다시 사지 않고, 그 뒤"), wait, text("거래일을 더 쉼", true)] : [text("Never buys again on the day of a stop or target, then waits"), wait, text("more trading days")];
}

function sizerParts(context: TextContext, node: StrategyFlowNode): Part[] {
  const { ko } = context;
  const at = valueParts(context, node);
  const mode = String(node.data.config.sizing_mode ?? "percent_of_equity");
  const how = at.choice("sizing_mode", ko ? "크기 방식" : "Sizing", ko
    ? { percent_of_equity: "계좌 비중", tranche_of_equity: "나눠 사기", volatility_target: "변동성 맞춤", fixed_qty: "정한 수량" }
    : { percent_of_equity: "Share of account", tranche_of_equity: "In steps", volatility_target: "By volatility", fixed_qty: "Fixed shares" }, "percent_of_equity");
  const colon = text(":", true);
  switch (mode) {
    case "fixed_qty":
      return ko ? [how, at.decimal("fixed_quantity", "수량"), text("주까지", true)] : [how, colon, text("up to"), at.decimal("fixed_quantity", "Shares"), text("shares")];
    case "tranche_of_equity":
      return ko
        ? [how, colon, text("한 번에 계좌의"), at.percent("tranche_fraction", "1회 비중"), text(", 최대", true), at.percent("max_equity_fraction", "최대 비중"),
          text(". 평균 매수가보다", true), at.percent("min_drop_from_avg_cost_pct", "추가 매수 하락폭", "0.05"), text("내릴 때마다 더 삼")]
        : [how, colon, at.percent("tranche_fraction", "Fraction per step"), text("of the account each time, at most"), at.percent("max_equity_fraction", "Maximum fraction"),
          text(". Adds after each", true), at.percent("min_drop_from_avg_cost_pct", "Drop before adding", "0.05"), text("fall below cost")];
    case "volatility_target":
      return ko
        ? [how, colon, text("1년 변동성이 계좌의"), at.percent("target_volatility", "목표 변동성"), text("가 되게, 최대", true), at.percent("max_equity_fraction", "최대 비중"),
          text("(최근"), at.integer("volatility_lookback", "변동성 계산 기간", 20, 252, 60), text("일로 계산)", true)]
        : [how, colon, text("so it adds"), at.percent("target_volatility", "Target volatility"), text("yearly volatility, at most"), at.percent("max_equity_fraction", "Maximum fraction"),
          text("(measured over"), at.integer("volatility_lookback", "Volatility lookback", 20, 252, 60), text("days)")];
    default:
      return ko ? [how, at.percent("equity_fraction", "계좌 비중"), text("까지", true)] : [how, colon, text("up to"), at.percent("equity_fraction", "Share of account"), text("of the account")];
  }
}

const orderKinds = (ko: boolean): Record<string, string> => ko ? { market: "시장가", limit: "지정가" } : { market: "market", limit: "limit" };

/** The sentence on a block. */
export function describeNode(context: TextContext, node: StrategyFlowNode): Part[] {
  const { ko } = context;
  const { config, nodeType } = node.data;
  const at = valueParts(context, node);
  switch (nodeType) {
    case "ohlcv_data":
      return ko ? [at.symbol(), text("일봉"), at.integer("lookback", "불러올 일수", 2, 2000, 60), text("일치", true)]
        : [at.symbol(), at.integer("lookback", "Days to load", 2, 2000, 60), text("days")];
    case "indicator":
      return indicatorParts(context, node);
    case "condition_filter":
    case "formula_condition":
      return conditionParts(context, node, "pass");
    case "logic_gate":
      return [
        // Two decisions in one block, so each says which one it is before its own words.
        text(ko ? "살 때:" : "Buying:"),
        at.choice("operator", ko ? "사는 기준" : "Buys when", ko ? { and: "모두 사라고 하면", or: "하나라도 사라고 하면" } : { and: "all say buy", or: "any says buy" }, "and"),
        text(ko ? "/ 팔 때:" : "/ Selling:"),
        at.choice("bearish_policy", ko ? "파는 기준" : "Sells when", ko
          ? { any: "하나라도 팔라고 하면", all: "모두 팔라고 하면", primary_only: "기준 신호가 팔라고 하면", none: "팔지 않음" }
          : { any: "any says sell", all: "all say sell", primary_only: "the main one says sell", none: "never" }, "any"),
      ];
    case "position_guard": {
      const lines = guardLines(context, node);
      if (!lines.length) return [text(ko ? "손절이나 익절을 정하세요" : "Set a stop-loss or take-profit")];
      const short = ko ? { stop_loss_pct: "손절", take_profit_pct: "익절", trailing_stop_pct: "추적 손절" }
        : { stop_loss_pct: "Stop-loss", take_profit_pct: "Take-profit", trailing_stop_pct: "Trailing stop" };
      return lines.flatMap(({ key }, index): Part[] => [...(index ? [text("·")] : []), text(short[key]), at.percent(key, short[key])]);
    }
    case "ai_signal":
      return ko ? [text("AI 확신도"), at.percent("min_confidence", "최소 확신도", "0.60"), text("이상으로 동의하면")]
        : [text("AI agrees with"), at.percent("min_confidence", "Minimum confidence", "0.60"), text("confidence or more")];
    case "position_sizer":
      return sizerParts(context, node);
    case "order_intent": {
      const kind = at.choice("order_kind", ko ? "주문 방식" : "Order type", orderKinds(ko), "market");
      if (config.order_kind !== "limit") return ko ? [kind, text("로 사고팜", true)] : [text("Buys and sells with"), kind, text("orders")];
      return ko ? [kind, text("로 삼. 값은 종가에서", true), at.basisPoints("limit_offset_bps", "지정가 조정"), text("조정. 팔 때는 시장가")]
        : [text("Buys with a"), kind, text("order at the close plus"), at.basisPoints("limit_offset_bps", "Limit offset"), text("and sells at market")];
    }
    case "rebalance_allocator": {
      const weights = rebalanceWeights(config);
      return ko
        ? [text(`${weights.length}종목을 정한 비중으로 유지.`), at.percent("drift_threshold", "허용 편차", "0.02"), text("p 벗어나면 맞춤", true)]
        : [text(`Keeps ${weights.length} stocks at set weights. Trades when off by`), at.percent("drift_threshold", "Drift threshold", "0.02"), text("points")];
    }
    case "universe_rank": {
      const count = Array.isArray(config.symbols) ? config.symbols.length : 0;
      const cadence = at.choice("cadence", ko ? "주기" : "Cadence", ko ? { weekly: "매주", monthly: "매달", quarterly: "분기마다" } : { weekly: "week", monthly: "month", quarterly: "quarter" }, "monthly");
      return ko
        ? [cadence, text(`${count}종목 중 점수가 높은`), at.integer("top_n", "보유 종목 수", 1, 50), text("개를 보유.", true), at.integer("keep_rank", "계속 보유할 순위", 1, 50), text("위 밖으로 밀리면 팜", true)]
        : [text("Each"), cadence, text("holds the best"), at.integer("top_n", "Stocks to hold", 1, 50), text(`of ${count}. Sells below rank`), at.integer("keep_rank", "Rank to keep", 1, 50)];
    }
    case "disclosure_replay":
      return ko
        ? [at.symbol(), text("공시 다음 거래일에"), at.percent("allocation_weight", "투자 비중", "0.90"), text("매수,"), at.integer("hold_calendar_days", "보유 기간", 1, 730, 90), text("일 뒤 매도", true)]
        : [at.symbol(), text("buys"), at.percent("allocation_weight", "Weight", "0.90"), text("the day after the filing, sells after"), at.integer("hold_calendar_days", "Holding period", 1, 730, 90), text("days")];
    default:
      return [text(JSON.stringify(config))];
  }
}

export function rebalanceWeights(config: Record<string, unknown>): { key: string; weight: string }[] {
  const weights = config.target_weights;
  return typeof weights === "object" && weights ? Object.entries(weights).map(([key, weight]) => ({ key, weight: String(weight) })) : [];
}

/** A second line on a block, for what the sentence leaves out. */
export function nodeHint({ ko }: TextContext, node: StrategyFlowNode): string | null {
  const { config, nodeType } = node.data;
  if (nodeType === "indicator") return INDICATORS[String(config.indicator)]?.hint[ko ? "ko" : "en"] ?? null;
  if (nodeType === "rebalance_allocator") {
    return rebalanceWeights(config).map(({ key, weight }) => `${key.split(":")[1] ?? key} ${decimal(weight) ? percent(weight) : "?"}`).join(" · ");
  }
  if (nodeType === "universe_rank" && Array.isArray(config.factors)) {
    return config.factors.map((factor: Record<string, unknown>) =>
      `${String(factor.lookback ?? "?")}${ko ? "일 " : "-day "}${rankFactorName(String(factor.kind), ko)} ${decimal(factor.weight) ? percent(String(factor.weight)) : ""}`.trim()).join(" · ");
  }
  return null;
}

/** Spare days so a slightly longer period does not run out of history at once. */
const SPARE_BARS = 10;

/** Loads more history where a period grew past what its price block loads. */
export function withEnoughHistory(doc: EditorDoc): EditorDoc {
  return doc.nodes.reduce((next, { data: { nodeType, config } }) => {
    if (nodeType !== "indicator" || typeof config.period !== "number") return next;
    const source = next.nodes.find(({ id }) => id === config.source_node_id);
    if (source?.data.nodeType !== "ohlcv_data") return next;
    const loaded = source.data.config.lookback ?? 60;
    const needed = barsNeeded(config.indicator, config.period);
    if (typeof loaded !== "number" || needed <= loaded) return next;
    return updateConfig(next, source.id, { lookback: Math.min(2000, needed + SPARE_BARS) });
  }, doc);
}

/** Turns typed text into the stored setting, or null when it cannot be one. */
export function parseValue(edit: ValueEdit, raw: string): unknown {
  const trimmed = raw.trim().replace(/%$/, "").replaceAll(",", "");
  switch (edit.control) {
    case "integer": {
      const value = Number(trimmed);
      return /^\d+$/.test(trimmed) && value >= edit.min && value <= edit.max ? value : null;
    }
    case "decimal":
      return DecimalStringSchema.safeParse(trimmed).data ?? null;
    case "percent": {
      const parsed = DecimalStringSchema.safeParse(trimmed);
      return parsed.success ? shiftDecimal(parsed.data, -edit.places) : null;
    }
    case "choice":
      return edit.options.some(({ value }) => value === raw) ? raw : null;
    case "symbol": {
      const [exchange, ticker] = raw.split(":");
      return SymbolSchema.safeParse({ exchange, ticker }).data ?? null;
    }
  }
}

export function applyValue(doc: EditorDoc, part: Pick<ValuePart, "nodeId" | "field">, value: unknown): EditorDoc {
  const [key = part.field, ...path] = part.field.split("/");
  const before = doc.nodes.find(({ id }) => id === part.nodeId)?.data.config[key];
  const changes = part.field === "sizing_mode" ? sizingChanges(String(value)) : { [key]: writePath(before, path, value) };
  const next = updateConfig(doc, part.nodeId, changes);
  if (part.field === "indicator" || part.field === "period") return withEnoughHistory(next);
  return next;
}
