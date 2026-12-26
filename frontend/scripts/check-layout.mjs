/**
 * Opens every screen at four sizes in Chrome and fails when a control is clipped, covered,
 * squeezed below its text, when a table column is cut off, when the page scrolls sideways, or
 * when a Korean screen shows a raw code, an English sentence or a UTC time.
 *
 *   pnpm check:layout                       checks http://localhost:3040
 *   LAYOUT_URL=... LAYOUT_SHOTS=dir ...     other server, and saves a screenshot per state
 *   pnpm check:layout --self-test           proves the checker catches each defect it claims to
 *
 * Needs a running app with a safe backend. It never submits an order. It uses an installed Chrome.
 */
import { mkdir, readFile } from "node:fs/promises";
import path from "node:path";

import { chromium } from "playwright-core";
import ts from "typescript";

// The unit tests watch their screens with the same function.
const rawTextSource = ts.transpile(
  await readFile(path.join(import.meta.dirname, "../src/test/plain-korean.ts"), "utf8"),
  { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS },
);
const RAW_TEXT = `(() => { const exports = {}; ${rawTextSource}; return exports.rawTextIn(document.body); })()`;

const BASE = process.env.LAYOUT_URL ?? "http://localhost:3040";
const SHOTS = process.env.LAYOUT_SHOTS;
/** A saved strategy to open. Without it the detail tabs are skipped. */
const STRATEGY = process.env.LAYOUT_STRATEGY;
const ONLY = process.env.LAYOUT_ONLY;
const THEMES = (process.env.LAYOUT_THEMES ?? "light,dark").split(",");
const SIZES = [[1920, 1080], [1440, 900], [1280, 720], [390, 844]];

const FAR = "2099-01-01T00:00:00Z";
const THEN = "2026-12-24T01:15:00Z";
const lines = (...records) => records.map((record) => JSON.stringify(record)).join("\n") + "\n";
const answer = (patch) => lines({ type: "done", turn_id: "turn-1", thread_id: "thr-1", intent: "general_help", reply_text: "### 삼성전자 최근 뉴스\n\n- **HBM 공급 확대**: 주요 고객사 인증이 마무리 단계입니다.\n\n| 항목 | 값 |\n| --- | --- |\n| 현재가 | 71,200원 |", llm_used: true, model_used: "codex/a-model-with-a-long-name", suggestions: ["이 종목의 최근 한 달 수익률은 얼마나 돼?"],
  tool_calls: [{ tool: "web_search", label_ko: "웹 뉴스 검색", label_en: "Web news search", ok: true, summary: "Samsung Electronics HBM · 2건" }], ...patch });
const source = (url, title) => ({ url, title, source: url.split("/")[2], snippet: "", date: THEN, date_kind: "seen", provider: "gdelt" });
const watch = (id, patch) => ({ watch_id: id, condition: { kind: "price", symbol: { exchange: "KRX", ticker: "005930" }, operator: "gte", price: "80000" }, note: "실적 발표 뒤 다시 확인", status: "active", created_by: "agent", created_at_utc: THEN,
  expires_at_utc: FAR, next_due_at_utc: null, last_checked_at_utc: THEN, last_error: null, last_triggered_at_utc: null, last_price: null, notice: "none", ...patch });
const change = (id, request, title, also = [], patch = {}) => ({ change_id: id, request, title_ko: title, title_en: title, also_ko: also, also_en: also, is_guess: false, note: "", requires: [], summary_ko: [], summary_en: [], node_ids: [id], dropped: false, ...patch });
const CHANGES_ANSWER = answer({ reply_text: "변경 3건을 제안했어요. 아직 적용하지 않았어요.", extras: {
  not_understood: [{ text: "보름달 뜨면 매수", reason: "달의 모양은 조건으로 쓸 수 없어요." }],
  change_set: { change_set_id: "chg-1", workflow_id: "wf", base_hash: "h", expires_at_utc: FAR, changes: [change("c1", "손절 7% 넣고", "손절 추가: 산 가격보다 7% 내리면 모두 팔아요", ["손절·익절로 판 뒤 3거래일 동안 다시 사지 않아요"]), change("c2", "이동평균은 200일로 바꾸고", "사는 조건: 종가가 120일 이동평균선보다 높을 때 → 종가가 200일 이동평균선보다 높을 때", ["파는 조건: 종가가 120일 이동평균선보다 낮을 때 → 종가가 200일 이동평균선보다 낮을 때"]),
    change("c3", "좀 덜 팔리게 해줘", "파는 조건: 종가가 5일 이동평균선보다 낮을 때 → 종가가 5일 이동평균선을 아래로 뚫을 때", [], { is_guess: true, note: "이 말을 AI가 이렇게 이해했어요. 숫자 5은(는) 말하지 않은 값이라 AI가 정했어요." })] },
} });
/** Answers that need a model, a news service or time to pass. Keys are the start of the path. */
const AGENT_MOCK = {
  "copilot/stream": answer({ extras: { web_sources: [source("https://www.etnews.com/1", "삼성전자, 내년 HBM4 공급 확대… 주요 고객사 인증 마무리 단계"), source("https://www.yna.co.kr/2", "삼성전자 4분기 영업이익 전망치 상향")],
    action_proposals: [{ proposal_id: "act-1", tool: "create_watch", summary_ko: "감시 추가: 삼성전자(005930) 가격이 68,000원 이하", summary_en: "", reason: "web_text_in_turn", expires_at_utc: FAR }] } }),
  "copilot/threads?": [1, 2, 3].map((n) => ({ thread_id: `thr-${n}`, title: `엔비디아 과매도 전략을 만들고 손절을 붙이는 긴 대화 ${n}`, message_count: 12, created_at_utc: THEN, updated_at_utc: THEN })),
  "copilot/threads/": { thread_id: "thr-1", title: "t", created_at_utc: THEN, updated_at_utc: THEN, messages: [] },
  watches: { active_count: 2, active_limit: 20, watches: [watch("w1"), watch("w2", { condition: { kind: "time", at: "08:50", timezone: "America/New_York", repeat: "daily" }, next_due_at_utc: FAR, last_error: "시세를 읽지 못했습니다" }),
    watch("w3", { status: "triggered", last_triggered_at_utc: THEN, last_price: "80100", notice: "no_channel" })] },
};
const UNCONFIRMED = [["unknown_submit", null], ["rejected", "symbol_weight_exceeds_limit:0.22>0.20"], ["submitted", null]].map(([status, reason], index) => ({
  idempotency_key: `layout-order-${index}-0001`, strategy_id: "manual-dashboard", run_id: `r${index}`, symbol: { exchange: "KRX", ticker: "005930" }, side: "buy", quantity: "5", order_kind: "limit", limit_price: "69000", status,
  broker_order_id: status === "submitted" ? "1" : null, filled_qty: "0", avg_fill_price: null, rejection_reason: reason, rationale: "", created_at_utc: THEN, updated_at_utc: THEN }));

const UNGUARDED = [{ schedule_id: "layout", workflow_id: "layout", name: "삼성전자 20일선 위에서 사고 손절하는 전략", enabled: true, interval_seconds: 300, market_hours_only: true, execution_policy: "AUTO", effective_execution_policy: "AUTO",
  last_run_at_utc: THEN, last_status: "completed", last_error: null, created_at_utc: THEN, updated_at_utc: THEN, notices: ["hand_bought_shares_not_guarded:KRX:005930", "hand_bought_shares_not_guarded:NASDAQ:AAPL", "sale_withheld:KRX:000660"] }];
/** A strategy whose stock an outside program trades too. `workflow` is a saved one for its 운용 tab. */
const shared = (workflow, patch) => [{ ...UNGUARDED[0], schedule_id: "shared", workflow_id: workflow, whole_positions: [], holdings: [],
  outside_trading: [{ symbol: "KRX:005930", orders: 26, last_order_at_utc: THEN }], notices: [], ...patch }];
const share = (symbol, bought, guarded, reason) => ({ strategy_id: "layout", symbol, bought, guarded, reason, updated_at_utc: THEN, avg_cost: "71200" });
const DISPUTED = { notices: ["shares_disputed:KRX:005930"], holdings: [share("KRX:005930", "10", "4", "outside_sale")] };
const notice = (id, kind, severity, title, message) => ({ notice_id: id, kind, severity, title, message, details: { schedule_id: "shared", strategy_id: "layout" }, occurred_at_utc: THEN, delivery: "no_channel", seen: false });
const NOTICES = { changed_strategies: [], not_protected: [], notices: [
  notice(1, "exit_unfilled", "critical", "다 팔리지 않고 끝남: 005930 10주 매도", "10주 중 4주가 팔렸습니다. 전략이 멈춰 있어 나머지를 파는 곳이 없습니다. 직접 파세요."),
  notice(2, "own_shares_turned_on", "warning", "저장한 전략이 이제 자기가 산 주식만 팝니다", "직접 샀거나 다른 프로그램이 산 주식은 팔지 않고, 손절도 지키지 않습니다. 해당 전략: 삼성전자 20일선 위에서 사고 손절하는 전략"),
  notice(3, "partly_guarded", "warning", "보유 주식의 일부만 지키는 중", "계좌에 이 전략이 산 것보다 많은 주식이 있습니다."),
  notice(4, "outside_trading", "warning", "앱 밖에서도 거래되는 종목: 삼성전자 20일선 위에서 사고 손절하는 전략", "이 종목은 앱 밖에서도 거래되고 있습니다. 확실한 해결책은 이 앱에 따로 계좌를 쓰는 것입니다."),
  notice(5, "order_rejected_broker", "warning", "증권사가 거절함: 005930 10주 매도", "증권사 답: 주문가능수량을 초과했습니다."),
] };
/** Every row about a stop or a sale that does not work, on one strategy. */
const ALL_TROUBLES = shared("layout", { notices: ["sale_given_up:KRX:000660", "sale_waits:KRX:035420", "sale_withheld:KRX:035720", "partly_guarded:KRX:005380"],
  holdings: [...DISPUTED.holdings, share("KRX:051910", "3", "0", "account_changed")] });
const SALE = [{ approval_id: "layout-approval", schedule_id: "shared", schedule_name: "삼성전자 20일선 위에서 사고 손절하는 전략", workflow_id: "layout", status: "pending", decision_reason: "", order_idempotency_key: null, created_at_utc: THEN, expires_at_utc: FAR, decided_at_utc: null,
  intent: { strategy_id: "layout", run_id: "sc-layout", symbol: { exchange: "KRX", ticker: "005930" }, side: "sell", quantity: "10", spec: { kind: "market" }, reference_price: "71200", rationale: "position_guard stop_loss triggered", created_at_utc: THEN } }];
const OUTSIDE = { code: "outside_trading_unconfirmed", message: "이 종목은 앱 밖에서도 거래되고 있습니다. 앱 밖에서 판 주식이 이 전략의 것인지 증권사 기록만으로는 알 수 없어서, 앱 밖 매도가 나올 때마다 이 전략이 팔 수 있는 수량이 줄고 손절이 일부만 되거나 안 될 수 있습니다. 확실한 해결책은 이 앱에 따로 계좌를 쓰는 것입니다.",
  detail: [{ symbol: "KRX:005930", orders: 26, last_order_at_utc: THEN }, { symbol: "NASDAQ:NVDA", orders: 3, last_order_at_utc: THEN }] };
/** Rows of 오늘 at their widest: every column has something to say. */
const RUNNING = {
  schedules: ["삼성전자 20일선 위에서 사고 손절하는 전략", "KODEX 200 120일선 위 보유", "하이닉스 RSI 되돌림"].map((name, index) => ({ ...UNGUARDED[0], schedule_id: `run-${index}`, workflow_id: `run-${index}`, name, notices: [],
    enabled: index !== 2, effective_execution_policy: index === 1 ? "APPROVAL_REQUIRED" : "AUTO", last_status: index === 1 ? "awaiting_approval" : "completed" })),
  workflows: [0, 1, 2].map((index) => ({ id: `run-${index}`, name: `run-${index}`, description: "", nodes: [{ id: "data", type: "ohlcv_data", config: { symbol: { exchange: "KRX", ticker: "005930" }, lookback: 60 }, position: { x: 0, y: 0 } }], edges: [] })),
  "orders?": ["filled", "submitted", "rejected"].map((status, index) => ({ ...UNCONFIRMED[2], idempotency_key: `layout-run-${index}-0001`, strategy_id: "run-0", status, created_at_utc: new Date().toISOString() })),
  "quant/verdicts/": { status: "current", verdict: { summary: { expected_cagr: { low: "-0.1234", high: "0.4567" } } } },
};
const OPEN_STOP = [{ ...UNCONFIRMED[2], side: "sell", run_id: "sc-layout-1", rationale: "position_guard stop_loss triggered (-7%)" }];

/** Invented filings, because whether the SEC lists a purchase today is not up to this script. */
const FILING = {
  event_id: "sec_form4:layout", source: "sec_form4", data_origin: "live_api", symbol: { exchange: "NASDAQ", ticker: "NVDA" }, name_ko: "엔비디아", name_en: "NVIDIA",
  actor_name: "A Rather Long Insider Name", actor_role: "Chief Executive Officer", action_code: "P", currency: "USD", shares: "5000", price: "132.40", amount: "662000.00", trade_date: "2026-12-08",
  filed_at_utc: "2026-12-10T21:18:00Z", disclosure_lag_days: 2, cluster_count: 3, accession_no: "layout", filing_url: "https://www.sec.gov/",
};
const FORM4 = { source: "sec_form4", configured: true, data_origin: "live_api", items: Array.from({ length: 14 }, (_, index) => ({ ...FILING, event_id: `${FILING.event_id}:${index}` })), total: 14, fetched_at_utc: "2026-12-11T00:00:00Z" };
const REPLAY = {
  run_id: "layout", currency: "USD", benchmark_symbol: { exchange: "AMEX", ticker: "SPY" }, horizon_days: 90, total_events: 1, executed_events: 1, skipped_events: 0, pre_filing_drift_pct: "6.20",
  strategy_return_pct: "-3.10", benchmark_return_pct: "1.20", alpha_pct: "-4.30", max_drawdown_pct: "8.00", lag_erased_alpha: true, fills: [], computed_at_utc: "2026-12-11T00:00:00Z",
  equity_curve: Array.from({ length: 20 }, (_, day) => ({ timestamp_utc: `2026-12-${String(day + 1).padStart(2, "0")}T21:00:00Z`, equity_krw: "0", equity_usd: String(10000 - day * 15), cash_krw: "0", cash_usd: "0", drawdown_krw_pct: "0", drawdown_usd_pct: "0" })),
  audits: [{ event_id: `${FILING.event_id}:0`, source: "sec_form4", symbol: FILING.symbol, name_ko: "엔비디아", actor_name: FILING.actor_name, trade_date: FILING.trade_date, filed_at_utc: FILING.filed_at_utc, disclosure_lag_days: 2, status: "filled", entry_date: "2026-12-11", entry_price: "140.60" }],
};

/**
 * Each state starts from a fresh load of `route`. `open` receives the page and `phone`. `answers`
 * replaces the server's answer for paths that contain the key.
 */
const STATES = [
  { name: "today", route: "/" },
  { name: "today-all-items", route: "/", open: async (page) => { const more = page.getByRole("button", { name: /^나머지/ }); if (await more.count()) await more.click(); } },
  { name: "today-lower", route: "/", open: (page) => page.getByRole("region", { name: "오늘의 판단" }).scrollIntoViewIfNeeded() },
  { name: "today-strategies", route: "/", mock: RUNNING, open: (page) => page.getByRole("region", { name: "전략 운용" }).scrollIntoViewIfNeeded() },
  { name: "today-server-down", route: "/", offline: true },
  // The built page must not show the day it was built on.
  { name: "today-next-year", route: "/", clock: "2027-02-01T01:00:00Z", open: (page) => page.getByText("2월 1일 (월)").waitFor() },
  { name: "today-halted", route: "/", patch: { "/system/status": halted(true) } },
  { name: "today-halt-unread", route: "/", down: ["/system/status"], open: (page) => page.locator('[data-kind="halt_unknown"]').waitFor() },
  { name: "today-halt-unread-dialog", route: "/", down: ["/system/status"], open: async (page) => {
    await page.locator('[data-kind="halt_unknown"]').waitFor();
    await page.getByRole("button", { name: "거래 재개" }).first().click();
    await page.getByRole("alertdialog").waitFor();
  } },
  { name: "today-no-stop", route: "/", mock: { schedules: UNGUARDED }, open: (page) => page.locator('[data-kind="sale_withheld"]').waitFor() },
  { name: "today-no-stop-english", route: "/", locale: "en", mock: { schedules: UNGUARDED }, open: (page) => page.locator('[data-kind="unguarded"]').waitFor() },
  { name: "today-shared", route: "/", mock: { schedules: ALL_TROUBLES, "owner-notices": NOTICES, "approvals?": SALE }, open: (page) => page.locator('[data-kind="being_checked"]').waitFor() },
  { name: "today-shared-all", route: "/", mock: { schedules: ALL_TROUBLES, "owner-notices": NOTICES, "approvals?": SALE }, open: async (page) => {
    await page.getByRole("button", { name: /^나머지 \d+건 보기/ }).last().click();
    await page.locator('[data-kind="notices"]').scrollIntoViewIfNeeded();
    await page.locator('[data-kind="partly_guarded"]').waitFor();
  } },
  { name: "today-shared-english", route: "/", locale: "en", mock: { schedules: ALL_TROUBLES, "owner-notices": NOTICES, "approvals?": SALE }, open: (page) => page.locator('[data-kind="disputed"]').waitFor() },
  { name: "today-list-down", route: "/", mock: { schedules: shared("layout", {}), "owner-notices": { ...NOTICES, notices: [], order_lists_down: { kr: THEN, us: THEN } } }, open: (page) => page.locator('[data-kind="lists_down"]').waitFor() },
  { name: "today-notices-unread", route: "/", down: ["/owner-notices"], open: (page) => page.locator('[data-kind="unreadable"]').waitFor() },
  { name: "positions-owners", route: "/chart?symbol=KRX:005930", mock: { schedules: shared("layout", DISPUTED) }, open: async (page, phone) => { await dock(page, phone, "보유"); await page.getByText("10주 중 4주 지킴").first().waitFor(); } },
  { name: "start-outside", route: "/", mock: { schedules: shared("layout", { enabled: false }) }, open: async (page) => {
    await page.route("**/api/v1/schedules/shared/toggle", (route) => route.fulfill({ status: 409, json: OUTSIDE }));
    await page.getByRole("button", { name: /다시 시작$/ }).click();
    await page.getByRole("alertdialog", { name: "앱 밖에서도 거래되는 종목입니다" }).waitFor();
  } },
  { name: "today-english", route: "/", locale: "en" },
  { name: "shortcuts", route: "/", open: async (page) => { await page.keyboard.press("Shift+?"); await page.getByRole("dialog").waitFor(); } },
  { name: "chart", route: "/chart?symbol=KRX:005930" },
  { name: "chart-all-panes", route: "/chart?symbol=NASDAQ:AAPL", prefs: { "chart.studies": { averages: { on: true, periods: [20, 60, 120] }, bollinger: { on: true, period: 20 }, rsi: { on: true, period: 14 }, macd: { on: true, fast: 12 }, log: true } } },
  { name: "chart-english", route: "/chart?symbol=NASDAQ:AAPL", locale: "en" },
  { name: "chart-partial-range", route: "/chart?symbol=KRX:005930", prefs: { "chart.range": "10y" }, down: ["/market/bars/KRX/005930?start=2016", "/market/bars/KRX/005930?start=2017"], downWith: { code: "history_not_loaded", message: "needs 26 requests" }, open: (page) => page.locator("[data-partial]").waitFor() },
  { name: "chart-indicators", route: "/chart?symbol=KRX:005930", open: (page) => page.getByRole("button", { name: "지표" }).click() },
  { name: "chart-compare", route: "/chart?symbol=KRX:005930", open: async (page) => {
    await page.getByRole("button", { name: "비교", exact: true }).click();
    await page.getByRole("combobox", { name: "비교할 종목" }).fill("069500");
    await page.getByTestId("symbol-option-069500").click();
    await page.waitForTimeout(700);
  } },
  { name: "orders", route: "/chart?symbol=KRX:005930", open: (page, phone) => dock(page, phone, "주문") },
  { name: "fills", route: "/chart?symbol=KRX:005930", open: (page, phone) => dock(page, phone, "체결") },
  { name: "decisions", route: "/chart?symbol=KRX:005930", open: (page, phone) => dock(page, phone, "판단 기록") },
  { name: "ticket-filled", route: "/chart?symbol=KRX:005930", open: async (page, phone) => {
    await pane(page, phone, "주문");
    await page.getByRole("textbox", { name: "지정가" }).fill("183900");
    await page.getByRole("textbox", { name: "수량 (주)" }).fill("5");
    await page.getByRole("button", { name: "손실로 계산" }).click();
    await page.getByRole("textbox", { name: /잃어도 되는 금액/ }).fill("50000");
    await page.waitForTimeout(900);
  } },
  { name: "watch", route: "/chart?symbol=KRX:005930", prefs: { watchlist: [{ exchange: "NASDAQ", ticker: "NVDA" }, { exchange: "KRX", ticker: "069500" }] }, open: (page, phone) => pane(page, phone, "관심") },
  { name: "ai", route: "/chart?symbol=KRX:005930", open: (page, phone) => pane(page, phone, "AI") },
  { name: "ai-search-setup", route: "/", open: async (page, phone) => { await pane(page, phone, "AI"); await page.getByRole("button", { name: /^뉴스 검색/ }).click(); await page.waitForTimeout(400); } },
  { name: "ai-running", route: "/", mock: AGENT_MOCK, open: async (page, phone) => {
    await page.route("**/api/v1/copilot/stream", () => {});
    await ask(page, phone);
  } },
  { name: "ai-news", route: "/chart?symbol=KRX:005930", mock: AGENT_MOCK, open: async (page, phone) => { await ask(page, phone); await page.getByRole("region", { name: "출처" }).waitFor(); } },
  { name: "ai-changes", route: "/", mock: { ...AGENT_MOCK, "copilot/stream": CHANGES_ANSWER }, open: async (page, phone) => { await ask(page, phone); await page.getByTestId("change-set").waitFor(); } },
  { name: "ai-history", route: "/", mock: AGENT_MOCK, open: async (page, phone) => { await pane(page, phone, "AI"); await page.getByRole("button", { name: "저장된 대화" }).click(); await page.waitForTimeout(400); } },
  { name: "ai-alerts", route: "/", mock: AGENT_MOCK, open: async (page, phone) => { await pane(page, phone, "AI"); await page.getByRole("tab", { name: /^감시/ }).click(); await page.waitForTimeout(300); } },
  { name: "ai-alert-form", route: "/", mock: AGENT_MOCK, open: async (page, phone) => {
    await pane(page, phone, "AI");
    await page.getByRole("tab", { name: /^감시/ }).click();
    await page.getByRole("button", { name: "새 감시" }).click();
    await page.getByRole("radio", { name: "시각" }).check({ force: true });
  } },
  { name: "orders-unconfirmed", route: "/chart?symbol=KRX:005930", mock: { "orders?": UNCONFIRMED }, open: (page, phone) => dock(page, phone, "주문") },
  { name: "cancel-stop-dialog", route: "/chart?symbol=KRX:005930", mock: { "orders?": OPEN_STOP }, open: async (page, phone) => { await dock(page, phone, "주문"); await page.getByRole("button", { name: "취소", exact: true }).first().click(); await page.getByRole("alertdialog", { name: "손절을 취소할까요?" }).waitFor(); } },
  { name: "resolve-dialog", route: "/chart?symbol=KRX:005930", mock: { "orders?": UNCONFIRMED }, open: async (page, phone) => { await dock(page, phone, "주문"); await page.getByTestId("resolve-order-btn").first().click(); } },
  { name: "halt-dialog", route: "/", open: (page) => page.getByTestId("kill-switch-trigger").click() },
  { name: "search", route: "/", open: async (page, phone) => {
    if (phone) await page.getByRole("button", { name: "종목 검색" }).click();
    await page.getByTestId("global-symbol-search").fill("삼성");
    await page.getByTestId("symbol-option-005930").waitFor();
  } },
  { name: "closed-panels", route: "/chart?symbol=KRX:005930", prefs: { frame: { paneOpen: false, paneTab: "order", paneWidth: 340, dockOpen: false, dockTab: "positions", dockHeight: 260 } } },
  { name: "strategies", route: "/strategies" },
  { name: "strategies-picked", route: "/strategies", open: async (page) => {
    const picks = page.locator('table input[type="checkbox"]:not([disabled])');
    await picks.first().waitFor();
    for (let index = 0; index < Math.min(2, await picks.count()); index += 1) await picks.nth(index).check();
  } },
  { name: "strategies-no-match", route: "/strategies", open: (page) => page.getByRole("searchbox", { name: "전략 검색" }).fill("없는 전략") },
  { name: "strategies-delete", route: "/strategies", open: async (page) => {
    await page.getByRole("button", { name: / 삭제$/ }).first().click();
    // Delete for an idle strategy, a link to pause for a running one.
    const dialog = page.getByRole("alertdialog");
    await dialog.getByRole("button", { name: "삭제", exact: true }).or(dialog.getByRole("link", { name: "운용 탭 열기" })).waitFor();
  } },
  { name: "strategies-server-down", route: "/strategies", offline: true },
  { name: "strategies-english", route: "/strategies", locale: "en" },
  { name: "strategy-new", route: "/strategies/new" },
  { name: "strategy-new-read", route: "/strategies/new", open: async (page) => {
    await page.getByTestId("sentence-input").fill("코스피200 ETF가 200일선 위일 때만 보유, 보름달이면 두 배");
    await page.getByTestId("read-sentence").click();
    await page.getByTestId("not-understood").waitFor();
    await page.waitForTimeout(900);
  } },
  { name: "strategy-new-library", route: "/strategies/new", open: async (page) => {
    await page.getByRole("tab", { name: /모음에서/ }).click();
    await page.getByTestId("preset-us-nvda-breakout-spy-filter").click();
    await page.waitForTimeout(900);
  } },
  { name: "strategy-new-questions", route: "/strategies/new?exchange=NASDAQ&ticker=NVDA&technique=martingale" },
  { name: "strategy-blank", route: "/strategies/new", open: blankStrategy },
  { name: "strategy-built", route: "/strategies/new", open: async (page) => {
    await blankStrategy(page);
    for (const [button, start] of [["사는 조건 추가", "start-buy-rsi"], ["파는 조건", "start-sell-rsi"]]) {
      if (!(await page.getByRole("button", { name: button }).isVisible())) await page.getByRole("button", { name: "문장", exact: true }).click();
      await page.getByRole("button", { name: button }).click();
      await page.getByTestId(start).click();
    }
    await page.getByRole("button", { name: "모든 설정", exact: true }).first().click();
    await page.getByTestId("block-settings").waitFor();
    await page.waitForTimeout(1500);
  } },
  ...(STRATEGY ? ["rule", "test", "run"].map((tab) => ({ name: `strategy-${tab}`, route: `/strategies/${STRATEGY}?tab=${tab}` })) : []),
  ...(STRATEGY ? [
    { name: "test-assumptions", route: `/strategies/${STRATEGY}?tab=test`, open: (page) => page.getByTestId("assumptions").getByRole("button", { name: "바꾸기" }).click() },
    { name: "test-trust", route: `/strategies/${STRATEGY}?tab=test`, open: async (page) => {
      await page.locator("#map").scrollIntoViewIfNeeded();
      // Each press renames its button, so the first one left is always the next to press.
      const choose = page.getByRole("button", { name: "값 직접 고르기" });
      while (await choose.count()) await choose.first().click();
    } },
    { name: "test-trades", route: `/strategies/${STRATEGY}?tab=test`, open: (page) => page.getByText("더 많은 통계").click() },
    { name: "run-edit", route: `/strategies/${STRATEGY}?tab=run`, open: async (page) => {
      const edit = page.getByRole("button", { name: "일정 바꾸기" });
      if (await edit.count()) await edit.first().click();
    } },
    ...[["disputed", DISPUTED, "알 수 없는 6주는"], ["being-checked", { notices: ["sale_waits:KRX:005930"], holdings: [share("KRX:005930", "10", "0", "account_changed")] }, "이유를 알 때까지"], ["not-its-own", {}, "이 전략이 사지 않았으므로"], ["given-up", { notices: ["sale_given_up:KRX:005930"], holdings: [share("KRX:005930", "10", "10", null)] }, "내일까지 다시 내지 않습니다"]].map(([name, patch, words]) => ({
      name: `run-shares-${name}`, route: `/strategies/${STRATEGY}?tab=run`, mock: { schedules: shared(STRATEGY, patch) }, open: async (page) => { await page.getByTestId("guarded-shares").getByText(words).first().waitFor(); await page.getByTestId("guarded-shares").scrollIntoViewIfNeeded(); } })),
    { name: "run-own-shares", route: `/strategies/${STRATEGY}?tab=run`, mock: { schedules: shared(STRATEGY, DISPUTED) }, open: async (page) => {
      await page.getByRole("button", { name: "내 주식 수 알려주기" }).click();
      await page.getByRole("button", { name: "산 수 그대로 10주" }).click();
      await page.getByTestId("own-shares-effect").waitFor();
    } },
    { name: "compare", route: `/strategies/compare?ids=${STRATEGY}` },
  ] : []),
  { name: "compare-empty", route: "/strategies/compare" },
  { name: "race", route: "/strategies/race" },
  { name: "race-new", route: "/strategies/race", open: async (page) => {
    const another = page.getByRole("button", { name: "새 경주" });
    if (await another.count()) await another.click();
    await page.locator("summary", { hasText: "운용으로 넘기는 조건" }).click();
  } },
  { name: "old-studio-link", route: "/studio?stock=AAPL", open: (page) => page.waitForURL(/\/strategies\/new\?stock=AAPL/) },
  { name: "old-guru-link", route: "/gurus", open: (page) => page.waitForURL(/\/discover\?tab=people/) },
  { name: "server-down", route: "/chart?symbol=KRX:005930", offline: true },
  { name: "discover", route: "/discover" },
  { name: "discover-scanning", route: "/discover", patch: { "/radar/briefing": (briefing) => ({ ...briefing, is_scanning: true, progress: { scope: "kr", done: 31, total: 90, eta_seconds: 260 } }) }, open: (page) => page.getByRole("progressbar", { name: "검색 진행률" }).waitFor() },
  { name: "discover-first-scan", route: "/discover", patch: { "/radar/briefing": (briefing) => ({ ...briefing, scan: null, signals: [], total_signals: 0, is_scanning: true, progress: { scope: "tier1", done: 2, total: 35, eta_seconds: null } }) } },
  { name: "discover-english", route: "/discover", locale: "en" },
  { name: "discover-evidence", route: "/discover", open: async (page) => {
    const row = page.getByRole("main").locator("tbody tr").first();
    if (await row.count()) await row.locator("td").nth(1).click();
    await page.waitForTimeout(700);
  } },
  { name: "discover-rank", route: "/discover?tab=rank", open: async (page) => {
    await page.getByRole("button", { name: /많이 찾는 종목/ }).click();
    await page.getByTestId("run-rank").click();
    await page.waitForTimeout(900);
  } },
  { name: "discover-rank-kept", route: "/discover?tab=rank", prefs: { "rank.form": { market: "us", lists: { kr: [], us: ["AAPL", "NVDA", "MSFT"].map((ticker) => ({ exchange: "NASDAQ", ticker })) }, factors: { momentum: 126 } } }, open: (page) => page.getByText("3 / 50").waitFor() },
  { name: "discover-people", route: "/discover?tab=people" },
  { name: "discover-us-filings", route: "/discover?tab=people&source=us", answers: { "/smart-money/form4": FORM4, "/smart-money/time-machine": REPLAY }, open: async (page) => {
    await page.getByText("A Rather Long Insider Name").first().click();
    await page.getByTestId("replay-return").waitFor();
  } },
  { name: "discover-kr-filings", route: "/discover?tab=people&source=kr" },
  { name: "discover-server-down", route: "/discover", offline: true },
  { name: "settings", route: "/settings" },
  { name: "settings-limits-dialog", route: "/settings?tab=limits", open: async (page) => {
    await page.getByLabel("한 종목 비중").fill("45");
    await page.getByTestId("limits-save").click();
    await page.getByRole("alertdialog").waitFor();
  } },
  ...["risk", "night", "alerts", "ai", "display"].map((tab) => ({ name: `settings-${tab}`, route: `/settings?tab=${tab}` })),
  ...["limits", "night", "alerts"].map((tab) => ({ name: `settings-${tab}-english`, route: `/settings?tab=${tab}`, locale: "en" })),
  { name: "settings-night-lower", route: "/settings?tab=night", open: (page) => page.getByRole("button", { name: "일정 추가" }).scrollIntoViewIfNeeded() },
  { name: "settings-ai-provider", route: "/settings?tab=ai", open: (page) => page.getByTestId("open-provider-anthropic").click() },
  { name: "settings-server-down", route: "/settings?tab=night", offline: true },
];

function halted(active) {
  return (status) => ({ ...status, kill_switch: { ...status.kill_switch, active, reason: active ? "operator-halt" : "operator-resume" } });
}

async function blankStrategy(page) {
  await page.getByRole("tab", { name: "빈 전략" }).click();
  await page.getByTestId("blank-069500").click();
  await page.getByTestId("rule-outline").waitFor({ state: "attached" });
  await page.waitForTimeout(600);
}

async function dock(page, phone, tab) {
  if (phone) await page.getByRole("button", { name: "계좌·주문" }).click();
  await page.getByTestId("dock").getByRole("tab", { name: new RegExp(`^${tab}`) }).click();
  await page.waitForTimeout(500);
}

async function pane(page, phone, tab) {
  if (phone) await page.getByRole("button", { name: "주문서", exact: true }).click();
  else if (!(await page.getByTestId("right-pane").isVisible())) await page.getByTestId("toggle-pane").click();
  await page.getByTestId("right-pane").getByRole("tab", { name: new RegExp(`^${tab}`) }).click();
  await page.waitForTimeout(700);
}

async function ask(page, phone) {
  await pane(page, phone, "AI");
  await page.getByRole("button", { name: "새 대화" }).click();
  await page.getByLabel("AI에게 보낼 말").fill("삼성전자 최근 뉴스를 찾아서 정리하고 68,000원 아래로 가면 알려 줘");
  await page.keyboard.press("Enter");
  await page.waitForTimeout(700);
}

/** Runs in the page. Returns one line per defect. */
function findDefects() {
  const problems = [];
  const root = document.scrollingElement;
  if (root.scrollWidth > innerWidth + 1) problems.push(`page scrolls sideways: ${root.scrollWidth} > ${innerWidth}`);

  const modal = document.querySelector('[role="alertdialog"], dialog[open]');
  const selector = 'button, a[href], input, select, textarea, [role="tab"], [role="switch"], summary';
  const describe = (element) => {
    const text = (element.getAttribute("aria-label") || element.innerText || element.id || element.tagName).trim().replace(/\s+/g, " ").slice(0, 40);
    return `${element.tagName.toLowerCase()} "${text}"`;
  };
  const scrolls = (style, axis) => /auto|scroll/.test(style[axis]);

  for (const element of document.querySelectorAll(selector)) {
    if (modal && !modal.contains(element)) continue;
    // Canvases lay out their own controls, and inert ones cannot be used.
    if (element.closest(".react-flow, .tv-lightweight-charts, [inert], nextjs-portal")) continue;
    const style = getComputedStyle(element);
    if (element.closest(".sr-only") || element.classList.contains("sr-only") || element.classList.contains("sl-skip")) continue;
    // Content of a closed <details> still has a box.
    if (!element.checkVisibility()) continue;
    if (style.visibility === "hidden" || style.pointerEvents === "none" || element.getClientRects().length === 0) continue;
    let box = element.getBoundingClientRect();
    if (box.width < 2 || box.height < 2) continue;

    if (/^(BUTTON|A)$/.test(element.tagName) && style.overflow !== "visible" && element.scrollWidth > element.clientWidth + 1 && style.textOverflow !== "ellipsis") {
      problems.push(`text cut inside ${describe(element)}`);
    }

    // Walk up: an ancestor that hides overflow without scrolling cuts what sticks out of it.
    let clipped = null;
    let scrolledAway = false;
    for (let parent = element.parentElement; parent; parent = parent.parentElement) {
      const rule = getComputedStyle(parent);
      const frame = parent.getBoundingClientRect();
      for (const [axis, start, end] of [["overflowX", "left", "right"], ["overflowY", "top", "bottom"]]) {
        if (rule[axis] === "visible") continue;
        const outside = box[start] < frame[start] - 1.5 || box[end] > frame[end] + 1.5;
        if (!outside) continue;
        if (scrolls(rule, axis)) scrolledAway = true;
        else clipped = parent;
      }
      if (rule.position === "fixed") break;
    }
    if (scrolledAway) continue;
    if (clipped) {
      problems.push(`${describe(element)} is clipped by .${String(clipped.className).split(" ").slice(0, 2).join(".")}`);
      continue;
    }
    if (box.left < -1 || box.right > innerWidth + 1 || box.top < -1 || box.bottom > innerHeight + 1) {
      if (style.position === "fixed" || !element.closest("main")) problems.push(`${describe(element)} is outside the window`);
      continue;
    }
    // Something else answering at the center and near both ends means the control is covered.
    const y = box.top + box.height / 2;
    const covered = [box.left + 4, box.left + box.width / 2, box.right - 4].filter((x) => {
      const top = document.elementFromPoint(x, y);
      // An open menu may cover the screen, but never the top bar, where the halt button is.
      if (top?.closest("[data-popover]") && !element.closest("[data-popover]") && !element.closest("header")) return false;
      return top && top.tagName !== "NEXTJS-PORTAL" && top !== element && !element.contains(top) && !top.contains(element) && !top.closest("label")?.contains(element);
    });
    if (covered.length > 0) {
      const top = document.elementFromPoint(covered[0], y);
      problems.push(`${describe(element)} is covered by ${describe(top)}`);
    }
  }

  // On a phone the rows of a data table are cards. Anywhere else a column that needs sideways scrolling is as good as missing.
  if (innerWidth >= 760) for (const table of document.querySelectorAll("table")) {
    if (modal && !modal.contains(table)) continue;
    if (!table.checkVisibility() || table.closest(".sr-only, .react-flow, .tv-lightweight-charts, [inert]")) continue;
    const heads = [...table.querySelectorAll("thead tr:first-child > *")].filter((head) => head.getClientRects().length > 0);
    // A sticky last column covers what does not fit, instead of being pushed out itself.
    const pinned = heads.filter((head) => getComputedStyle(head).position === "sticky" && getComputedStyle(head).right !== "auto");
    let left = 0;
    let right = Math.min(innerWidth, ...pinned.map((head) => head.getBoundingClientRect().left));
    for (let parent = table.parentElement; parent; parent = parent.parentElement) {
      if (getComputedStyle(parent).overflowX === "visible") continue;
      const frame = parent.getBoundingClientRect();
      left = Math.max(left, frame.left);
      right = Math.min(right, frame.right);
    }
    for (const head of heads) {
      if (pinned.includes(head)) continue;
      const box = head.getBoundingClientRect();
      if (box.width > 2 && (box.right > right + 1.5 || box.left < left - 1.5)) problems.push(`column "${head.innerText.trim()}" of table "${table.getAttribute("aria-label") ?? ""}" is cut off`);
    }
  }
  return [...new Set(problems)];
}

async function selfTest(browser) {
  const page = await browser.newPage({ viewport: { width: 400, height: 300 } });
  const cases = [
    ["a button cut by its panel", '<div style="width:80px;overflow:hidden"><button style="width:120px">Submit</button></div>', /clipped/],
    ["a button under a layer", '<button style="position:absolute;top:0;left:0">Submit</button><div style="position:absolute;top:0;left:0;width:200px;height:50px;background:white">x</div>', /covered/],
    ["a page wider than the window", '<div style="width:900px;height:10px"></div>', /sideways/],
    ["text cut inside a button", '<button style="width:40px;overflow:hidden;white-space:nowrap">A long label</button>', /text cut/],
    ["a column cut off by its scroll box", `<div style="width:200px;overflow:auto"><table><thead><tr><th style="min-width:150px">Name</th><th style="min-width:150px">Expected</th></tr></thead></table></div>`, /column "Expected" .* cut off/, 1280],
    ["a column under the sticky last one", `<div style="width:240px;overflow:auto"><table><thead><tr><th style="min-width:150px">Name</th><th style="min-width:80px">Expected</th><th style="min-width:80px;position:sticky;right:0">Actions</th></tr></thead></table></div>`, /column "Expected" .* cut off/, 1280],
    ["a table that fits", '<div style="width:400px;overflow:auto"><table><thead><tr><th style="min-width:150px">Name</th><th style="min-width:80px;position:sticky;right:0">Actions</th></tr></thead></table></div>', null, 1280],
    ["a raw code", "<p>needs_user_approval</p>", /needs_user_approval/],
    ["a clean page", '<div style="width:300px;height:80px;overflow:auto"><button>Submit</button></div>', null],
  ];
  let failed = 0;
  for (const [name, html, expected, width = 400] of cases) {
    await page.setViewportSize({ width, height: 300 });
    await page.setContent(`<body style="margin:0">${html}</body>`);
    const found = [...await page.evaluate(findDefects), ...await page.evaluate(RAW_TEXT)];
    const ok = expected ? found.some((line) => expected.test(line)) : found.length === 0;
    console.log(`${ok ? "ok  " : "FAIL"} ${name}${ok ? "" : `: ${JSON.stringify(found)}`}`);
    if (!ok) failed += 1;
  }
  return failed;
}

async function checkSize(browser, theme, width, height) {
  const phone = width < 760;
  const newContext = () => browser.newContext({ viewport: { width, height }, colorScheme: theme, locale: "ko-KR", hasTouch: phone, isMobile: phone, deviceScaleFactor: phone ? 2 : 1 });
  const context = await newContext();
  let failures = 0;
  for (const state of STATES) {
    if (ONLY && !ONLY.split(",").includes(state.name)) continue;
    // A clock belongs to the context, so it would move every state after this one.
    const own = state.clock ? await newContext() : null;
    const page = await (own ?? context).newPage();
    const problems = [];
    page.on("pageerror", (error) => problems.push(`page error: ${error.message.slice(0, 160)}`));
    await page.addInitScript(({ prefs, locale }) => {
      localStorage.clear();
      for (const [key, value] of Object.entries(prefs)) localStorage.setItem(`signalloom.${key}`, JSON.stringify(value));
      if (locale) localStorage.setItem("signalloom.locale", locale);
    }, { prefs: state.prefs ?? {}, locale: state.locale });
    for (const [part, json] of Object.entries(state.answers ?? {})) await page.route(`**/api/v1${part}*`, (route) => route.fulfill({ json }));
    for (const [part, change] of Object.entries(state.patch ?? {})) await page.route(`**/api/v1${part}*`, async (route) => {
      const answer = await route.fetch();
      await route.fulfill({ json: change(await answer.json()) });
    });
    for (const part of state.down ?? []) {
      await page.route((url) => `${url.pathname}${url.search}`.startsWith(`/api/v1${part}`), (route) => route.fulfill({ status: state.downWith ? 409 : 503, json: state.downWith ?? { code: "backend_unreachable", message: "down" } }));
    }
    if (state.clock) await page.clock.setFixedTime(new Date(state.clock));
    if (state.offline) await page.route("**/api/v1/**", (route) => route.fulfill({ status: 503, json: { code: "down", message: "서버가 응답하지 않습니다" } }));
    for (const [path, body] of Object.entries(state.mock ?? {})) {
      await page.route((url) => `${url.pathname}${url.search}`.startsWith(`/api/v1/${path}`), (route) => route.fulfill(typeof body === "string" ? { contentType: "application/x-ndjson", body } : { json: body }));
    }
    try {
      await page.goto(`${BASE}${state.route}`, { waitUntil: "load" });
      await page.waitForTimeout(1500);
      await state.open?.(page, phone);
      await page.waitForTimeout(250);
      problems.push(...await page.evaluate(findDefects));
      if (state.locale !== "en") problems.push(...(await page.evaluate(RAW_TEXT)).map((found) => `raw text, ${found}`));
    } catch (error) {
      problems.push(`could not reach the state: ${error.message.split("\n")[0]}`);
    }
    if (await page.getByTestId("panel-error-boundary").count()) problems.push("a region crashed");
    if (SHOTS) await page.screenshot({ path: path.join(SHOTS, `${state.name}-${width}-${theme}.png`) });
    console.log([`${problems.length ? "FAIL" : "ok  "} ${state.name} ${width}x${height} ${theme}`, ...problems.map((problem) => `       ${problem}`)].join("\n"));
    failures += problems.length;
    await page.unrouteAll({ behavior: "ignoreErrors" });
    await page.close();
    await own?.close();
  }
  await context.close();
  return failures;
}

const browser = await chromium.launch({ channel: "chrome", headless: true });
let failures = 0;
if (process.argv.includes("--self-test")) {
  failures = await selfTest(browser);
} else {
  if (SHOTS) await mkdir(SHOTS, { recursive: true });
  // One window size at a time per theme would take minutes, so the sizes run side by side.
  for (const theme of THEMES) {
    const counts = await Promise.all(SIZES.map(([width, height]) => checkSize(browser, theme, width, height)));
    failures += counts.reduce((sum, count) => sum + count, 0);
  }
}
await browser.close();
console.log(failures ? `${failures} layout problems` : "No layout problems");
process.exitCode = failures ? 1 : 0;
