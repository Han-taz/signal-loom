import { ApiRequestError } from "@/lib/api";
import { compactDecimal, formatMoney, percent } from "@/lib/format";
import { DecimalStringSchema, type Currency, type SymbolId } from "@/lib/schemas";

export interface RiskReasonContext {
  locale: "ko" | "en";
  /** Currency of the rejected order. Backend reason codes carry bare amounts. */
  currency: Currency;
}

type Sentence = Record<RiskReasonContext["locale"], string>;
/** Returns null when the argument does not have the expected shape, so the raw code is shown. */
type Describe = (arg: string, context: RiskReasonContext) => Sentence | null;

export function orderCurrency(symbol: SymbolId): Currency {
  return symbol.exchange === "KRX" || symbol.exchange === "NXT" ? "KRW" : "USD";
}

function money(raw: string, { locale, currency }: RiskReasonContext): string {
  const text = formatMoney(raw, currency);
  return locale === "ko" ? text.replace(" KRW", "원") : text;
}

function pct(fraction: string): string {
  return percent(fraction, 2);
}

/** Describes an `observed>limit` or `observed>=limit` argument. */
function compared(
  format: (raw: string, context: RiskReasonContext) => string,
  sentence: (observed: string, limit: string) => Sentence,
): Describe {
  return (arg, context) => {
    const [observed, limit, ...rest] = arg.split(/>=?/);
    if (rest.length > 0) return null;
    const parsed = [observed, limit].map((raw) => DecimalStringSchema.safeParse(raw));
    const [first, second] = parsed;
    if (!first?.success || !second?.success) return null;
    return sentence(format(first.data, context), format(second.data, context));
  };
}

function killSwitch(arg: string): Sentence {
  const why = arg ? ` (${arg})` : "";
  return {
    ko: `긴급 정지가 켜져 있어 주문할 수 없어요${why}.`,
    en: `The Kill Switch is on, so orders are blocked${why}.`,
  };
}

/** Codes raised by RiskManager (`engine/risk.py`) and the ExecutionEngine guards around it. */
const REASONS = new Map<string, Describe>([
  ["kill_switch_active", killSwitch],
  ["kill_switch_active_pre_submit", killSwitch],
  ["kill_switch_active_pre_post", killSwitch],
  ["symbol_blocked", (symbol) => ({
    ko: `${symbol}은(는) 거래 차단 목록에 있는 종목이에요.`,
    en: `${symbol} is on your blocked list.`,
  })],
  ["symbol_not_whitelisted", (symbol) => ({
    ko: `${symbol}은(는) 거래 허용 목록에 없는 종목이에요.`,
    en: `${symbol} is not on your allowed list.`,
  })],
  ["market_closed", (exchange) => ({
    ko: `지금은 ${exchange} 정규장 시간이 아니에요.`,
    en: `${exchange} is outside regular market hours.`,
  })],
  ["order_notional_exceeds_limit", compared(money, (amount, limit) => ({
    ko: `1회 매수 한도를 넘어요 (주문 ${amount}, 한도 ${limit}).`,
    en: `Order value ${amount} is over the per-order limit of ${limit}.`,
  }))],
  ["missing_balance", (currency) => ({
    ko: `${currency} 계좌 잔고를 확인할 수 없어요.`,
    en: `No ${currency} account balance is available.`,
  })],
  ["daily_loss_limit_reached", compared(pct, (loss, limit) => ({
    ko: `오늘 손실률 ${loss}가 하루 한도 ${limit}에 도달해 새로 살 수 없어요.`,
    en: `Today's loss of ${loss} reached the daily limit of ${limit}, so new buys are blocked.`,
  }))],
  ["max_drawdown_reached", compared(pct, (drawdown, limit) => ({
    ko: `최고점 대비 하락률 ${drawdown}가 한도 ${limit}에 도달해 새로 살 수 없어요.`,
    en: `Drawdown of ${drawdown} reached the limit of ${limit}, so new buys are blocked.`,
  }))],
  ["insufficient_cash", compared(money, (amount, cash) => ({
    ko: `주문 가능 현금이 부족해요 (주문 ${amount}, 가능 ${cash}).`,
    en: `Order value ${amount} is more than your available cash of ${cash}.`,
  }))],
  ["non_positive_total_equity", () => ({
    ko: "계좌 총자산이 0 이하라 새로 살 수 없어요.",
    en: "Account equity is zero or below, so new buys are blocked.",
  })],
  ["symbol_weight_exceeds_limit", compared(pct, (weight, limit) => ({
    ko: `이 종목 비중이 ${weight}가 되어 한 종목 한도 ${limit}를 넘어요.`,
    en: `This stock would be ${weight} of your account, over the ${limit} single-stock limit.`,
  }))],
  ["insufficient_position", compared(compactDecimal, (quantity, held) => ({
    ko: `팔 수 있는 수량은 ${held}주인데 ${quantity}주를 주문했어요.`,
    en: `You can sell ${held} shares, but the order is for ${quantity}.`,
  }))],
  ["practice_order_blocked_in_live_mode", () => ({
    ko: "연습 주문은 실전매매 모드에서 보낼 수 없어요.",
    en: "Practice orders are blocked in live mode.",
  })],
  ["unresolved_unknown_submit_for_symbol", (symbol) => ({
    ko: `${symbol}에 접수 여부가 확인되지 않은 주문이 있어요. 홈의 주문 감사 로그에서 체결 동기화로 확인하고, 그래도 그대로면 ‘접수 여부 정리’를 눌러 주세요.`,
    en: `${symbol} has an order with an unconfirmed result. Sync fills in the order log on the home page. If it stays unconfirmed, choose Resolve.`,
  })],
  ["market_order_quote_unavailable", () => ({
    ko: "현재가를 확인할 수 없어 시장가 주문을 막았어요.",
    en: "The market order was blocked because no live price is available.",
  })],
  ["macro_blackout", (event) => ({
    ko: `주요 경제지표 발표 시간(${event.split(":")[0]})이라 새로 살 수 없어요.`,
    en: `New buys are paused around a major economic release (${event.split(":")[0]}).`,
  })],
  ["sleep_mode_block_all", () => ({
    ko: "야간 방패가 켜져 있어 새로 살 수 없어요.",
    en: "Sleep Mode is blocking new buys.",
  })],
  ["sleep_mode_capped_to_zero", () => ({
    ko: "야간 방패가 매수 수량을 0주로 줄였어요.",
    en: "Sleep Mode reduced this buy to zero shares.",
  })],
  ["operator_confirmed_not_placed", (reason) => ({
    ko: `접수되지 않은 주문으로 직접 정리했어요 (${reason}).`,
    en: `You closed this order as not placed (${reason}).`,
  })],
  ["transport_uncertain", () => ({
    ko: "증권사 응답이 끊겨 접수 여부를 알 수 없어요.",
    en: "The broker connection dropped, so it is unknown whether the order was placed.",
  })],
  ["order_previously_rejected", () => ({
    ko: "이미 거절된 주문이에요.",
    en: "This order was already rejected.",
  })],
  ["order_partly_filled_then_cancelled", (filled) => ({
    ko: `${filled}주가 체결된 뒤 나머지가 취소된 주문이에요. 새 주문은 보내지 않았어요.`,
    en: `This order filled ${filled} shares before the rest was cancelled. No new order was sent.`,
  })],
  ["order_previously_cancelled", () => ({
    ko: "이미 취소된 주문이에요. 새 주문은 보내지 않았어요.",
    en: "This order was already cancelled. No new order was sent.",
  })],
]);

function describeReason(raw: string, context: RiskReasonContext): string {
  const match = /^([a-z]+(?:_[a-z]+)+)(?::(.*)|\s*\((.*)\))?$/s.exec(raw);
  const describe = match?.[1] ? REASONS.get(match[1]) : undefined;
  return describe?.(match?.[2] ?? match?.[3] ?? "", context)?.[context.locale] ?? raw;
}

/**
 * Translate RiskManager reason codes into sentences. Accepts the `detail` array of a 422 body
 * or the "; "-joined string stored in the audit log. Unknown codes pass through unchanged.
 */
export function humanizeRiskReasons(
  raw: string | readonly string[],
  context: RiskReasonContext,
): string[] {
  const entries = typeof raw === "string" ? [raw] : raw;
  // Split only before another snake_case code, so free text such as a halt reason stays whole.
  return entries
    .flatMap((entry) => entry.split(/;\s*(?=[a-z]+(?:_[a-z]+)+(?:[:\s(;]|$))/))
    .map((entry) => describeReason(entry.trim(), context));
}

/** Sentence for a risk or Kill Switch rejection, or null for any other failure. */
export function riskRejectionMessage(error: unknown, context: RiskReasonContext): string | null {
  if (!(error instanceof ApiRequestError)) return null;
  if (error.code === "kill_switch_active") return killSwitch("")[context.locale];
  if (error.code !== "risk_rejected") return null;
  return humanizeRiskReasons(error.detail ?? error.message, context).join(" ");
}
