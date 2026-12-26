import { ApiRequestError } from "@/lib/api";
import { haltReasonText } from "@/lib/halt-reason";
import { compactDecimal, formatAmount, percent } from "@/lib/format";
import { macroEventName } from "@/lib/macro-events";
import { describeUnknownReason } from "@/lib/plain-error";
import { DecimalStringSchema, type Currency, type SymbolId } from "@/lib/schemas";
import { parseSymbolKey, symbolCode } from "@/lib/symbols";

export interface RiskReasonContext {
  locale: "ko" | "en";
  /** Currency of the rejected order. Backend reason codes carry bare amounts. */
  currency: Currency;
}

type Sentence = Record<RiskReasonContext["locale"], string>;
/** Returns null when the argument does not have the expected shape. */
type Describe = (arg: string, context: RiskReasonContext) => Sentence | null;

export function orderCurrency(symbol: SymbolId): Currency {
  return symbol.exchange === "KRX" || symbol.exchange === "NXT" ? "KRW" : "USD";
}

function money(raw: string, { locale, currency }: RiskReasonContext): string {
  return formatAmount(raw, currency, locale);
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

const codeOf = (key: string, locale: RiskReasonContext["locale"]): string => {
  const symbol = parseSymbolKey(key);
  return symbol ? symbolCode(symbol, locale) : key;
};

function killSwitch(arg: string): Sentence {
  const why = haltReasonText(arg, "ko") ? ` (${arg})` : "";
  return {
    ko: `전체 정지 중이라 주문할 수 없어요${why}.`,
    en: `Trading is halted, so orders are blocked${why}.`,
  };
}

/** Codes raised by RiskManager (`engine/risk.py`) and the ExecutionEngine guards around it. */
const REASONS = new Map<string, Describe>([
  ["kill_switch_active", killSwitch],
  ["kill_switch_active_pre_submit", killSwitch],
  ["kill_switch_active_pre_post", killSwitch],
  ["symbol_blocked", (symbol, { locale }) => ({
    ko: `${codeOf(symbol, locale)}: 거래 차단 목록에 있는 종목이에요.`,
    en: `${codeOf(symbol, locale)} is on your blocked list.`,
  })],
  ["symbol_not_whitelisted", (symbol, { locale }) => ({
    ko: `${codeOf(symbol, locale)}: 거래 허용 목록에 없는 종목이에요.`,
    en: `${codeOf(symbol, locale)} is not on your allowed list.`,
  })],
  ["market_closed", (exchange) => ({
    ko: `지금은 ${exchange === "KRX" || exchange === "NXT" ? "국내" : "미국"} 정규장이 열려 있지 않아요.`,
    en: `The ${exchange === "KRX" || exchange === "NXT" ? "Korean" : "US"} market is not in its regular session.`,
  })],
  ["order_notional_exceeds_limit", compared(money, (amount, limit) => ({
    ko: `1회 매수 한도를 넘어요 (주문 ${amount}, 한도 ${limit}).`,
    en: `Order value ${amount} is over the per-order limit of ${limit}.`,
  }))],
  ["missing_balance", (currency) => ({
    ko: `${currency === "KRW" ? "원화" : "달러"} 계좌 잔고를 확인할 수 없어요.`,
    en: `No ${currency} account balance is available.`,
  })],
  ["daily_loss_limit_reached", compared(pct, (loss, limit) => ({
    ko: `하루 손실률 ${loss}가 하루 한도 ${limit}에 도달해 새로 살 수 없어요.`,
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
  ["limit_buy_not_touched", () => ({
    ko: "지정가까지 내려오지 않아 못 샀어요.",
    en: "The price never fell to the buy limit.",
  })],
  ["limit_sell_not_touched", () => ({
    ko: "지정가까지 오르지 않아 못 팔았어요.",
    en: "The price never rose to the sell limit.",
  })],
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
  ["unresolved_unknown_submit_for_symbol", (symbol, { locale }) => ({
    ko: `${codeOf(symbol, locale)}에 접수 여부가 확인되지 않은 주문이 있어요. 아래 패널의 주문 탭에서 체결 동기화로 확인하고, 그래도 그대로면 ‘접수 여부 정리’를 눌러 주세요.`,
    en: `${codeOf(symbol, locale)} has an order with an unconfirmed result. Sync fills in the Orders tab at the bottom. If it stays unconfirmed, choose Resolve.`,
  })],
  ["market_order_quote_unavailable", () => ({
    ko: "현재가를 확인할 수 없어 시장가 주문을 막았어요.",
    en: "The market order was blocked because no live price is available.",
  })],
  ["macro_blackout", (event) => ({
    ko: `주요 경제지표 발표 시간(${macroEventName(event.split(":")[0] ?? "", "ko")})이라 새로 살 수 없어요.`,
    en: `New buys are paused around a major economic release (${macroEventName(event.split(":")[0] ?? "", "en")}).`,
  })],
  ["sleep_mode_block_all", () => ({
    ko: "야간 보호가 켜져 있어 새로 살 수 없어요.",
    en: "Night guard is blocking new buys.",
  })],
  ["sleep_mode_capped_to_zero", () => ({
    ko: "야간 보호가 매수 수량을 0주로 줄였어요.",
    en: "Night guard reduced this buy to zero shares.",
  })],
  ["operator_confirmed_not_placed", (reason) => ({
    ko: `접수되지 않은 주문으로 직접 정리했어요 (${reason}).`,
    en: `You closed this order as not placed (${reason}).`,
  })],
  ["transport_uncertain", () => ({
    ko: "증권사 응답이 끊겨 접수 여부를 알 수 없어요.",
    en: "The broker connection dropped, so it is unknown whether the order was placed.",
  })],
  ["reconcile_qty_mismatch", () => ({
    ko: "증권사의 체결 수량이 주문과 맞지 않아 확인이 필요해요.",
    en: "The broker's filled quantity does not match the order, so it needs a check.",
  })],
  ["reconcile_identity_mismatch", () => ({
    ko: "증권사 기록의 주문이 이 주문과 달라 확인이 필요해요.",
    en: "The broker's record does not match this order, so it needs a check.",
  })],
  ["idempotency_key_used_in_other_trading_mode", () => ({
    ko: "모의투자와 실전매매에서 같은 주문 번호가 쓰여 막았어요.",
    en: "The same order key was used in the other trading mode, so it was blocked.",
  })],
  ["order_expired_unfilled", () => ({
    ko: "장이 끝날 때까지 체결되지 않아 사라진 주문이에요.",
    en: "This order expired unfilled at the close.",
  })],
  ["order_previously_rejected", () => ({
    ko: "이미 거절된 주문이에요.",
    en: "This order was already rejected.",
  })],
  ["order_partly_filled_then_cancelled", (filled) => ({
    ko: `${filled}주가 체결된 뒤 나머지가 취소된 주문이에요. 새 주문은 보내지 않았어요.`,
    en: `This order filled ${filled} shares before the rest was cancelled. No new order was sent.`,
  })],
  ["sale_already_open", () => ({
    ko: "이 전략의 같은 종목 매도 주문이 이미 나가 있어 하나 더 보내지 않았어요.",
    en: "This strategy already has an open sale of this stock, so no second one was sent.",
  })],
  ["holding_changed_since_proposal", () => ({
    ko: "제안한 뒤에 주식 수가 달라져, 이 전략의 것이 확실한 주식이 남아 있지 않아요. 전략이 다음 확인 때 다시 계산해요.",
    en: "The shares changed after this was proposed, and none is surely this strategy's any more. It decides again at its next check.",
  })],
  ["account_not_explained", () => ({
    ko: "계좌의 주식 수가 바뀌었는데 증권사 주문 목록에 아직 이유가 없어 팔지 않았어요. 1분쯤 뒤에 다시 하세요.",
    en: "The account changed and the broker's order list does not say why yet, so nothing was sold. Try again in about a minute.",
  })],
  ["strategy_lease_lost", () => ({
    ko: "전략을 확인하는 데 너무 오래 걸려 주문하지 않았어요. 다음 확인 때 다시 판단해요.",
    en: "Checking the strategy took too long, so nothing was ordered. The next check decides again.",
  })],
  ["strategy_daily_order_cap", (counts) => ({
    ko: `이 전략이 오늘 이미 주문을 많이 내서(${counts.split(">=")[0]}번) 새 매수를 막았어요. 매도는 그대로 해요. 조건이 너무 자주 맞는지 확인하세요.`,
    en: `This strategy already sent ${counts.split(">=")[0]} orders today, so new buys are blocked. It still sells. Check whether its conditions match too often.`,
  })],
  ["not_listed_by_broker", () => ({
    ko: "증권사 주문 목록에 없어 접수되지 않은 것으로 정리한 주문이에요.",
    en: "The broker does not list this order, so it was closed as never received.",
  })],
  ["interrupted_before_answer", () => ({
    ko: "보내는 중에 앱이 꺼져 접수됐는지 아직 몰라요. 증권사 목록에서 찾고 있어요.",
    en: "The app stopped while sending this, so it is not known whether the broker has it. It is being looked up.",
  })],
  ["expired_with_session", () => ({
    ko: "장이 끝날 때까지 다 체결되지 않아 남은 수량이 사라진 주문이에요.",
    en: "The session ended before this order filled, so the rest expired.",
  })],
  ["order_previously_cancelled", () => ({
    ko: "이미 취소된 주문이에요. 새 주문은 보내지 않았어요.",
    en: "This order was already cancelled. No new order was sent.",
  })],
]);

function describeReason(raw: string, context: RiskReasonContext): string {
  const match = /^([a-z]+(?:_[a-z]+)+)(?::(.*)|\s*\((.*)\))?$/s.exec(raw);
  const describe = match?.[1] ? REASONS.get(match[1]) : undefined;
  return describe?.(match?.[2] ?? match?.[3] ?? "", context)?.[context.locale] ?? describeUnknownReason(raw, context.locale);
}

/**
 * Translate RiskManager reason codes into sentences. Accepts the `detail` array of a 422 body
 * or the "; "-joined string stored in the audit log. An unknown code
 * never reaches a Korean screen.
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
