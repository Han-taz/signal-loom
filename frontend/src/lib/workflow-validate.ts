/**
 * Plain-language checks that run on every edit. An `error` is something the backend
 * rejects (backend/app/workflow/semantic_validator.py and nodes.py); a `warning` saves
 * but would silently do nothing.
 */
import { addDecimal, compareDecimal, parseScaled, percent } from "@/lib/format";
import { DecimalStringSchema, ExchangeSchema, SymbolSchema } from "@/lib/schemas";
import { COMPARABLE_FIELDS, type BlockCatalog, type LocalizedText } from "@/lib/workflow-blocks";
import { linksInto, MAX_NODES, sourcesOf, type EditorDoc } from "@/lib/workflow-editor";
import type { StrategyFlowNode } from "@/lib/workflow-graph";

export interface Issue {
  /** Null when the problem belongs to the whole strategy. */
  readonly nodeId: string | null;
  readonly severity: "error" | "warning";
  readonly text: LocalizedText;
}

type Report = (severity: Issue["severity"], ko: string, en: string) => void;

function decimalText(value: unknown): string | null {
  const text = typeof value === "number" && Number.isInteger(value) ? String(value) : value;
  const parsed = DecimalStringSchema.safeParse(typeof text === "string" ? text.trim() : text);
  return parsed.success ? parsed.data : null;
}

const compare = compareDecimal;

interface Range {
  readonly ko: string;
  readonly en: string;
  readonly min: string;
  readonly max?: string;
  /** The minimum itself is not allowed. */
  readonly above?: boolean;
  readonly optional?: boolean;
  /** Stored as a fraction and typed as a percentage, so the range is stated in percent. */
  readonly fraction?: boolean;
}

function checkDecimal(value: unknown, range: Range, report: Report) {
  if (value === undefined || value === null) {
    if (!range.optional) report("error", `${range.ko} 값을 입력하세요.`, `Enter a value for ${range.en}.`);
    return;
  }
  const text = decimalText(value);
  const inRange = text !== null
    && compare(text, range.min) >= (range.above ? 1 : 0)
    && (range.max === undefined || compare(text, range.max) <= 0);
  if (inRange) return;
  const { above } = range;
  const shown = (bound: string) => range.fraction ? percent(bound) : bound;
  const min = shown(range.min);
  const max = range.max === undefined ? undefined : shown(range.max);
  const ko = max === undefined ? `${min}보다 ${above ? "커야" : "크거나 같아야"} 해요.`
    : `${min}${above ? "보다 크고" : " 이상"} ${max} 이하여야 해요.`;
  const en = `must be ${above ? "above" : "at least"} ${min}${max === undefined ? "" : ` and at most ${max}`}.`;
  report("error", `${range.ko} 값은 ${ko}`, `${range.en} ${en}`);
}

function checkInteger(value: unknown, ko: string, en: string, min: number, max: number, report: Report) {
  if (typeof value === "number" && Number.isInteger(value) && value >= min && value <= max) return;
  report("error", `${ko} 값은 ${min}부터 ${max} 사이의 정수여야 해요.`, `${en} must be a whole number from ${min} to ${max}.`);
}

function validSymbol(exchange: unknown, ticker: unknown): boolean {
  return ExchangeSchema.safeParse(exchange).success
    && typeof ticker === "string" && ticker.trim().length <= 16 && /^[\p{L}\p{N}.]*[\p{L}\p{N}][\p{L}\p{N}.]*$/u.test(ticker.trim());
}

function checkSymbol(value: unknown, report: Report) {
  const symbol: { exchange?: unknown; ticker?: unknown } = typeof value === "object" && value ? value : {};
  if (!validSymbol(symbol.exchange, symbol.ticker)) report("error", "종목을 선택하세요.", "Choose a stock.");
}

/** Bars an indicator needs before it produces a value. Mirrors compiler.py `_indicator_warmup`. */
export function barsNeeded(indicator: unknown, period: number): number {
  if (indicator === "macd_hist") {
    const slow = Math.max(period + 1, Math.floor((period * 26 + 6) / 12));
    return slow + Math.max(2, Math.floor((period * 9 + 6) / 12)) - 1;
  }
  const extra = ["rsi", "momentum_pct", "donchian_high", "donchian_low", "atr_pct"].includes(String(indicator));
  return period + (extra ? 1 : 0);
}

function checkSettings(node: StrategyFlowNode, report: Report) {
  const { nodeType, config } = node.data;
  switch (nodeType) {
    case "ohlcv_data":
      checkSymbol(config.symbol, report);
      if (config.lookback !== undefined) checkInteger(config.lookback, "조회 기간", "Lookback", 2, 2000, report);
      return;
    case "disclosure_replay":
      checkSymbol(config.symbol, report);
      if (typeof config.filed_at_utc !== "string" || Number.isNaN(Date.parse(config.filed_at_utc))) {
        report("error", "공시가 나온 시각을 입력하세요.", "Enter when the filing came out.");
      }
      checkDecimal(config.allocation_weight, { ko: "투자 비중", en: "Weight", min: "0", max: "1", above: true, optional: true, fraction: true }, report);
      if (config.hold_calendar_days !== undefined) checkInteger(config.hold_calendar_days, "보유 기간", "Holding period", 1, 730, report);
      return;
    case "indicator":
      if (!config.indicator) report("error", "지표를 선택하세요.", "Choose an indicator.");
      checkInteger(config.period, "지표 기간", "Indicator period", 1, 500, report);
      return;
    case "condition_filter":
      if (!config.operator) report("error", "비교 조건을 선택하세요.", "Choose how to compare.");
      if (!config.right_node_id) {
        checkDecimalPresence(config.threshold, report);
      } else if (config.threshold !== undefined && config.threshold !== null) {
        report("error", "비교 지표와 기준값 중 하나만 쓸 수 있어요.", "Use either a comparison input or a threshold, not both.");
      }
      return;
    case "logic_gate":
      if (typeof config.primary_node_id !== "string" || !Array.isArray(config.source_node_ids)
        || !config.source_node_ids.includes(config.primary_node_id)) {
        report("error", "묶은 신호 중에서 기준 신호를 고르세요.", "Choose the main signal from the combined signals.");
      }
      return;
    case "formula_condition":
      checkFormula(config.expression, report);
      return;
    case "universe_rank":
      checkRank(config, report);
      return;
    case "position_guard": {
      const limits = [
        ["stop_loss_pct", "손절 기준", "Stop-loss", "0.50"],
        ["take_profit_pct", "익절 기준", "Take-profit", "5.00"],
        ["trailing_stop_pct", "추적 손절 기준", "Trailing stop", "0.50"],
      ] as const;
      if (limits.every(([key]) => config[key] === undefined || config[key] === null)) {
        report("error", "손절, 익절, 추적 손절 중 하나는 정해야 해요.", "Set a stop-loss, take-profit or trailing stop.");
      }
      for (const [key, ko, en, max] of limits) {
        checkDecimal(config[key], { ko, en, min: "0", max, above: true, optional: true, fraction: true }, report);
      }
      if (config.reentry_cooldown_bars !== undefined) {
        checkInteger(config.reentry_cooldown_bars, "다시 사기 전 쉬는 날", "Re-entry wait", 0, 60, report);
      }
      return;
    }
    case "ai_signal":
      if (config.prompt !== undefined && (typeof config.prompt !== "string" || !config.prompt || config.prompt.length > 1000)) {
        report("error", "AI에게 물어볼 내용을 1~1000자로 적어 주세요.", "Write 1 to 1,000 characters for the AI prompt.");
      }
      if (typeof config.model === "string" && config.model.length > 128) {
        report("error", "모델 이름이 너무 길어요.", "The model name is too long.");
      }
      checkDecimal(config.min_confidence, { ko: "최소 확신도", en: "Minimum confidence", min: "0", max: "1", optional: true }, report);
      return;
    case "position_sizer":
      checkSizing(config, report);
      return;
    case "order_intent":
      checkDecimal(config.limit_offset_bps, { ko: "지정가 조정", en: "Limit offset", min: "-500", max: "500", optional: true }, report);
      return;
    case "rebalance_allocator":
      checkWeights(config, report);
      return;
  }
}

function checkDecimalPresence(threshold: unknown, report: Report) {
  if (threshold === undefined || threshold === null || threshold === "") {
    report("error", "무엇과 비교할지 정하세요. 기준값을 적거나 비교 지표를 연결하면 돼요.", "Choose what to compare with: enter a threshold or connect an input.");
  } else if (decimalText(threshold) === null) {
    report("error", "기준값은 숫자여야 해요.", "The threshold must be a number.");
  }
}

function checkSizing(config: Record<string, unknown>, report: Report) {
  const mode = config.sizing_mode ?? "percent_of_equity";
  const fraction = { min: "0", above: true, fraction: true };
  const used = (value: string) => mode !== value;
  checkDecimal(config.fixed_quantity, { ko: "고정 수량", en: "Fixed quantity", min: "0", above: true, optional: used("fixed_qty") }, report);
  checkDecimal(config.equity_fraction, { ...fraction, ko: "자산 비중", en: "Equity fraction", max: "1", optional: used("percent_of_equity") }, report);
  checkDecimal(config.tranche_fraction, { ...fraction, ko: "1회 매수 비중", en: "Fraction per step", max: "0.50", optional: used("tranche_of_equity") }, report);
  checkDecimal(config.max_equity_fraction, { ...fraction, ko: "최대 비중", en: "Maximum fraction", max: "1", optional: used("tranche_of_equity") && used("volatility_target") }, report);
  checkDecimal(config.target_volatility, { ...fraction, ko: "목표 변동성", en: "Target volatility", max: "1", optional: used("volatility_target") }, report);
  if (config.volatility_lookback !== undefined) checkInteger(config.volatility_lookback, "변동성 계산 기간", "Volatility lookback", 20, 252, report);
  checkDecimal(config.min_drop_from_avg_cost_pct, { ko: "추가 매수 하락폭", en: "Drop before adding", min: "0", max: "0.50", optional: true, fraction: true }, report);
  const step = decimalText(config.tranche_fraction);
  const most = decimalText(config.max_equity_fraction);
  if (mode === "tranche_of_equity" && step && most && compare(step, most) > 0) {
    report("error", "1회 매수 비중은 최대 비중보다 클 수 없어요.", "The fraction per step cannot exceed the maximum fraction.");
  }
}

const FORMULA_NAMES = new Set([
  "open", "high", "low", "close", "volume", "sma", "ema", "rsi", "atr", "stdev", "highest", "lowest", "change",
  "abs", "min", "max", "crosses_above", "crosses_below", "and", "or", "not",
]);

/** Catches slips while typing. The server parses the whole formula when it checks or saves it. */
function checkFormula(value: unknown, report: Report) {
  const text = typeof value === "string" ? value.trim() : "";
  if (!text || text.length > 500) {
    report("error", "수식을 1~500자로 적으세요.", "Write a formula of 1 to 500 characters.");
    return;
  }
  const odd = /[^\w\s.,()[\]<>=+\-*/]/u.exec(text);
  if (odd) report("error", `수식에 쓸 수 없는 글자가 있습니다: ${odd[0]}`, `The formula cannot contain “${odd[0]}”.`);
  const unknown = (text.match(/[A-Za-z_]\w*/g) ?? []).find((name) => !FORMULA_NAMES.has(name));
  if (unknown) report("error", `수식에 모르는 말이 있습니다: ‘${unknown}’`, `“${unknown}” is not a known name.`);
  let depth = 0;
  for (const char of text) {
    depth += char === "(" ? 1 : char === ")" ? -1 : 0;
    if (depth < 0) break;
  }
  if (depth !== 0) report("error", "수식의 괄호가 맞지 않습니다.", "The parentheses do not match.");
  if (!/[<>]|crosses_(above|below)/.test(text)) {
    report("error", "수식은 참이나 거짓이 되어야 합니다. 예: close > sma(close, 20)", "The formula must be true or false, such as close > sma(close, 20).");
  }
}

function checkRank(config: Record<string, unknown>, report: Report) {
  const symbols = SymbolSchema.array().safeParse(config.symbols).data;
  if (!symbols || symbols.length < 3 || symbols.length > 50) {
    report("error", `순위를 매길 종목을 3~50개 고르세요. 지금은 ${symbols?.length ?? 0}개입니다.`, `Choose 3 to 50 stocks to rank. You have ${symbols?.length ?? 0}.`);
  } else {
    if (new Set(symbols.map(({ exchange, ticker }) => `${exchange}:${ticker}`)).size !== symbols.length) {
      report("error", "같은 종목이 두 번 들어 있습니다.", "The same stock is listed twice.");
    }
    if (new Set(symbols.map(({ exchange }) => exchange === "KRX" || exchange === "NXT")).size > 1) {
      report("error", "한국과 미국 종목은 함께 순위를 매길 수 없습니다.", "Korean and US stocks cannot be ranked together.");
    }
  }
  const factors = Array.isArray(config.factors) ? config.factors.filter((item): item is Record<string, unknown> => typeof item === "object" && item !== null) : [];
  if (factors.length < 1 || factors.length > 4) report("error", "순위 기준을 1~4개 정하세요.", "Use 1 to 4 ranking factors.");
  let total = "0";
  for (const factor of factors) {
    checkInteger(factor.lookback, "순위 기준 기간", "Factor lookback", 20, 504, report);
    if (factor.skip_recent !== undefined) checkInteger(factor.skip_recent, "최근 제외 일수", "Recent days to skip", 0, 42, report);
    checkDecimal(factor.weight, { ko: "기준 비중", en: "Factor weight", min: "0", max: "1", above: true, fraction: true }, report);
    total = addDecimal(total, decimalText(factor.weight) ?? "0");
  }
  if (factors.length && compare(total, "1") !== 0) {
    report("error", "순위 기준의 비중을 모두 더하면 1(100%)이어야 합니다.", "Factor weights must add up to 1 (100%).");
  }
  const count = symbols?.length ?? 50;
  checkInteger(config.top_n, "보유 종목 수", "Stocks to hold", 1, 50, report);
  checkInteger(config.keep_rank, "계속 보유할 순위", "Rank to keep", 1, 50, report);
  if (typeof config.top_n === "number" && typeof config.keep_rank === "number" && (config.top_n > config.keep_rank || (count >= 3 && config.keep_rank > count))) {
    report("error", "보유 종목 수 ≤ 계속 보유할 순위 ≤ 전체 종목 수여야 합니다.", "Stocks to hold ≤ rank to keep ≤ number of stocks is required.");
  }
  if (config.require_positive_momentum === true && !factors.some(({ kind }) => kind === "momentum")) {
    report("error", "오른 종목만 사려면 순위 기준에 수익률이 있어야 합니다.", "Holding only rising stocks needs a momentum factor.");
  }
  checkDecimal(config.cash_buffer, { ko: "남겨 둘 현금", en: "Cash buffer", min: "0", max: "0.5", optional: true, fraction: true }, report);
  if (config.reconcile_sessions !== undefined) checkInteger(config.reconcile_sessions, "나눠 맞출 거래일", "Sessions to trade", 1, 10, report);
}

function checkWeights(config: Record<string, unknown>, report: Report) {
  const weights = typeof config.target_weights === "object" && config.target_weights ? Object.entries(config.target_weights) : [];
  if (!weights.length) report("error", "종목을 하나 이상 추가하세요.", "Add at least one stock.");
  let total = { value: 0n, scale: 0 };
  for (const [key, weight] of weights) {
    const [exchange, ...ticker] = key.split(":");
    if (!validSymbol(exchange, ticker.join(":"))) {
      report("error", `종목 ‘${key}’을 KRX:005930 형식으로 적어 주세요.`, `Write “${key}” like NASDAQ:AAPL.`);
    }
    checkDecimal(weight, { ko: `${key || "새 종목"} 비중`, en: `${key || "New stock"} weight`, min: "0", max: "1", fraction: true }, report);
    const text = decimalText(weight);
    if (text === null) continue;
    const { value, scale } = parseScaled(text);
    const common = Math.max(total.scale, scale);
    total = {
      value: total.value * 10n ** BigInt(common - total.scale) + value * 10n ** BigInt(common - scale),
      scale: common,
    };
  }
  if (total.value > 10n ** BigInt(total.scale)) {
    report("error", "목표 비중을 모두 더하면 1(100%)을 넘어요.", "Target weights add up to more than 1 (100%).");
  }
  checkDecimal(config.drift_threshold, { ko: "허용 편차", en: "Drift threshold", min: "0", max: "0.5", optional: true, fraction: true }, report);
}

const INPUT_NAMES: Readonly<Record<string, LocalizedText>> = {
  left_node_id: { ko: "기준 지표", en: "left input" },
  right_node_id: { ko: "비교 지표", en: "right input" },
};

function checkInputs(doc: EditorDoc, catalog: BlockCatalog, node: StrategyFlowNode, report: Report) {
  const block = catalog.get(node.data.nodeType);
  if (!block) return;
  const { config } = node.data;
  const byId = new Map(doc.nodes.map((item) => [item.id, item]));
  const feeding = new Set(doc.edges.filter(({ target }) => target === node.id).map(({ source }) => source));

  for (const input of block.inputs) {
    const sources = sourcesOf(doc, node, block, input.port);
    const accepted = input.accepts.map((type) => catalog.get(type)?.label);
    const acceptedKo = accepted.map((label) => label?.ko).filter(Boolean).join(", ");
    const acceptedEn = accepted.map((label) => label?.en).filter(Boolean).join(", ");
    const name = INPUT_NAMES[input.port] ?? { ko: "입력", en: "input" };
    if (input.many) {
      if (sources.length < 2 || sources.length > 8) {
        report("error", `신호를 2~8개 연결하세요. 지금은 ${sources.length}개예요.`, `Connect 2 to 8 signals. You have ${sources.length}.`);
      }
      if (new Set(sources).size !== sources.length) {
        report("error", "같은 신호가 두 번 들어 있어요.", "The same signal is listed twice.");
      }
    } else if (!sources.length && input.required) {
      report("error",
        `연결된 ${name.ko}이 없어요. ${acceptedKo} 블록을 연결하세요.`,
        `Nothing is connected to the ${name.en}. Connect: ${acceptedEn}.`);
    }
    for (const id of new Set(sources)) {
      const source = byId.get(id);
      if (!source) {
        report("error", `없어진 블록 ‘${id}’을 가리키고 있어요. 다시 연결하세요.`, `Points to “${id}”, which no longer exists. Reconnect it.`);
      } else if (!feeding.has(id)) {
        report("error", `‘${id}’과 연결선이 끊겨 있어요. 다시 연결하세요.`, `The line from “${id}” is missing. Reconnect it.`);
      } else if (!input.accepts.includes(source.data.nodeType)) {
        report("error",
          `‘${id}’은 여기에 연결할 수 없어요. ${acceptedKo} 블록을 연결하세요.`,
          `“${id}” cannot be used here. Connect: ${acceptedEn}.`);
      }
    }
  }

  if (node.data.nodeType === "ohlcv_data" && feeding.size) {
    report("error", "시세 데이터는 전략의 시작점이라 입력을 받을 수 없어요. 들어오는 선을 지우세요.", "Price data starts a strategy and takes no input. Remove the incoming line.");
  } else {
    const read = new Set(linksInto(doc, node, catalog).map(({ source }) => source));
    for (const id of feeding) {
      if (!read.has(id)) report("error", `‘${id}’에서 오는 선은 쓰이지 않아요. 선을 지우세요.`, `The line from “${id}” is not used. Remove it.`);
    }
  }

  if (node.data.nodeType === "condition_filter") {
    for (const [port, key] of [["left_node_id", "left_field"], ["right_node_id", "right_field"]] as const) {
      const source = byId.get(String(config[port] ?? ""));
      const fields = source && COMPARABLE_FIELDS[source.data.nodeType];
      const field = String(config[key] ?? "value");
      if (source && fields && !fields.includes(field)) {
        report("error", `‘${source.id}’에는 비교할 ‘${field}’ 값이 없어 신호가 나오지 않아요. 비교 항목을 바꾸세요.`,
          `“${source.id}” has no “${field}” value, so no signal is made. Choose another field.`);
      }
    }
  }
  if (node.data.nodeType === "indicator") {
    const source = byId.get(sourcesOf(doc, node, block, "source_node_id")[0] ?? "");
    const lookback = source?.data.nodeType === "ohlcv_data" ? source.data.config.lookback ?? 60 : null;
    const { period } = config;
    if (typeof lookback === "number" && typeof period === "number" && barsNeeded(config.indicator, period) > lookback) {
      const needed = barsNeeded(config.indicator, period);
      report("warning", `계산하려면 ${needed}봉이 필요한데 ‘${source?.id}’은 ${lookback}봉만 불러와요. 조회 기간을 늘리세요.`,
        `This needs ${needed} bars but “${source?.id}” loads ${lookback}. Increase its lookback.`);
    }
  }
  if (node.data.nodeType === "ai_signal" && config.require_upstream_bullish) {
    const source = byId.get(sourcesOf(doc, node, block, "source_node_id")[0] ?? "");
    if (source && (catalog.get(source.data.nodeType)?.category ?? source.data.category) !== "signal") {
      report("warning", "상승 신호일 때만 AI를 부르는데 연결된 신호가 없어요. 매매 조건을 연결하거나 이 옵션을 끄세요.",
        "AI runs only on a bullish signal, but no signal is connected. Connect a condition or turn this option off.");
    }
  }
}

function hasCycle(doc: EditorDoc): boolean {
  let left = doc.nodes.map(({ id }) => id);
  for (;;) {
    const remaining = new Set(left);
    const blocked = left.filter((id) => doc.edges.some(({ source, target }) => target === id && remaining.has(source)));
    if (!blocked.length) return false;
    if (blocked.length === left.length) return true;
    left = blocked;
  }
}

export function validateDoc(doc: EditorDoc, catalog: BlockCatalog): Issue[] {
  const issues: Issue[] = [];
  const reportFor = (nodeId: string | null): Report => (severity, ko, en) => {
    issues.push({ nodeId, severity, text: { ko, en } });
  };
  const strategy = reportFor(null);
  if (!doc.meta.name.trim() || doc.meta.name.trim().length > 128) {
    strategy("error", "전략 이름을 1~128자로 적어 주세요.", "Give the strategy a name of 1 to 128 characters.");
  }
  if (!doc.meta.id.trim() || doc.meta.id.trim().length > 64) {
    strategy("error", "전략 ID를 1~64자로 적어 주세요.", "Give the strategy an ID of 1 to 64 characters.");
  }
  if (!doc.nodes.length) {
    strategy("error", "블록이 없어요. 블록을 추가해 시작하세요.", "There are no blocks yet. Add one to start.");
    return issues;
  }
  if (doc.nodes.length > MAX_NODES) {
    strategy("error", `블록은 ${MAX_NODES}개까지 쓸 수 있어요.`, `A strategy can have up to ${MAX_NODES} blocks.`);
  }
  if (hasCycle(doc)) {
    strategy("error", "블록들이 서로 물고 돌고 있어요. 되돌아가는 연결선을 지우세요.", "The blocks form a loop. Remove the line that goes back.");
  }
  // A strategy that only knows its stock is new, not broken.
  const isNew = doc.nodes.every(({ data }) => data.nodeType === "ohlcv_data");
  for (const node of doc.nodes) {
    const report = reportFor(node.id);
    checkInputs(doc, catalog, node, report);
    checkSettings(node, report);
    const feedsAnother = doc.edges.some(({ source }) => source === node.id);
    const { category } = catalog.get(node.data.nodeType) ?? node.data;
    if (!isNew && !feedsAnother && category !== "execution" && category !== "rebalance") {
      report("warning", "이 블록의 결과를 쓰는 블록이 없어요. 다음 블록을 연결하세요.", "Nothing uses this block. Connect it to the next one.");
    }
  }
  return issues;
}
