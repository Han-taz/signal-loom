import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { SettingsTab } from "@/components/settings/settings-tabs";
import { SettingsScreen } from "@/components/settings/SettingsScreen";
import type { RiskLimitsResponse } from "@/lib/risk-schemas";
import { json, NOW, type Handler } from "@/test/fake-server";
import { renderApp } from "@/test/render-app";
import { LIMITS, MACRO_EVENT, nightGuard, screenServer } from "@/test/screens";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  document.documentElement.removeAttribute("data-theme");
  document.documentElement.removeAttribute("data-market-palette");
});

function open(tab: SettingsTab, handle?: Handler, locale: "ko" | "en" = "ko") {
  const user = userEvent.setup();
  const server = screenServer(handle);
  renderApp(<SettingsScreen initialTab={tab} />, { client: server.client, path: "/settings", frame: "bar", locale });
  return { user, server };
}
const main = () => within(screen.getByRole("main"));

describe("위험 한도", () => {
  const withKrw = (value: string): RiskLimitsResponse => ({ ...LIMITS, has_override: true, active: { ...LIMITS.active, max_order_notional_krw: value } });

  it("needs a reason to loosen, and shows the new limit only after the server confirms", async () => {
    let current = LIMITS;
    let release = () => {};
    const { user, server } = open("limits", async (path, init) => {
      if (path !== "/risk/limits") return undefined;
      if (init?.method === "POST") {
        await new Promise<void>((resolve) => { release = resolve; });
        current = { ...withKrw("2500000"), audit_history: [{ audit_id: "a1", mode: "paper", changed_at_utc: NOW, action: "update", loosened: true, reason: "분산 전략 시험", before_config: LIMITS.active, after_config: withKrw("2500000").active, changed_fields: ["max_order_notional_krw"] }] };
      }
      return current;
    });
    const field = await screen.findByLabelText("한 번에 사는 금액 (국내)");
    expect(screen.getByTestId("limits-save")).toBeDisabled();
    await user.clear(field);
    await user.type(field, "2500000");
    await user.click(screen.getByTestId("limits-save"));
    const dialog = await screen.findByRole("alertdialog");
    expect(dialog).toHaveTextContent("1,000,000원 → 2,500,000원 느슨해짐");
    const confirm = screen.getByTestId("confirm-dialog-confirm");
    expect(confirm).toBeDisabled();
    await user.type(within(dialog).getByLabelText(/이유 \(필수/), "abc");
    expect(confirm).toBeDisabled();
    await user.type(within(dialog).getByLabelText(/이유 \(필수/), "d");
    await user.click(confirm);
    expect(server.sent("/risk/limits").map(({ body }) => body)).toEqual([{ max_order_notional_krw: "2500000", reason: "abcd" }]);
    expect(screen.getByTestId("active-max_order_notional_krw")).toHaveTextContent("1,000,000원");
    release();
    await waitFor(() => expect(screen.getByTestId("active-max_order_notional_krw")).toHaveTextContent("2,500,000원"));
    expect(screen.getByRole("row", { name: /분산 전략 시험/ })).toHaveTextContent("한 번에 사는 금액 (국내) 1,000,000원 → 2,500,000원");
  });

  it("tightens without a reason, in percent, and sends only what changed", async () => {
    const { user, server } = open("limits", (path) => path === "/risk/limits" ? LIMITS : undefined);
    const field = await screen.findByLabelText("최고점 대비 하락");
    expect(field).toHaveValue("10");
    await user.clear(field);
    await user.type(field, "4.5");
    await user.click(screen.getByTestId("limits-save"));
    await user.click(await screen.findByTestId("confirm-dialog-confirm"));
    await waitFor(() => expect(server.sent("/risk/limits")[0]?.body).toEqual({ max_drawdown_pct: "0.045", reason: "" }));
  });

  it("refuses values that are not a number or pass the ceiling", async () => {
    const { user } = open("limits");
    const field = await screen.findByLabelText("하루 손실");
    fireEvent.change(field, { target: { value: "20.01" } });
    expect(screen.getByRole("alert")).toHaveTextContent("최대를 넘었습니다");
    expect(screen.getByTestId("limits-save")).toBeDisabled();
    fireEvent.change(field, { target: { value: "0" } });
    expect(screen.getByRole("alert")).toHaveTextContent("0보다 큰 숫자");
    await user.click(screen.getByRole("button", { name: "입력 취소" }));
    expect(field).toHaveValue("3");
  });

  it("undoes the last change, asking for a reason when that loosens a limit", async () => {
    const tight = { ...LIMITS.active, max_order_notional_krw: "500000" };
    const entry = { audit_id: "a1", mode: "paper", action: "update", before_config: LIMITS.active, after_config: tight, loosened: false, reason: "", changed_at_utc: NOW, changed_fields: ["max_order_notional_krw"] };
    const { user, server } = open("limits", (path) => path === "/risk/limits" ? { ...LIMITS, active: tight, has_override: true, audit_history: [entry] } : undefined);
    await user.click(await screen.findByTestId("limits-undo"));
    const dialog = await screen.findByRole("alertdialog");
    expect(dialog).toHaveTextContent("마지막 변경을 되돌립니다");
    expect(dialog).toHaveTextContent("500,000원 → 1,000,000원 느슨해짐");
    expect(screen.getByTestId("confirm-dialog-confirm")).toBeDisabled();
    await user.type(within(dialog).getByLabelText(/이유 \(필수/), "잘못 바꿈");
    await user.click(screen.getByTestId("confirm-dialog-confirm"));
    await waitFor(() => expect(server.sent("/risk/limits")[0]?.body).toEqual({ max_order_notional_krw: "1000000", reason: "잘못 바꿈" }));
  });

  it.each([[true, "정규장이 아닐 때와 전체 정지 중에 막힙니다"], [false, "전체 정지 중에만 막힙니다"]])("says what blocks sells, with market hours enforced: %s", async (enforced, text) => {
    open("limits", (path) => path === "/risk/limits" ? { ...LIMITS, active: { ...LIMITS.active, enforce_market_hours: enforced } } : undefined);
    expect(await screen.findByText(new RegExp(text))).toBeVisible();
  });

  it("keeps a draft when an account refresh arrives", async () => {
    const { user } = open("limits");
    const field = await screen.findByLabelText("하루 손실");
    fireEvent.change(field, { target: { value: "5" } });
    await user.click(screen.getByTestId("limits-save"));
    await user.click(within(await screen.findByRole("alertdialog")).getByRole("button", { name: "취소" }));
    expect(field).toHaveValue("5");
  });

  it("treats restoring looser defaults as loosening", async () => {
    const { user, server } = open("limits", (path, init) => path === "/risk/limits" ? withKrw("500000") : path === "/risk/limits/reset" && init?.method === "POST" ? LIMITS : undefined);
    await user.click(await screen.findByTestId("limits-restore"));
    const dialog = await screen.findByRole("alertdialog");
    expect(dialog).toHaveTextContent("500,000원 → 1,000,000원 느슨해짐");
    expect(screen.getByTestId("confirm-dialog-confirm")).toBeDisabled();
    await user.type(within(dialog).getByLabelText(/이유 \(필수/), "시험 끝남");
    await user.click(screen.getByTestId("confirm-dialog-confirm"));
    await waitFor(() => expect(server.sent("/risk/limits/reset")[0]?.body).toEqual({ reason: "시험 끝남" }));
  });

  it("keeps the dialog and the old limit when the server refuses", async () => {
    const { user } = open("limits", (path, init) => path === "/risk/limits" && init?.method === "POST" ? json({ code: "risk_limit_validation_error", message: "over the ceiling", detail: [] }, 422) : undefined);
    fireEvent.change(await screen.findByLabelText("하루 손실"), { target: { value: "2" } });
    await user.click(screen.getByTestId("limits-save"));
    await user.click(await screen.findByTestId("confirm-dialog-confirm"));
    expect(await within(screen.getByRole("alertdialog")).findByRole("alert")).toHaveTextContent("한도 값을 저장할 수 없습니다");
    expect(screen.getByTestId("active-max_daily_loss_pct")).toHaveTextContent("3%");
  });

  it("resets the peak only with a reason and a warning about blocked buys", async () => {
    const { user, server } = open("limits", (path) => path === "/risk/hwm/reset" ? { balances: {}, positions: [] } : undefined);
    await user.click(await screen.findByTestId("peak-reset-KRW"));
    const dialog = await screen.findByRole("alertdialog");
    expect(dialog).toHaveTextContent("막힌 매수도 풀리므로");
    expect(screen.getByTestId("confirm-dialog-confirm")).toBeDisabled();
    await user.type(within(dialog).getByLabelText(/이유 \(필수/), "100만원 출금");
    await user.click(screen.getByTestId("confirm-dialog-confirm"));
    await waitFor(() => expect(server.sent("/risk/hwm/reset")[0]?.body).toEqual({ currency: "KRW", reason: "100만원 출금" }));
    expect(await screen.findByText("서버가 최고점을 다시 잡았습니다.")).toBeVisible();
  });
});

describe("위험 점검", () => {
  const impact = (ticker: string, total: string) => ({ symbol: { exchange: "KRX", ticker }, name_ko: ticker, name_en: ticker, theme_id: "unclassified", leverage_factor: "2", underlying_currency: "USD", current_value_krw: "1000", equity_shock_pct: "0", fx_shock_pct: "0", equity_shock_krw: "0", fx_shock_krw: "0", total_pnl_krw: total, total_pnl_pct: "-0.1" });
  const scenario = (id: string, title: string, ticker: string) => ({ scenario_id: id, title_ko: title, title_en: title, subtitle_ko: `${title} 설명`, subtitle_en: "", historical_ref: "", fx_shock_pct: "0.05", total_equity_before_krw: "1", total_equity_after_krw: "15840000", equity_shock_krw: "-5000000", fx_shock_krw: "840000", total_pnl_krw: "-4160000", total_pnl_pct: "-0.2080", cash_buffer_krw: "0", cash_buffer_pct: "0", position_impacts: [], top_vulnerable: [impact(ticker, "-300")] });
  const REPORT = {
    as_of_utc: NOW, mode: "paper", health_status: "danger", health_summary_ko: "위험합니다", health_summary_en: "Risky", fx_rate_usdkrw: "1380", fx_rate_source: "default_fallback", total_equity_krw: "20000000", total_cash_krw: "3000000", cash_ratio_pct: "0.15",
    unhedged_usd_exposure_krw: "1", unhedged_usd_ratio_pct: "0.5", leveraged_exposure_krw: "0", leveraged_ratio_pct: "0", worst_scenario_id: "b", worst_scenario_pnl_krw: "-1", worst_scenario_pnl_pct: "-0.28",
    scenarios: [scenario("a", "코로나", "000001"), scenario("b", "반도체 겨울", "000002")],
    theme_exposures: [{ theme_id: "semiconductors_ai", label_ko: "반도체", label_en: "Chips", value_krw: "1", weight_pct: "0.456", symbols: ["KRX:000660"], is_concentrated: true }],
    correlated_pairs: [{ symbol_a: "KRX:000660", name_a_ko: "하이닉스", symbol_b: "NASDAQ:NVDA", name_b_ko: "엔비디아", correlation: "0.82", overlap_days: 55, cross_border: true, combined_weight_pct: "0.31", warning_ko: "함께 흔들립니다", warning_en: "" }],
    correlation_window_days: 60, correlation_min_overlap_days: 20, warnings_ko: [], warnings_en: [],
  };

  it("opens on the worst crash, switches to another, and shows concentration", async () => {
    const { user } = open("risk", (path) => path === "/risk/xray" ? REPORT : undefined);
    const weakest = await screen.findByTestId("weakest-positions");
    expect(weakest).toHaveTextContent("반도체 겨울: 가장 많이 잃는 종목");
    expect(weakest).toHaveTextContent("2배 상품, 국내 상장이지만 달러 자산");
    expect(screen.getByRole("row", { name: /코로나/ })).toHaveTextContent("-5,000,000원+840,000원-4,160,000원-20.80%");
    await user.click(screen.getByText("코로나"));
    expect(screen.getByTestId("weakest-positions")).toHaveTextContent("000001");
    expect(screen.getByRole("row", { name: /반도체 45.6% 쏠림/ })).toBeVisible();
    expect(screen.getByRole("row", { name: /하이닉스 · 엔비디아/ })).toHaveTextContent("82%");
    expect(screen.getByText(/환율을 읽지 못해 1380원으로 계산/)).toBeVisible();
    expect(screen.getByTestId("risk-shield-status")).toHaveTextContent("높음");
  });
});

describe("야간 보호", () => {
  it("flips the switch, here and in the top bar, only after the server confirms", async () => {
    let on = false;
    let fail = true;
    const { user, server } = open("night", (path, init) => {
      if (path !== "/risk/sleep-mode") return undefined;
      if (init?.method === "POST") {
        if (fail) return json({ detail: "database is locked" }, 503);
        on = JSON.parse(String(init.body)).enabled;
      }
      return nightGuard(on);
    });
    const toggle = await screen.findByRole("switch", { name: "야간 보호" });
    await user.click(toggle);
    expect(await screen.findByRole("alert")).toHaveTextContent("지금은 이 기능을 쓸 수 없다고");
    expect(toggle).toHaveAttribute("aria-checked", "false");
    fail = false;
    await user.click(toggle);
    await waitFor(() => expect(toggle).toHaveAttribute("aria-checked", "true"));
    await waitFor(() => expect(screen.getByTestId("sleep-mode-pill")).toHaveTextContent("대기"));
    expect(server.sent("/risk/sleep-mode").at(-1)?.body).toMatchObject({ enabled: true, buy_size_multiplier: "0.50" });
    expect(screen.getByText(/매도는 막지 않지만, 정규장이 아니거나 전체 정지 중이면/)).toBeVisible();
  });

  it("saves the buy share as it reads, without touching the switch", async () => {
    const { user, server } = open("night", (path) => path === "/risk/sleep-mode" ? nightGuard(true) : undefined);
    const share = await screen.findByLabelText("보호 시간의 새 매수");
    expect(within(share).getByRole("option", { selected: true })).toHaveTextContent("원래 수량의 50%만 사기");
    await user.selectOptions(share, "모두 막기");
    await user.click(screen.getByRole("button", { name: "설정 저장" }));
    await waitFor(() => expect(server.sent("/risk/sleep-mode")[0]?.body).toMatchObject({ enabled: true, action_policy: "block_all", buy_size_multiplier: "0", digest_hour_kst: 7 }));
  });

  it("refuses the same start and end", async () => {
    const { user, server } = open("night");
    await user.selectOptions(await screen.findByLabelText("보호 시간"), "custom_kst");
    fireEvent.change(screen.getByLabelText("끝 (서울 시각)"), { target: { value: "23:00" } });
    await user.click(screen.getByRole("button", { name: "설정 저장" }));
    expect(screen.getByRole("alert")).toHaveTextContent("같으면 안 됩니다");
    expect(server.sent("/risk/sleep-mode")).toHaveLength(0);
  });

  it.each([[false, {}, "야간 보호가 꺼져 있어 안 막음"], [true, {}, "미국 매수 막음"], [true, { target_markets: "all_markets" }, "매수 막음"], [true, { macro_blackout_enabled: false }, "발표 전후 막기를 꺼서 안 막음"]] as const)("says whether an event really blocks buys (guard on: %s, %o)", async (on, patch, text) => {
    const guard = nightGuard(on);
    open("night", (path) => path === "/risk/sleep-mode" ? { ...guard, config: { ...guard.config, ...patch } } : undefined);
    expect(await screen.findByRole("row", { name: /미국 기준금리 결정/ })).toHaveTextContent(text);
  });

  it("warns when the built-in releases ran out, also in the top bar", async () => {
    open("night", (path) => path === "/risk/sleep-mode" ? nightGuard(true, { calendar_health: "stale_or_empty" }) : undefined);
    expect(await screen.findByRole("alert")).toHaveTextContent("자동으로 막히지 않습니다");
    expect(await screen.findByTestId("night-calendar-old")).toBeVisible();
  });

  it("lists every coming event in Seoul time, and turns off, adds and deletes them", async () => {
    const mine = { ...MACRO_EVENT, event_id: "custom-1", kind: "CUSTOM", title: "실적 발표", source: "custom" };
    const { user, server } = open("night", (path, init) => {
      if (path === "/risk/sleep-mode") return { ...nightGuard(), events: [MACRO_EVENT, mine] };
      if (path === "/risk/sleep-mode/events") return MACRO_EVENT;
      return init?.method === "DELETE" ? new Response(null, { status: 204 }) : undefined;
    });
    expect(await screen.findByRole("row", { name: /미국 기준금리 결정/ })).toHaveTextContent("1. 28. (목) 04:00");
    await user.click(screen.getByRole("button", { name: "미국 기준금리 결정 (FOMC) 막지 않기" }));
    await waitFor(() => expect(server.sent("/risk/sleep-mode/events")[0]?.body).toEqual({ event_id: "builtin-fomc", enabled: false }));
    expect(screen.queryByRole("button", { name: "미국 기준금리 결정 (FOMC) 지우기" })).toBeNull();

    await user.type(screen.getByLabelText("일정 이름"), "엔비디아 실적");
    fireEvent.change(screen.getByLabelText("발표 시각 (서울)"), { target: { value: "2027-02-25T06:20" } });
    await user.click(screen.getByRole("button", { name: "일정 추가" }));
    await waitFor(() => expect(server.sent("/risk/sleep-mode/events")[1]?.body).toMatchObject({ title: "엔비디아 실적", scheduled_at_utc: "2027-02-24T21:20:00.000Z", pre_minutes: 30, post_minutes: 60 }));
    await user.click(screen.getByRole("button", { name: "실적 발표 지우기" }));
    await waitFor(() => expect(server.calls.some(({ path, method }) => method === "DELETE" && path === "/risk/sleep-mode/events/custom-1")).toBe(true));
  });
});

describe("알림", () => {
  it.each([
    [{ sent: false, channel_count: 0 }, /보내지 않았습니다. 서버에 설정된 알림 채널이 없습니다/],
    [{ sent: true, channel_count: 2 }, /채널 2곳으로 보내기를 시도했습니다. 서버는 도착했는지 알 수 없으니/],
  ])("tells the truth about a test: %o", async (result, text) => {
    const { user } = open("alerts", (path) => path === "/radar/briefing/send-test" ? result : undefined);
    await user.click(await screen.findByTestId("test-alert"));
    expect(await screen.findByText(text)).toBeVisible();
  });

  const channels = (telegram: boolean, undelivered = 0) => ({ channels: [{ name: "telegram", configured: telegram }, { name: "mattermost", configured: false }], undelivered, failed_since_utc: undelivered ? NOW : null });
  it("says when no alert can reach the owner, and offers no test then", async () => {
    open("alerts", (path) => path === "/notifications/channels" ? channels(false) : undefined);
    expect(await screen.findByText(/알림을 받을 곳이 없습니다/)).toBeVisible();
    expect(screen.getByTestId("channel-telegram")).toHaveTextContent("설정 안 됨");
    expect(screen.getByTestId("test-alert")).toBeDisabled();
  });
  it("shows a channel that is set up, and alerts that did not get through", async () => {
    open("alerts", (path) => path === "/notifications/channels" ? channels(true, 2) : undefined);
    expect(await screen.findByTestId("channel-telegram")).toHaveTextContent("설정됨");
    expect(screen.getByText(/보내지 못한 알림이 2개 있습니다/)).toBeVisible();
    expect(screen.getByTestId("test-alert")).toBeEnabled();
  });

  it("adds a price alert and a daily one, and deletes", async () => {
    let watches: object[] = [];
    const { user, server } = open("alerts", (path, init) => {
      if (path === "/watches" && init?.method === "POST") {
        const watch = { watch_id: `w${watches.length + 1}`, ...JSON.parse(String(init.body)), status: "active", created_by: "user", expires_at_utc: "2027-01-24T00:00:00Z", last_error: null, last_triggered_at_utc: null, last_price: null, notice: "none" };
        watches = [...watches, watch];
        return watch;
      }
      if (path === "/watches") return { watches, active_count: watches.length, active_limit: 2 };
      if (init?.method === "DELETE") { watches = watches.slice(1); return new Response(null, { status: 204 }); }
      return undefined;
    });
    await user.type(await screen.findByRole("combobox", { name: "알림 종목" }), "005930");
    await user.click(await screen.findByTestId("symbol-option-005930"));
    await user.type(screen.getByLabelText("가격"), "80,000");
    await user.click(screen.getByRole("button", { name: "알림 추가" }));
    expect(await screen.findByRole("row", { name: /80,000원 이상이면/ })).toBeVisible();
    expect(server.sent("/watches")[0]?.body).toEqual({ condition: { kind: "price", symbol: { exchange: "KRX", ticker: "005930" }, operator: "gte", price: "80000" }, note: "", expires_in_days: 30 });

    await user.selectOptions(screen.getByLabelText("종류"), "time");
    fireEvent.change(screen.getByLabelText("시각"), { target: { value: "08:50" } });
    await user.click(screen.getByRole("button", { name: "알림 추가" }));
    expect(await screen.findByRole("row", { name: /매일 08:50 \(서울\)/ })).toBeVisible();
    expect(screen.getByText(/최대 2개를 모두 쓰고 있습니다/)).toBeVisible();
    await user.click(screen.getByRole("button", { name: "005930 알림 지우기" }));
    await waitFor(() => expect(main().queryByRole("row", { name: /80,000원/ })).toBeNull());
  });
});

describe("웹 검색", () => {
  const provider = (id: string, needs_key: boolean, configured: boolean) => ({ id, label: id.toUpperCase(), needs_key, configured, signup_url: null, terms_url: "https://example.com", limits_ko: "", limits_en: "" });
  const setup = (active: string | null, configured = false) => ({ connected: active !== null, active_provider: active, providers: [provider("gdelt", false, true), provider("tavily", true, configured)] });

  it("connects a provider with its key, tests it, and turns it off", async () => {
    let active: string | null = null;
    let stored = false;
    const { user, server } = open("ai", (path, init) => {
      if (path === "/ai/providers") return { providers: [] };
      if (path === "/agent/search/test") return { ok: true, provider: "gdelt", latency_ms: 11200, error: null, results: [{ title: "News", url: "https://etnews.com/1", source: "etnews.com", date: NOW, date_kind: "seen" }] };
      if (path !== "/agent/search") return undefined;
      if (init?.method === "PUT") {
        const patch = JSON.parse(String(init.body));
        active = patch.provider;
        stored ||= Boolean(patch.api_key);
      }
      return setup(active, stored);
    });
    const gdelt = await screen.findByTestId("search-gdelt");
    await user.click(within(gdelt).getByRole("button", { name: "검색 시험" }));
    expect(await within(gdelt).findByText(/1건을 11.2초 만에/)).toBeVisible();
    expect(gdelt).toHaveTextContent("etnews.com · 수집");
    expect(within(gdelt).getByRole("link", { name: "The GDELT Project" })).toHaveAttribute("href", "https://www.gdeltproject.org/");

    const tavily = screen.getByTestId("search-tavily");
    expect(within(tavily).getByRole("button", { name: "사용하기" })).toBeDisabled();
    await user.type(within(tavily).getByLabelText("API 키"), "tvly-1");
    await user.click(within(tavily).getByRole("button", { name: "사용하기" }));
    await waitFor(() => expect(tavily).toHaveTextContent("사용 중"));
    expect(within(tavily).getByLabelText("API 키")).toHaveValue("");
    await user.click(screen.getByRole("button", { name: "검색 끄기" }));
    await waitFor(() => expect(tavily).toHaveTextContent("키 저장됨"));
    expect(server.calls.filter(({ method }) => method === "PUT").map(({ body }) => body)).toEqual([{ provider: "tavily", api_key: "tvly-1" }, { provider: null }]);
  });

  it("recommends the AI connection, says that it may cost money, and lets the user choose the model", async () => {
    const ai = (active: boolean, model: string | null) => ({ connected: active, active_provider: active ? "ai" : null, providers: [
      { ...provider("ai", false, true), label: "AI 연결", limits_ko: "검색할 때마다 AI 요금이 나갈 수 있어요.", recommended: true, model, models: ["claude-haiku", "claude-sonnet"] },
      { ...provider("gdelt", false, true), fallback: active }] });
    let state = ai(false, null);
    const { user, server } = open("ai", (path, init) => {
      if (path !== "/agent/search") return undefined;
      if (init?.method === "PUT") state = ai(true, JSON.parse(String(init.body)).model ?? "claude-haiku");
      return state;
    });
    const row = await screen.findByTestId("search-ai");
    expect(row).toHaveTextContent("추천");
    expect(row).toHaveTextContent("요금이 나갈 수 있어요");
    expect(row).toHaveTextContent("꺼짐");
    await user.click(within(row).getByRole("button", { name: "사용하기" }));
    await waitFor(() => expect(within(row).getByLabelText("검색에 쓸 모델")).toHaveValue("claude-haiku"));
    expect(screen.getByTestId("search-gdelt")).toHaveTextContent("예비");
    await user.selectOptions(within(row).getByLabelText("검색에 쓸 모델"), "claude-sonnet");
    await waitFor(() => expect(within(row).getByLabelText("검색에 쓸 모델")).toHaveValue("claude-sonnet"));
    expect(server.calls.filter(({ method }) => method === "PUT").map(({ body }) => body)).toEqual([{ provider: "ai" }, { provider: "ai", model: "claude-sonnet" }]);
  });

  it("keeps the AI search off without a gateway", async () => {
    open("ai", (path) => path === "/agent/search" ? { connected: false, active_provider: null, providers: [provider("ai", false, false)] } : undefined);
    const row = await screen.findByTestId("search-ai");
    expect(within(row).getByRole("button", { name: "사용하기" })).toBeDisabled();
    expect(row).toHaveTextContent("먼저 위에서 LiteLLM을 연결해 주세요");
  });

  it("shows why a test failed", async () => {
    const { user } = open("ai", (path) => path === "/agent/search" ? setup(null) : path === "/agent/search/test" ? { ok: false, provider: "gdelt", latency_ms: 1, error: "rate limited", results: [] } : undefined);
    await user.click(within(await screen.findByTestId("search-gdelt")).getByRole("button", { name: "검색 시험" }));
    expect(await screen.findByText(/검색하지 못했습니다: rate limited/)).toBeVisible();
  });
});

describe("화면", () => {
  const root = document.documentElement;
  const systemTheme = (dark: boolean) => vi.stubGlobal("matchMedia", (query: string) => ({ matches: dark && query.includes("dark"), addEventListener() {}, removeEventListener() {} }));

  it("switches theme, up and down colors and language at once, and remembers them", async () => {
    systemTheme(false);
    const { user } = open("display");
    expect(root.dataset).toMatchObject({ theme: "light", marketPalette: "kr" });
    await user.selectOptions(screen.getByLabelText("테마"), "dark");
    await user.selectOptions(screen.getByLabelText("등락 색"), "global");
    expect(root.dataset).toMatchObject({ theme: "dark", marketPalette: "global" });
    await user.selectOptions(screen.getByLabelText("언어"), "en");
    expect(screen.getByLabelText("Theme")).toHaveValue("dark");
    expect(root.lang).toBe("en");

    cleanup();
    root.removeAttribute("data-theme");
    root.removeAttribute("data-market-palette");
    open("display", undefined, "en");
    expect(root.dataset).toMatchObject({ theme: "dark", marketPalette: "global" });
    expect(screen.getByLabelText("Up and down colors")).toHaveValue("global");
  });

  it("follows the system until a theme is chosen, and again when asked to", async () => {
    systemTheme(true);
    const { user } = open("display");
    expect(root.dataset.theme).toBe("dark");
    await user.selectOptions(screen.getByLabelText("테마"), "light");
    expect(root.dataset.theme).toBe("light");
    await user.selectOptions(screen.getByLabelText("테마"), "system");
    expect(root.dataset.theme).toBe("dark");
  });
});
