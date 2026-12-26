import type { Locale } from "@/design-system/i18n";
import { ApiRequestError } from "@/lib/api";

type Text = readonly [ko: string, en: string];

/**
 * Every error code the server can send, in the owner's words. The server's own messages are English
 * and name fields, so they never reach a Korean screen. `scripts/verify_ui_text.py` fails when the
 * server gains a code that is missing here.
 */
export const ERROR_TEXT: Record<string, Text> = {
  // The path to the server
  backend_timeout: ["서버가 제때 답하지 않았습니다. 잠시 뒤 다시 시도하세요.", "The server took too long. Try again shortly."],
  backend_unreachable: ["서버에 연결하지 못했습니다. 서버가 켜져 있는지 확인하세요.", "The server could not be reached. Check that it is running."],
  client_closed_request: ["요청을 멈췄습니다.", "The request was stopped."],
  invalid_json: ["서버 답을 읽지 못했습니다. 잠시 뒤 다시 시도하세요.", "The server's answer could not be read. Try again shortly."],
  schema_validation_failed: ["서버 답이 이 화면과 맞지 않습니다. 앱을 최신 버전으로 맞추세요.", "The server's answer does not fit this screen. Update the app."],
  invalid_proxy_path: ["잘못된 주소로 요청했습니다.", "The request had a wrong address."],
  invalid_proxy_config: ["서버 주소 설정이 잘못되었습니다. BACKEND_INTERNAL_URL을 확인하세요.", "The server address is set wrong. Check BACKEND_INTERNAL_URL."],
  payload_too_large: ["보낸 내용이 너무 큽니다.", "The request is too large."],
  unauthorized: ["서버가 접근을 거부했습니다. 접속 토큰 설정을 확인하세요.", "The server refused access. Check the access token."],
  rate_limit_exceeded: ["요청이 너무 잦습니다. 1분쯤 뒤에 다시 시도하세요.", "Too many requests. Try again in about a minute."],
  not_found: ["서버에 없는 항목입니다. 이미 지워졌을 수 있습니다.", "The server has no such item. It may have been deleted."],
  signalloom_error: ["서버가 요청을 처리하지 못했습니다.", "The server could not do this."],
  // Broker
  broker_error: ["증권사가 요청을 처리하지 못했습니다.", "The broker could not do this."],
  broker_auth_error: ["증권사 로그인에 실패했습니다. API 키를 확인하세요.", "The broker login failed. Check the API keys."],
  broker_rate_limit: ["증권사의 초당 요청 한도에 걸렸습니다. 잠시 뒤 다시 시도하세요.", "The broker's rate limit was reached. Try again shortly."],
  broker_rejected: ["증권사가 요청을 거절했습니다.", "The broker refused the request."],
  broker_unavailable: ["증권사가 답하지 않습니다. 잠시 뒤 다시 시도하세요.", "The broker did not answer. Try again shortly."],
  invalid_order: ["주문 내용을 보낼 수 없습니다. 수량과 가격을 확인하세요.", "The order cannot be sent. Check the quantity and the price."],
  order_may_exist_at_broker: ["증권사에 같은 주문일 수 있는 내역이 있습니다. 아래에서 고르세요.", "The broker lists an order that may be this one. Choose below."],
  order_outcome_too_recent: ["방금 보낸 주문이라 아직 증권사에 나타날 수 있습니다. 2분 뒤 다시 시도하세요.", "This order is so recent that the broker may still list it. Try again in two minutes."],
  order_not_awaiting_resolution: ["이미 상태가 확인된 주문입니다. 화면을 새로고침하세요.", "This order is already settled. Refresh the page."],
  broker_lookup_unsupported: ["이 증권사는 주문 목록을 알려 주지 않아 여기서 확인할 수 없습니다. 증권사 앱에서 확인하세요.", "This broker lists no orders, so it cannot be checked here. Check the broker's app."],
  broker_order_not_a_match: ["고른 증권사 주문이 이 주문과 다릅니다. 종목, 수량, 가격이 같은 주문을 고르세요.", "The broker order you chose is not this order. Choose one with the same stock, quantity and price."],
  order_of_other_trading_mode: ["다른 매매 모드에서 보낸 주문입니다. 그 모드로 켠 앱에서 확인하세요.", "This order was sent in the other trading mode. Settle it there."],
  order_list_too_long: ["증권사 주문 내역이 너무 길어 한 번에 읽지 못했습니다. 잠시 뒤 다시 시도하세요.", "The broker's order list is too long to read at once. Try again shortly."],
  outside_trading_unconfirmed: ["앱 밖에서도 거래되는 종목입니다. 확인한 뒤 시작하세요.", "This stock is also traded outside the app. Confirm that before starting."],
  pause_before_change: ["실행 중인 전략이 앱 밖에서도 거래되는 종목을 새로 거래하게 됩니다. 운용 탭에서 먼저 멈춘 뒤 저장하고, 다시 시작할 때 확인하세요.", "This change makes a running strategy trade a stock that is also traded outside the app. Pause it first, save, and confirm when you start it again."],
  more_than_held: ["계좌에 있는 것보다 많은 수입니다. 다른 전략이 산 주식은 빼고 적으세요.", "That is more than the account holds without the shares of other strategies."],
  order_open: ["이 종목에 아직 끝나지 않은 주문이 있습니다. 주문이 끝난 뒤 다시 하세요.", "An order of this stock is still open. Try again when it has ended."],
  changed_since_shown: ["보는 사이에 주식 수가 바뀌었습니다. 새 숫자를 확인하고 다시 알려 주세요.", "The shares changed meanwhile. Look at the new numbers and state them again."],
  try_again: ["전략이 방금 이 주식을 계산하고 있었습니다. 잠시 뒤 다시 하세요.", "A strategy used these shares at this moment. Try again shortly."],
  price_history_unavailable: ["이 종목의 일봉을 읽지 못했습니다.", "The daily prices of this symbol could not be read."],
  history_not_loaded: ["이 기간의 일봉을 아직 받아 오지 않았습니다. 시세를 먼저 불러오세요.", "The daily prices of this period are not loaded yet. Load them first."],
  history_too_short: ["이 규칙이 처음 판단하기까지 필요한 시세를 빼면 남는 기간이 너무 짧습니다. 시작일을 앞당기세요.", "Too little is left after the prices the rule needs before its first decision. Start earlier."],
  live_trading_disabled: ["실전매매가 꺼져 있습니다.", "Live trading is off."],
  kill_switch_active: ["전체 정지 중이라 할 수 없습니다.", "Trading is halted, so this is blocked."],
  risk_rejected: ["위험 한도에 걸려 거절됐습니다.", "A risk limit refused this."],
  risk_limit_validation_error: ["한도 값을 저장할 수 없습니다. 값과 사유를 확인하세요.", "The limits cannot be saved. Check the values and the reason."],
  // Strategies and tests
  workflow_validation_error: ["규칙에 고칠 곳이 있습니다.", "The rule has something to fix."],
  workflow_revision_conflict: ["그사이 다른 곳에서 이 전략을 저장했습니다. 최신 내용을 불러오세요.", "This strategy was saved elsewhere meanwhile. Load the latest version."],
  workflow_has_active_schedules: ["켜져 있는 일정이 이 전략을 쓰고 있습니다. 일정부터 지우세요.", "An active schedule uses this strategy. Delete the schedule first."],
  no_orders: ["주문을 내는 블록이 없습니다. 규칙에 실행을 더하세요.", "No block places an order. Add an execution step."],
  mixed_currencies: ["원화 종목과 달러 종목을 함께 시험할 수 없습니다. 한 시장만 쓰세요.", "KRW and USD symbols cannot be tested together. Use one market."],
  too_many_symbols: ["종목은 50개까지 시험할 수 있습니다.", "Up to 50 symbols can be tested."],
  too_many_runs: ["조합이 너무 많습니다. 값의 개수를 줄이세요.", "Too many combinations. Use fewer values."],
  too_many_values: ["한 설정에 값은 15개까지입니다.", "Up to 15 values per setting."],
  start_too_early: ["시작일은 10년 전까지만 고를 수 있습니다.", "The start can be at most 10 years ago."],
  nothing_to_tune: ["바꿔 볼 숫자 값이 없는 규칙입니다.", "This rule has no number to vary."],
  invalid_parameter_value: ["쓸 수 없는 값이 있습니다. 값을 확인하세요.", "One of the values is not allowed. Check them."],
  unknown_parameter: ["이 규칙에 없는 설정입니다. 규칙을 다시 불러오세요.", "The rule has no such setting. Load the rule again."],
  unknown_node_type: ["이 앱이 모르는 블록이 있습니다.", "The rule has a block this app does not know."],
  node_has_no_effect: ["결과에 영향을 주지 않는 블록입니다.", "This block changes nothing."],
  strategy_error: ["규칙을 실행할 수 없습니다. 규칙 탭에서 오류를 확인하세요.", "The rule could not run. Check it in the Rule tab."],
  invalid_range: ["시작일이 마지막 날보다 앞서야 합니다.", "The start must be before the end."],
  invalid_as_of: ["기준일은 최근 10년 안에서 고르세요.", "Pick a date within the last 10 years."],
  no_common_days: ["함께 겹치는 날이 없습니다.", "There are no days in common."],
  job_has_no_curve: ["저장된 결과가 지워졌습니다. 다시 검증하세요.", "The stored result is gone. Test it again."],
  duplicate_member: ["같은 종목이나 전략을 두 번 넣었습니다.", "A member appears twice."],
  weights_too_large: ["비중 합계가 100%를 넘습니다.", "The weights add up to more than 100%."],
  lookback_too_short: ["살펴볼 기간이 너무 짧습니다.", "The look-back period is too short."],
  float_not_allowed: ["숫자 형식이 맞지 않습니다.", "The number format is not accepted."],
  // Race
  shadow_validation_error: ["모의 경주 설정을 확인하세요.", "Check the race settings."],
  shadow_conflict: ["모의 경주가 그사이 바뀌었습니다. 새로고침하세요.", "The race changed meanwhile. Refresh."],
  arena_already_exists: ["같은 경주가 이미 있습니다.", "This race already exists."],
  max_strategies_exceeded: ["한 경주에 넣을 수 있는 전략 수를 넘었습니다.", "The race has no room for another strategy."],
  workflow_already_enrolled: ["이미 이 경주에 들어 있는 전략입니다.", "This strategy is already in the race."],
  benchmark_locked: ["비교 기준은 뺄 수 없습니다.", "The benchmark cannot be changed."],
  benchmark_not_promotable: ["비교 기준은 운용으로 넘길 수 없습니다.", "The benchmark cannot be promoted."],
  entry_withdrawn: ["경주에서 뺀 전략입니다.", "This strategy was withdrawn."],
  version_hash_mismatch: ["경주를 시작한 뒤 규칙이 바뀌었거나 지워졌습니다. 다시 넣어 처음부터 재세요.", "The rule was changed or deleted after it entered. Enter it again."],
  graduation_gates_failed: ["운용으로 넘길 조건을 아직 다 채우지 못했습니다.", "Not every condition for promotion is met yet."],
  confirmation_required: ["확인란을 눌러야 진행할 수 있습니다.", "Confirm it first."],
  // AI connections
  ai_not_configured: ["연결된 AI가 없습니다. 설정에서 연결하세요.", "No AI is connected. Connect one in Settings."],
  model_not_configured: ["이 모델의 AI가 연결되지 않았습니다.", "The AI of this model is not connected."],
  invalid_input: ["입력한 값을 쓸 수 없습니다. 주소를 바꿀 때는 키도 다시 입력해야 합니다.", "The input is not accepted. Changing the address needs the key again."],
  provider_auth: ["AI 서비스가 로그인을 거부했습니다. 키를 확인하거나 다시 로그인하세요.", "The AI service refused the login. Check the key or sign in again."],
  provider_error: ["AI 서비스가 답하지 않습니다. 잠시 뒤 다시 시도하세요.", "The AI service did not answer. Try again shortly."],
  provider_rate_limit: ["AI 서비스의 사용 한도에 걸렸습니다. 잠시 뒤 다시 시도하세요.", "The AI service's usage limit was reached. Try again later."],
  turn_failed: ["답변을 만들지 못했습니다. 다시 물어보세요.", "The answer failed. Ask again."],
};

const HANGUL = /[가-힣]/;

function byStatus(status: number): Text {
  if (status === 404) return ERROR_TEXT.not_found!;
  if (status === 409) return ["그사이 내용이 바뀌었습니다. 새로고침한 뒤 다시 시도하세요.", "It changed meanwhile. Refresh and try again."];
  if (status === 400 || status === 422) return ["입력한 값을 서버가 받지 않았습니다. 값을 확인하세요.", "The server did not accept the input. Check the values."];
  if (status === 503) return ["서버가 지금은 이 기능을 쓸 수 없다고 답했습니다. 잠시 뒤 다시 시도하세요.", "The server says this is not available now. Try again shortly."];
  return [`서버에서 문제가 생겼습니다 (오류 ${status}).`, `The server failed (error ${status}).`];
}

/** The page's language, for code that has no hook at hand. */
export function pageLocale(): Locale {
  return typeof document !== "undefined" && document.documentElement.lang === "en" ? "en" : "ko";
}

/** One or two sentences for any failure. English text from a library or the server never reaches a Korean screen. */
export function describeFailure(error: unknown, locale: Locale = pageLocale()): string {
  const pick = ([ko, en]: Text) => locale === "ko" ? ko : en;
  if (error instanceof ApiRequestError) {
    if (error.issues.length > 0) return error.issues.map((issue) => locale === "ko" ? issue.message_ko : issue.message_en).join(" ");
    // "KIS rejected /uapi/… (APBK0919): 장운영일자가 주문일과 상이합니다" has the broker's own words at the end.
    const broker = /\(([A-Z0-9]+)\):\s*(.*[가-힣].*)$/s.exec(error.message);
    if (broker && error.code.startsWith("broker_")) return locale === "ko" ? `증권사 답: ${broker[2]!.trim()} (${broker[1]})` : `${pick(ERROR_TEXT[error.code] ?? ERROR_TEXT.broker_error!)} (${broker[1]})`;
    if (locale === "ko" && HANGUL.test(error.message)) return error.message;
    return pick(ERROR_TEXT[error.code] ?? byStatus(error.status));
  }
  if (error instanceof Error) {
    if (error.name === "AbortError" || error.name === "TimeoutError") return pick(ERROR_TEXT.backend_timeout!);
    if (error instanceof TypeError) return pick(ERROR_TEXT.backend_unreachable!);
    // Thrown by a screen, in the language it was shown in.
    if (locale === "en" || HANGUL.test(error.message)) return error.message;
  }
  return locale === "ko" ? "알 수 없는 문제가 생겼습니다. 다시 시도하세요." : "Something went wrong. Try again.";
}

/** For connecting an outside service, where its own words, in whatever language, are what the owner has to look up. */
export function failureWithSource(error: unknown): string {
  const text = describeFailure(error);
  const source = error instanceof ApiRequestError && error.status !== 0 ? error.message.trim() : "";
  if (source === "" || text.includes(source)) return text;
  return `${text} ${pageLocale() === "ko" ? "서비스가 보낸 원문" : "The service said"}: “${source}”`;
}

/** A stored error of a background job, which holds only the server's English message. */
export function describeStoredError(raw: string | null | undefined, locale: Locale = pageLocale()): string {
  const text = raw ?? "";
  if (locale === "en" && text) return text;
  if (HANGUL.test(text)) return describeFailure(new ApiRequestError(502, "broker_error", text), locale);
  const code = /EGW00201|EGW00215|rate limit/i.test(text) ? "broker_rate_limit" : /auth|token/i.test(text) ? "broker_auth_error" : /KIS|broker|price|history/i.test(text) ? "price_history_unavailable" : "signalloom_error";
  return ERROR_TEXT[code]![locale === "ko" ? 0 : 1];
}

/** A refusal the app has no sentence for. The broker's own Korean words are kept. */
export function describeUnknownReason(raw: string, locale: Locale = pageLocale()): string {
  if (locale === "en") return raw;
  const broker = /\(([A-Z0-9]+)\):\s*(.*[가-힣].*)$/s.exec(raw);
  if (broker) return `증권사 답: ${broker[2]!.trim()} (${broker[1]})`;
  if (HANGUL.test(raw)) return raw;
  return /KIS|broker/i.test(raw) ? "증권사가 이유를 알 수 없게 거절했습니다." : "이유가 기록되지 않았습니다.";
}
