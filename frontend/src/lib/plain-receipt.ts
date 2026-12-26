import { compactDecimal, decimalSign, formatAmount, percent } from "@/lib/format";
import type {
  ConditionEvaluation,
  CounterfactualDivergence,
  CounterfactualReport,
  DecisionOutcome,
  DecisionReceipt,
  EvidenceSnapshot,
  ReasonCode,
  RiskCheckItem,
} from "@/lib/receipt-schemas";
import { INDICATORS } from "@/lib/rule-text";
import type { Currency } from "@/lib/schemas";

export type ReceiptLocale = "ko" | "en";
export type ReceiptBadgeVariant = "neutral" | "info" | "success" | "warning" | "error";

function fmtNum(raw: string | null | undefined, maxFrac = 2): string {
  if (!raw) return "";
  const cleaned = compactDecimal(raw);
  const dot = cleaned.indexOf(".");
  if (dot < 0) return cleaned;
  const frac = cleaned.slice(dot + 1, dot + 1 + maxFrac).replace(/0+$/, "");
  return frac ? `${cleaned.slice(0, dot)}.${frac}` : cleaned.slice(0, dot);
}

function fmtPctRatio(raw: string | null | undefined): string {
  if (!raw) return "";
  try {
    return percent(raw, 2);
  } catch {
    return raw;
  }
}

/** Rounds both sides, unless rounding would make an unequal comparison read as "20% > 20%". */
function fmtPctPair(
  observed: string | null | undefined,
  limit: string | null | undefined,
): [string, string] {
  const rounded: [string, string] = [fmtPctRatio(observed), fmtPctRatio(limit)];
  return observed && limit && rounded[0] === rounded[1]
    ? [percent(observed), percent(limit)]
    : rounded;
}

function fmtUnitValue(
  raw: string | null | undefined,
  unit: RiskCheckItem["unit"],
  locale: ReceiptLocale,
): string {
  if (!raw) return "";
  if (unit === "ratio") return fmtPctRatio(raw);
  if (unit === "krw") return formatAmount(raw, "KRW", locale);
  if (unit === "usd") return formatAmount(raw, "USD", locale);
  if (unit === "qty") return locale === "ko" ? `${fmtNum(raw)}주` : `${fmtNum(raw)} shares`;
  return raw;
}

const OUTCOME_LABELS: Record<
  DecisionOutcome,
  { ko: string; en: string; variant: ReceiptBadgeVariant }
> = {
  order_submitted: { ko: "주문 접수", en: "Order Submitted", variant: "info" },
  order_filled: { ko: "체결 완료", en: "Filled", variant: "success" },
  order_cancelled: { ko: "주문 취소", en: "Cancelled", variant: "neutral" },
  awaiting_approval: { ko: "승인 대기", en: "Awaiting Approval", variant: "warning" },
  approval_declined: { ko: "승인 거절", en: "Approval Declined", variant: "warning" },
  approval_expired: { ko: "승인 만료", en: "Approval Expired", variant: "neutral" },
  dry_run_signal: { ko: "신호만 기록", en: "Dry-Run Signal", variant: "info" },
  hold_no_signal: { ko: "관망 (조건 미충족)", en: "Hold (No Signal)", variant: "neutral" },
  hold_position_unchanged: { ko: "보유 유지", en: "Position Unchanged", variant: "neutral" },
  ai_vetoed: { ko: "AI 보류", en: "AI Vetoed", variant: "warning" },
  risk_rejected: { ko: "위험 한도로 막힘", en: "Risk Blocked", variant: "error" },
  sleep_mode_capped: { ko: "야간 보호로 수량 축소", en: "Night guard Capped", variant: "warning" },
  sleep_mode_blocked: { ko: "야간 보호로 막음", en: "Night guard Blocked", variant: "warning" },
  macro_blackout_blocked: { ko: "경제 일정으로 막음", en: "Macro Blackout", variant: "warning" },
  broker_rejected: { ko: "증권사 거절", en: "Broker Rejected", variant: "error" },
  skipped_market_closed: { ko: "장 마감 대기", en: "Market Closed", variant: "neutral" },
  blocked_kill_switch: { ko: "전체 정지로 막힘", en: "Kill Switch Blocked", variant: "error" },
  halted_error: { ko: "실행 오류 중단", en: "Halted on Error", variant: "error" },
};

/** The order check refuses for more than a limit, and the owner looks for the limit if told so. */
const REFUSED_FOR: Partial<Record<ReasonCode, { ko: string; en: string }>> = {
  RISK_MARKET_CLOSED: { ko: "장이 닫혀 막힘", en: "Market closed" },
  RISK_KILL_SWITCH: { ko: "전체 정지로 막힘", en: "Trading halted" },
  RISK_INSUFFICIENT_CASH: { ko: "현금 부족으로 막힘", en: "Not enough cash" },
  RISK_INSUFFICIENT_POSITION: { ko: "보유 부족으로 막힘", en: "Not enough shares" },
  RISK_MISSING_BALANCE: { ko: "잔고를 몰라 막힘", en: "Balance unknown" },
};

export function formatOutcomeLabel(
  outcome: DecisionOutcome,
  locale: ReceiptLocale = "ko",
  reason?: ReasonCode,
): { label: string; variant: ReceiptBadgeVariant } {
  const refused = outcome === "risk_rejected" && reason ? REFUSED_FOR[reason] : undefined;
  const entry = { ...OUTCOME_LABELS[outcome], ...refused };
  return {
    label: locale === "ko" ? entry.ko : entry.en,
    variant: entry.variant,
  };
}

const LABELS: Record<string, readonly [ko: string, en: string]> = {
  Close: ["종가", "Close"], latest_close: ["종가", "Close"], previous_close: ["전날 종가", "Previous close"], bar_count: ["일봉 수", "Bars"], threshold: ["기준값", "threshold"],
};

/** The server records "SMA(20)" and "Close". A label it took from a block's id has nothing to read. */
export function conditionLabel(raw: string, locale: ReceiptLocale): string {
  const ko = locale === "ko";
  const known = LABELS[raw];
  if (known) return known[ko ? 0 : 1];
  const [, kind, period] = /^([A-Z_]+)\((\d+)\)$/.exec(raw) ?? [];
  const indicator = kind ? INDICATORS[kind.toLowerCase()] : undefined;
  if (indicator) return ko ? `${period}일 ${indicator.ko}` : `${period}-day ${indicator.en}`;
  return /^-?[\d.]+$/.test(raw) || !ko ? raw : "값";
}

export function formatConditionSummary(
  cond: ConditionEvaluation,
  locale: ReceiptLocale = "ko",
): string {
  const leftVal = cond.left_value !== null ? fmtNum(cond.left_value) : "—";
  const rightVal = cond.right_value !== null ? fmtNum(cond.right_value) : conditionLabel(cond.right_label, locale);
  const left = conditionLabel(cond.left_label, locale);
  if (locale === "ko") {
    const status = cond.passed ? "충족" : "아직 미달";
    return `${left} ${leftVal}, 기준 ${rightVal} ${status}`;
  }
  const status = cond.passed ? "met" : "not yet met";
  return `${left} at ${leftVal} vs target ${rightVal} (${status})`;
}

const REASON_FALLBACK_LABELS: Record<ReasonCode, { ko: string; en: string }> = {
  CONDITION_MET: { ko: "전략 매매 조건 충족", en: "Strategy condition met" },
  MANUAL_ORDER: { ko: "직접 낸 주문", en: "Order you placed" },
  CONDITION_NOT_MET: { ko: "매매 조건 아직 미달로 관망", en: "Entry condition not met yet" },
  INSUFFICIENT_BARS: { ko: "지표 계산에 필요한 시세 데이터 부족", en: "Not enough price bars for indicator" },
  ALREADY_AT_TARGET: { ko: "이미 목표 수량을 보유 중이라 추가 매수 생략", en: "Already at target position quantity" },
  NO_POSITION_TO_SELL: { ko: "매도 신호가 나왔지만 보유 수량이 없어 관망", en: "Bearish signal with no shares held" },
  ZERO_TARGET_QTY: { ko: "설정 예산으로 1주 미만이라 주문 생략", en: "Budget below 1 share; skipped order" },
  DRIFT_WITHIN_BAND: { ko: "목표 비중 오차 범위 이내라 리밸런싱 생략", en: "Portfolio drift within tolerance band" },
  POSITION_GUARD_STOP_LOSS: { ko: "손절선 도달로 보호 매도 실행", en: "Stop-loss guard triggered protective exit" },
  POSITION_GUARD_TAKE_PROFIT: { ko: "목표 수익률 도달로 익절 매도 실행", en: "Take-profit guard triggered exit" },
  POSITION_GUARD_TRAILING_STOP: { ko: "산 뒤 고점에서 정한 만큼 내려 매도", en: "Trailing stop triggered exit" },
  POSITION_GUARD_COOLDOWN: { ko: "판 뒤 쉬는 기간이라 다시 사지 않음", en: "Re-entry cooldown active" },
  AI_CONFIRMED: { ko: "AI 검토가 동의해 신호 확정", en: "AI research check confirmed signal" },
  AI_VETO_LOW_CONFIDENCE: { ko: "AI 확신도가 기준보다 낮아 사지 않음", en: "AI confidence below threshold; held" },
  AI_VETO_NON_INVERTING: { ko: "AI 의견이 전략과 달라 안전하게 관망", en: "AI disagreed with strategy; safely held" },
  AI_VETO_FAIL_CLOSED: { ko: "AI 응답 지연·오류로 안전 보류", en: "AI unavailable; failed closed" },
  AI_SKIPPED_UPSTREAM: { ko: "기술적 조건 미충족으로 AI 호출 생략", en: "Skipped AI check; upstream signal neutral" },
  RISK_KILL_SWITCH: { ko: "전체 정지 중이라 주문을 막음", en: "Blocked by active Kill Switch" },
  RISK_SYMBOL_BLOCKED: { ko: "거래 제한 종목으로 지정되어 주문하지 않음", en: "Symbol is on blocked list" },
  RISK_SYMBOL_NOT_WHITELISTED: { ko: "허용 종목 목록에 없어 주문하지 않음", en: "Symbol is not whitelisted" },
  RISK_MARKET_CLOSED: { ko: "정규장이 아니어서 주문하지 않음", en: "Outside regular market hours" },
  RISK_ORDER_NOTIONAL: { ko: "1회 주문 금액 한도 초과로 주문하지 않음", en: "Order notional exceeds single-order cap" },
  RISK_DAILY_LOSS: { ko: "일일 손실 한도 도달로 신규 매수 중단", en: "Daily loss circuit breaker triggered" },
  RISK_MAX_DRAWDOWN: { ko: "최고점 대비 하락 한도 도달로 신규 매수 중단", en: "Max drawdown circuit breaker triggered" },
  RISK_INSUFFICIENT_CASH: { ko: "주문 가능 현금 부족으로 주문하지 않음", en: "Insufficient available cash" },
  RISK_SYMBOL_WEIGHT: { ko: "한 종목 비중 한도 초과로 주문하지 않음", en: "Single-symbol concentration cap exceeded" },
  RISK_OPEN_ORDER_EXPOSURE: { ko: "미체결 주문 예약 금액 포함 시 한도 초과로 주문하지 않음", en: "Open-order exposure would exceed risk limit" },
  RISK_INSUFFICIENT_POSITION: { ko: "보유 수량 부족으로 팔지 않음", en: "Insufficient held shares to sell" },
  RISK_MISSING_BALANCE: { ko: "해당 통화 계좌 잔고 정보를 찾을 수 없어 주문하지 않음", en: "Missing currency balance snapshot" },
  RISK_NON_POSITIVE_EQUITY: { ko: "총 자산 평가액이 0 이하라 주문하지 않음", en: "Non-positive total equity; blocked" },
  SLEEP_MODE_CAPPED: { ko: "야간 보호 설정에 맞춰 주문 수량을 줄임", en: "Quantity capped by Night guard" },
  SLEEP_MODE_BLOCKED: { ko: "야간 보호 시간이라 새 매수를 막음", en: "Blocked during Night guard window" },
  MACRO_BLACKOUT_BLOCKED: { ko: "경제 발표 전후라 새 매수를 막음", en: "Blocked during macro event blackout" },
  BROKER_REJECTED: { ko: "증권사에서 주문을 거절했습니다", en: "Order rejected by broker" },
  BROKER_UNAVAILABLE: { ko: "증권사 통신 지연으로 상태를 확인 중입니다", en: "Broker temporarily unavailable" },
  MARKET_CLOSED: { ko: "장 마감 시간이라 다음 개장까지 대기", en: "Market closed; waiting for open" },
  KILL_SWITCH_ACTIVE: { ko: "전체 정지 중이라 실행하지 않음", en: "Kill Switch active; autopilot halted" },
  APPROVAL_QUEUED: { ko: "주문 실행 전 사용자 승인을 기다리는 중", en: "Queued for operator approval" },
  APPROVAL_APPROVED: { ko: "사용자 승인이 완료되어 주문을 접수했습니다", en: "Approved by operator and submitted" },
  APPROVAL_DECLINED: { ko: "사용자가 주문 승인을 거절했습니다", en: "Order approval declined by operator" },
  APPROVAL_EXPIRED: { ko: "승인 유효 시간이 지나 자동으로 취소되었습니다", en: "Approval expired before action" },
  MANUAL_CANCELLED: { ko: "사용자가 주문을 직접 취소했습니다", en: "Order manually cancelled" },
  NODE_TIMEOUT: { ko: "전략 계산 시간이 초과되어 안전 중단", en: "Workflow node timed out" },
  NODE_ERROR: { ko: "전략 실행 중 오류가 발생해 안전 중단", en: "Workflow halted due to node error" },
};

/** `reason_params.detail` of a decision that no limit and no condition explains. */
const HELD_BACK: Record<string, readonly [ko: string, en: string]> = {
  account_not_explained: ["계좌가 바뀐 이유를 확인할 때까지 사지도 팔지도 않음", "Trades nothing until a change of the account is explained"],
  shares_disputed: ["이 전략의 것이 확실한 주식이 없어 팔지 않음", "Sells nothing, because none of the shares is surely its own"],
  sale_in_progress: ["먼저 낸 매도나 승인 대기가 끝나기를 기다림", "Waits for an earlier sale or approval to end"],
  shares_in_other_order: ["주식이 다른 매도 주문에 묶여 있어 팔지 못함", "Its shares are in another open sale"],
  sale_given_up: ["오늘 매도가 여러 번 취소되거나 거절되어 더 내지 않음", "Its sales failed too often today, so none is sent"],
  strategy_daily_order_cap: ["오늘 주문을 너무 많이 내서 새로 사지 않음", "It sent too many orders today, so it buys nothing more"],
  strategy_lease_lost: ["확인이 너무 오래 걸려 주문하지 않음. 다음 확인 때 다시 판단", "The check took too long, so nothing was ordered. The next check decides again"],
  sale_withheld: ["직접 취소한 매도라 이번 장에서는 다시 내지 않음", "You cancelled this sale, so it is not sent again this session"],
};

export function formatReceiptHeadline(
  receipt: DecisionReceipt,
  evidence?: EvidenceSnapshot | null,
  locale: ReceiptLocale = "ko",
): string {
  const code = receipt.primary_reason_code;
  const p = receipt.reason_params;

  const heldBack = HELD_BACK[p.detail ?? ""];
  if (heldBack) return heldBack[locale === "ko" ? 0 : 1];

  if (code === "CONDITION_NOT_MET") {
    const failedCond = evidence?.conditions.find((c) => !c.passed);
    if (failedCond && failedCond.left_value !== null) {
      return formatConditionSummary(failedCond, locale);
    }
    if (p.left_label && p.left_value && p.right_label) {
      const lv = fmtNum(p.left_value);
      const rv = p.right_value ? fmtNum(p.right_value) : conditionLabel(p.right_label, locale);
      const left = conditionLabel(p.left_label, locale);
      return locale === "ko"
        ? `${left} ${lv}, 기준 ${rv} 아직 미달`
        : `${left} ${lv} has not reached ${rv}`;
    }
  }

  if (code === "RISK_SYMBOL_WEIGHT") {
    const [obsPct, limitPct] = fmtPctPair(p.observed, p.limit);
    if (limitPct) {
      return locale === "ko"
        ? obsPct
          ? `한 종목 비중 한도(${limitPct}) 초과(${obsPct})로 보류`
          : `한 종목 비중 한도(${limitPct}) 초과로 보류`
        : `Single-symbol weight (${obsPct || "exceeded"}) above ${limitPct} cap`;
    }
  }

  if (code === "RISK_ORDER_NOTIONAL" && p.limit) {
    const unit = p.unit === "usd" ? "usd" : "krw";
    const limitStr = fmtUnitValue(p.limit, unit, locale);
    return locale === "ko"
      ? `1회 주문 한도(${limitStr}) 초과로 보류`
      : `Order exceeds single-order limit (${limitStr})`;
  }

  if (code === "RISK_DAILY_LOSS" && p.limit) {
    const limitPct = fmtPctRatio(p.limit);
    return locale === "ko"
      ? `일일 손실 한도(${limitPct}) 도달로 신규 매수 보류`
      : `Daily loss limit (${limitPct}) reached`;
  }

  if (code === "RISK_MAX_DRAWDOWN" && p.limit) {
    const limitPct = fmtPctRatio(p.limit);
    return locale === "ko"
      ? `최대 낙폭 한도(${limitPct}) 도달로 신규 매수 보류`
      : `Max drawdown limit (${limitPct}) reached`;
  }

  if (code === "AI_VETO_LOW_CONFIDENCE") {
    const conf = fmtPctRatio(p.confidence ?? evidence?.ai_evaluation?.confidence);
    const minConf = fmtPctRatio(p.min_confidence ?? evidence?.ai_evaluation?.min_confidence);
    if (conf && minConf) {
      return locale === "ko"
        ? `AI 확신도 ${conf}로 기준(${minConf}) 미만이라 보류`
        : `AI confidence ${conf} below minimum ${minConf}`;
    }
  }

  if (code === "ALREADY_AT_TARGET" && p.held_qty && p.target_qty) {
    return locale === "ko"
      ? `이미 목표 수량(${fmtNum(p.target_qty, 0)}주) 보유 중이라 유지`
      : `Already holding target ${fmtNum(p.target_qty, 0)} shares`;
  }

  const entry = REASON_FALLBACK_LABELS[code];
  return locale === "ko" ? entry.ko : entry.en;
}

/** Neutral rule names for checks that passed; REASON_FALLBACK_LABELS describes the failure. */
const RISK_CHECK_NAMES: Partial<Record<ReasonCode, { ko: string; en: string }>> = {
  RISK_KILL_SWITCH: { ko: "전체 정지 여부", en: "Kill Switch status" },
  RISK_SYMBOL_BLOCKED: { ko: "거래 제한 종목 여부", en: "Blocked-symbol list" },
  RISK_SYMBOL_NOT_WHITELISTED: { ko: "허용 종목 여부", en: "Allowed-symbol list" },
  RISK_MARKET_CLOSED: { ko: "정규장 운영 시간", en: "Regular market hours" },
  RISK_ORDER_NOTIONAL: { ko: "1회 주문 금액 한도", en: "Single-order amount limit" },
  RISK_DAILY_LOSS: { ko: "일일 손실 한도", en: "Daily loss limit" },
  RISK_MAX_DRAWDOWN: { ko: "최고점 대비 하락 한도", en: "Max drawdown limit" },
  RISK_INSUFFICIENT_CASH: { ko: "주문 가능 현금", en: "Available cash" },
  RISK_SYMBOL_WEIGHT: { ko: "한 종목 비중 한도", en: "Single-symbol weight limit" },
  RISK_OPEN_ORDER_EXPOSURE: { ko: "미체결 주문 포함 한도", en: "Open-order exposure limit" },
  RISK_INSUFFICIENT_POSITION: { ko: "매도 가능 수량", en: "Sellable quantity" },
  RISK_MISSING_BALANCE: { ko: "통화별 잔고 정보", en: "Currency balance data" },
  RISK_NON_POSITIVE_EQUITY: { ko: "총 자산 평가액", en: "Total equity" },
  SLEEP_MODE_CAPPED: { ko: "야간 보호 수량 한도", en: "Night guard size limit" },
  SLEEP_MODE_BLOCKED: { ko: "야간 보호 시간", en: "Night guard window" },
  MACRO_BLACKOUT_BLOCKED: { ko: "경제 발표 전후 시간", en: "Macro event blackout" },
};

/** Rules the backend passes only strictly below the limit, so equality already fails. */
const STRICT_LIMIT_RULES: ReadonlySet<ReasonCode> = new Set(["RISK_DAILY_LOSS", "RISK_MAX_DRAWDOWN"]);

export function formatRiskCheck(
  check: RiskCheckItem,
  locale: ReceiptLocale = "ko",
): { label: string; summary: string; passed: boolean } {
  const { passed } = check;
  const failure = REASON_FALLBACK_LABELS[check.rule_code];
  const name = passed
    ? (RISK_CHECK_NAMES[check.rule_code] ?? { ko: "안전 점검 항목", en: "Safety check" })
    : failure;
  const [obs, lim] =
    check.unit === "ratio"
      ? fmtPctPair(check.observed, check.limit)
      : [
          fmtUnitValue(check.observed, check.unit, locale),
          fmtUnitValue(check.limit, check.unit, locale),
        ];
  const strict = STRICT_LIMIT_RULES.has(check.rule_code);
  const cmp = passed ? (strict ? "<" : "≤") : strict ? "≥" : ">";

  return {
    label: name[locale],
    summary: obs && lim ? `${obs} ${cmp} ${lim}` : locale === "en" || /[가-힣]/.test(check.detail) ? check.detail : "",
    passed,
  };
}

export function formatDivergenceStory(
  divergence: CounterfactualDivergence,
  currency: Currency,
  locale: ReceiptLocale = "ko",
): { title: string; impactText: string; impactSign: -1 | 0 | 1 } {
  const sign = decimalSign(divergence.estimated_pnl_impact);
  const rawAbs = divergence.estimated_pnl_impact.startsWith("-")
    ? divergence.estimated_pnl_impact.slice(1)
    : divergence.estimated_pnl_impact;
  const money = formatAmount(rawAbs, currency, locale);
  const impactText =
    sign > 0 ? `+${money}` : sign < 0 ? `-${money}` : money;
  return {
    title: locale === "ko" ? divergence.description_ko : divergence.description_en,
    impactText,
    impactSign: sign,
  };
}

function koreaDate(iso: string): string {
  return new Intl.DateTimeFormat("en-CA", {
    timeZone: "Asia/Seoul",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).format(new Date(iso));
}

export function formatCounterfactualVerdict(
  report: CounterfactualReport,
  locale: ReceiptLocale = "ko",
): { headline: string; subtext: string; tone: "profit" | "loss" | "neutral" } {
  if (report.insufficient_data) {
    const start = koreaDate(report.window_start_utc);
    return {
      headline:
        locale === "ko"
          ? "아직 비교할 시세 기록이 충분하지 않습니다"
          : "Not enough historical bars for a reliable comparison yet",
      subtext:
        locale === "ko"
          ? `전략을 만들기 전 기간은 실제로 거래할 수 없었으므로 비교하지 않습니다. 비교 시작일(${start}) 이후 쌓인 시세는 ${report.bar_count}개이고, 최소 2개가 필요합니다.`
          : `Days before the strategy existed are left out because it could not have traded then. ${report.bar_count} price bars exist since ${start} (KST); at least 2 are needed.`,
      tone: "neutral",
    };
  }

  const sign = decimalSign(report.equity_delta);
  const rawAbs = report.equity_delta.startsWith("-")
    ? report.equity_delta.slice(1)
    : report.equity_delta;
  const money = formatAmount(rawAbs, report.currency, locale);
  const pctAbs = report.return_delta_pct.startsWith("-")
    ? fmtNum(report.return_delta_pct.slice(1), 2)
    : fmtNum(report.return_delta_pct, 2);

  if (sign > 0) {
    return {
      headline:
        locale === "ko"
          ? `전략대로 두었다면 +${money} (+${pctAbs}%p) 더 높았습니다`
          : `Following the pure strategy would have added +${money} (+${pctAbs}%p)`,
      subtext:
        locale === "ko"
          ? "중간 개입 없이 원칙대로 실행한 수익 곡선과의 차이입니다."
          : "Difference versus the uninterrupted pure-strategy parallel universe.",
      tone: "profit",
    };
  }
  if (sign < 0) {
    const intervened = Object.values(report.intervention_counts).some((count) => count > 0);
    if (!intervened) {
      return {
        headline:
          locale === "ko"
            ? `실제 결과가 전략 복기보다 ${money} (${pctAbs}%p) 높았습니다`
            : `Actual results finished ${money} (${pctAbs}%p) ahead of the strategy replay`,
        subtext:
          locale === "ko"
            ? "같은 기간의 실제 체결 결과와 전략 복기를 비교한 차이입니다."
            : "Difference between actual fills and the strategy replay over the same window.",
        tone: "loss",
      };
    }
    return {
      headline:
        locale === "ko"
          ? `직접 개입으로 ${money} (${pctAbs}%p) 더 지켜냈습니다`
          : `Your interventions outperformed the pure strategy by ${money} (${pctAbs}%p)`,
      subtext:
        locale === "ko"
          ? "실제 계좌 결과가 전략 단독 실행보다 더 유리했습니다."
          : "Observed execution finished ahead of the uninterrupted strategy replay.",
      tone: "loss",
    };
  }
  return {
    headline:
      locale === "ko"
        ? "전략 그대로 실행했을 때와 수익이 동일합니다"
        : "Actual results match the uninterrupted strategy",
    subtext:
      locale === "ko"
        ? "선택한 기간 동안 실제 체결가와 전략 복기 곡선 사이에 차이가 없습니다."
        : "No equity divergence between actual fills and counterfactual replay in this window.",
    tone: "neutral",
  };
}
