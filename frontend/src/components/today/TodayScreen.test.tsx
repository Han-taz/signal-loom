import { cleanup, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { TodayScreen } from "@/components/today/TodayScreen";
import type { PendingApproval } from "@/lib/schemas";
import { STRATEGY_PRESETS } from "@/lib/workflow-graph";
import { ACCOUNT, json, NOW, orderFor, status, type Handler } from "@/test/fake-server";
import { navigation } from "@/test/navigation";
import { renderApp } from "@/test/render-app";
import { schedule, screenServer, SESSION_TODAY } from "@/test/screens";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function open(handle?: Handler, locale: "ko" | "en" = "ko") {
  const user = userEvent.setup();
  const server = screenServer(handle);
  renderApp(<TodayScreen />, { client: server.client, locale });
  return { user, server };
}
const down = (path: string): Handler => (asked) => asked.startsWith(path) ? json({ code: "x", message: "down" }, 503) : undefined;
const calmAccount = { balances: { KRW: { ...ACCOUNT.balances.KRW, peak_equity: "3700000" } }, positions: [] };

function approval(id: string, patch: Partial<PendingApproval["intent"]> = {}, minutes = 20): PendingApproval {
  return {
    approval_id: id, schedule_id: "s1", schedule_name: `전략 ${id}`, workflow_id: "w1", status: "pending", decision_reason: "", order_idempotency_key: null,
    created_at_utc: NOW, expires_at_utc: new Date(Date.now() + minutes * 60_000).toISOString(), decided_at_utc: null,
    intent: { strategy_id: "w1", run_id: id, symbol: { exchange: "KRX", ticker: "005930" }, side: "buy", quantity: "10", spec: { kind: "limit", limit_price: "177000" }, reference_price: "177000", rationale: "평균 돌파", created_at_utc: NOW, ...patch },
  };
}

describe("할 일", () => {
  it("says nothing needs action only after everything answered", async () => {
    open((path) => path === "/account/summary" ? calmAccount : undefined);
    expect(await screen.findByText("지금 처리할 일이 없습니다.")).toBeVisible();
  });

  it("says a failed approvals read may hide orders, never that nothing waits (Y1)", async () => {
    open(down("/approvals"));
    expect(await screen.findByText("승인 대기 주문을 확인하지 못했습니다")).toBeVisible();
    expect(screen.getByText(/기다리는 주문이 있을 수 있습니다/)).toBeVisible();
    expect(screen.queryByText("지금 처리할 일이 없습니다.")).toBeNull();
  });

  it("shows amount, deadline and risk preview, then approves one and declines the other", async () => {
    let waiting = [approval("approval-1"), approval("approval-2", { side: "sell", symbol: { exchange: "NASDAQ", ticker: "AAPL" }, quantity: "2", spec: { kind: "market" }, reference_price: "325.00" }, 4)];
    const { user, server } = open((path) => {
      if (path.startsWith("/approvals?")) return waiting;
      const decided = waiting.find(({ approval_id }) => path.includes(approval_id));
      if (!decided) return undefined;
      waiting = waiting.filter((item) => item !== decided);
      return path.endsWith("/approve") ? { approval: { ...decided, status: "approved" }, order: orderFor(decided.intent) } : { ...decided, status: "rejected" };
    });
    const card = await screen.findByTestId("pending-approval-approval-1");
    expect(card).toHaveTextContent("1,770,000원");
    expect(card).toHaveTextContent("20분 남음");
    expect(screen.getByTestId("today-badge")).toHaveTextContent("2");
    await waitFor(() => expect(server.sent("/risk/xray/preview")).toHaveLength(2));
    // The one that runs out first comes first.
    expect(screen.getAllByTestId(/^pending-approval-/)[0]).toHaveTextContent("$650.00");

    await user.click(screen.getByTestId("approve-order-approval-1"));
    expect(await screen.findByText(/증권사가 받았습니다/)).toBeVisible();
    await user.click(screen.getByTestId("reject-order-approval-2"));
    await waitFor(() => expect(screen.queryByTestId("pending-approval-approval-2")).toBeNull());
    expect(server.sent("/approvals/approval-2/reject")).toHaveLength(1);
  });

  it("explains a refusal on its own card and nowhere else", async () => {
    const { user } = open((path) => path.endsWith("/approve") ? json({ code: "risk_rejected", message: "", detail: ["order_notional_exceeds_limit:1770000>1000000"] }, 422)
      : path.startsWith("/approvals?") ? [approval("approval-1"), approval("approval-2")] : undefined);
    await user.click(await screen.findByTestId("approve-order-approval-1"));
    const alert = await within(screen.getByTestId("pending-approval-approval-1")).findByRole("alert");
    expect(alert).toHaveTextContent("1회 매수 한도를 넘어요 (주문 1,770,000원, 한도 1,000,000원).");
    expect(alert).toHaveTextContent("거절");
    expect(within(screen.getByTestId("pending-approval-approval-2")).queryByRole("alert")).toBeNull();
  });

  it.each([
    ["rejected", /이미 거절된 주문|거절/], ["unknown_submit", /확인하지 못했습니다/],
  ] as const)("never reports an approved order that is %s as received", async (state, text) => {
    const item = approval("approval-1");
    const { user } = open((path) => path.endsWith("/approve") ? { approval: item, order: orderFor(item.intent, { status: state }) } : path.startsWith("/approvals?") ? [item] : undefined);
    await user.click(await screen.findByTestId("approve-order-approval-1"));
    await waitFor(() => expect(screen.getByTestId("attention")).toHaveTextContent(text));
    expect(screen.queryByText(/증권사가 받았습니다/)).toBeNull();
  });

  it("blocks approving while halted or expired, but never declining", async () => {
    open((path) => path === "/system/status" ? status({ halted: true, reason: "점검" }) : path.startsWith("/approvals?") ? [approval("approval-1"), approval("approval-2", {}, -1)] : undefined);
    expect(await screen.findByText("전체 정지 중입니다")).toBeVisible();
    expect(screen.getByTestId("approve-order-approval-1")).toBeDisabled();
    expect(screen.getByTestId("approve-order-approval-2")).toBeDisabled();
    expect(screen.getByTestId("pending-approval-approval-2")).toHaveTextContent("만료됨");
    expect(screen.getByTestId("reject-order-approval-1")).toBeEnabled();
  });

  it("asks before approving with real money", async () => {
    const { user, server } = open((path) => path === "/system/status" ? status({ mode: "live" }) : path.startsWith("/approvals?") ? [approval("approval-1")] : undefined);
    const approve = await screen.findByTestId("approve-order-approval-1");
    await waitFor(() => expect(approve).toBeEnabled());
    await user.click(approve);
    expect(await screen.findByRole("alertdialog")).toHaveTextContent("실제 돈으로 주문합니다");
    expect(server.sent("/approvals/approval-1/approve")).toHaveLength(0);
    await user.click(screen.getByTestId("confirm-dialog-confirm"));
    await waitFor(() => expect(server.sent("/approvals/approval-1/approve")).toHaveLength(1));
  });

  it("lets the owner settle an order the broker never confirmed", async () => {
    const lost = orderFor(approval("x").intent, { status: "unknown_submit", broker_order_id: null });
    const { user, server } = open((path) => path.startsWith("/orders?") ? [lost] : undefined);
    await user.click(await screen.findByRole("button", { name: "접수 여부 정리" }));
    await user.type(await screen.findByLabelText("확인한 내용"), "증권사 앱에 없음");
    await user.click(screen.getByTestId("resolve-order-confirm"));
    await waitFor(() => expect(server.sent(`/orders/${lost.idempotency_key}/resolve`)[0]?.body).toMatchObject({ reason: "증권사 앱에 없음", broker_order_id: null }));
    expect(screen.getByTestId("today-badge")).toHaveTextContent("1");
  });

  it("shows a stop that is off with the way to change it, however long the list is", async () => {
    const many = Array.from({ length: 6 }, (_, index) => schedule({ schedule_id: `f${index}`, last_status: "error", last_error: "node_error:data" }));
    open((path) => path === "/schedules" ? [...many, schedule({ schedule_id: "guard", workflow_id: "w9", name: "내 전략", notices: ["hand_bought_shares_not_guarded:KRX:005930", "sale_withheld:KRX:005930"] })] : undefined);
    const off = (await screen.findByText("손절이 지키지 않는 주식이 있습니다")).closest("li")!;
    expect(off).toHaveTextContent("떨어져도 이 전략이 팔지 않습니다");
    expect(off).toHaveTextContent("‘이 전략이 산 주식만 판다’를 끄세요");
    expect(within(off).getByRole("link", { name: "규칙 열기" })).toHaveAttribute("href", "/strategies/w9?tab=rule");
    const kept = screen.getByText("취소한 매도를 전략이 다시 내지 않고 있습니다").closest("li")!;
    expect(kept).toHaveTextContent("지금 한 번 실행");
    expect(within(kept).getByRole("link", { name: "운용 열기" })).toHaveAttribute("href", "/strategies/w9?tab=run");
  });

  it("offers pausing a strategy that stopped, while halted too", async () => {
    let current = schedule({ last_status: "halted_node_error", last_error: "node_error:data" });
    const { user, server } = open((path, init) => {
      if (path === "/system/status") return status({ halted: true });
      if (path === "/schedules") return [current];
      if (path === "/schedules/s1/toggle") return current = { ...current, enabled: JSON.parse(String(init?.body)).enabled };
      return undefined;
    });
    const item = (await screen.findByText(/마지막 실행이 실패했습니다/)).closest("li")!;
    expect(item).toHaveTextContent("시세를 읽지 못한");
    await user.click(within(item).getByRole("button", { name: "멈추기" }));
    await waitFor(() => expect(screen.queryByText(/마지막 실행이 실패했습니다/)).toBeNull());
    expect(server.sent("/schedules/s1/toggle")[0]?.body).toEqual({ enabled: false });
  });

  it("shows an alert that had no channel to go to, until it is removed", async () => {
    let watches = [{ watch_id: "watch-1", condition: { kind: "price", symbol: { exchange: "KRX", ticker: "005930" }, operator: "gte", price: "80000" }, note: "전고점", status: "triggered", created_by: "user",
      expires_at_utc: NOW, last_error: null, last_triggered_at_utc: NOW, last_price: "80100", notice: "no_channel" }];
    const { user } = open((path, init) => {
      if (path === "/account/summary") return calmAccount;
      if (path === "/watches") return { watches, active_count: 0, active_limit: 20 };
      if (path === "/watches/watch-1" && init?.method === "DELETE") { watches = []; return new Response(null, { status: 204 }); }
      return undefined;
    });
    expect(await screen.findByText(/80,000원 이상에 도달했습니다/)).toBeVisible();
    await user.click(screen.getByRole("button", { name: "확인하고 지우기" }));
    expect(await screen.findByText("지금 처리할 일이 없습니다.")).toBeVisible();
  });
});

describe("전체 정지 여부 (F.2)", () => {
  /** A server that remembers the halt, and whose status can be blocked while the switch still works. */
  function haltServer(first: { halted: boolean; readable: boolean }) {
    const state = { ...first, at: Date.parse(NOW) };
    const handle: Handler = (path, init) => {
      if (path === "/account/summary") return calmAccount;
      if (path === "/system/status") return state.readable ? status({ halted: state.halted, at: new Date(state.at).toISOString() }) : json({ code: "x", message: "down" }, 503);
      if (path !== "/risk/kill-switch") return undefined;
      state.halted = JSON.parse(String(init?.body)).active;
      state.at += 1000;
      return { active: state.halted, reason: "operator-halt", updated_at_utc: new Date(state.at).toISOString() };
    };
    return { state, handle };
  }
  const todo = () => screen.getByTestId("attention");
  const calm = "지금 처리할 일이 없습니다.";
  const cases = [true, false].flatMap((halted) => [true, false].flatMap((readable) => [false, true].map((reload) => ({ halted, readable, reload }))));

  it.each(cases)("halted=$halted readable=$readable reload=$reload: says only what is known, and offers what is needed", async ({ halted, readable, reload }) => {
    // Before a reload the page saw a good answer first. After one it starts from nothing.
    const { state, handle } = haltServer({ halted, readable: reload ? readable : true });
    const { user } = open(handle);
    const settled = () => halted ? "전체 정지 중입니다" : calm;
    if (!reload) {
      await screen.findByText(settled());
      state.readable = readable;
      await user.click(screen.getByTestId("refresh-now"));
    }
    const status = () => screen.getByTestId("kill-switch-status");
    if (readable) {
      await screen.findByText(settled());
      expect(status()).toHaveTextContent(halted ? "전체 정지 중" : "정지 꺼짐");
      expect(screen.getByTestId("kill-switch-trigger")).toHaveTextContent(halted ? "거래 재개" : "전체 정지");
      expect(within(todo()).queryAllByRole("button", { name: "거래 재개" })).toHaveLength(halted ? 1 : 0);
      return;
    }
    await screen.findByText("정지 중인지 확인하지 못했습니다");
    expect(status()).toHaveTextContent("정지 여부 모름");
    expect(screen.queryByText(calm)).toBeNull();
    expect(screen.queryByText("전체 정지 중입니다")).toBeNull();
    // What was true before is quoted as such, and nothing is quoted after a reload.
    if (reload) expect(todo()).not.toHaveTextContent("마지막으로 확인한");
    else expect(todo()).toHaveTextContent(halted ? "마지막으로 확인한 상태: 전체 정지 중" : "마지막으로 확인한 상태: 정지 꺼짐");

    // Both ways work from the list and from the bar, and the page follows the answer.
    await user.click(within(todo()).getByRole("button", { name: "거래 재개" }));
    expect(screen.getByRole("alertdialog")).toHaveTextContent("지금 정지 중인지 서버에서 확인하지 못했습니다");
    await user.click(screen.getByTestId("kill-switch-confirm"));
    await screen.findByText(calm);
    expect(state.halted).toBe(false);
    await user.click(screen.getByTestId("kill-switch-trigger"));
    await user.click(screen.getByTestId("kill-switch-confirm"));
    await screen.findByText("전체 정지 중입니다");
    expect(state.halted).toBe(true);
    expect(todo()).not.toHaveTextContent("operator-halt");
  });

  it("does not say that all is well before the first status arrives", async () => {
    open((path) => path === "/account/summary" ? calmAccount : path === "/system/status" ? new Promise<Response>(() => {}) : undefined);
    await screen.findByTestId("krw-equity");
    expect(screen.queryByText(calm)).toBeNull();
    expect(screen.getByTestId("kill-switch-status")).toHaveTextContent("확인 중");
  });
});

describe("계좌", () => {
  it("shows both accounts with the time of the data, and drawdown beside its limit", async () => {
    open();
    expect(await screen.findByTestId("krw-equity")).toHaveTextContent("3,700,000원");
    expect(screen.getByTestId("usd-equity")).toHaveTextContent("$1,920.00");
    expect(screen.getByTestId("krw-drawdown")).toHaveTextContent("7.5%");
    const region = screen.getByRole("region", { name: "계좌" });
    expect(region).toHaveTextContent("기준");
    await waitFor(() => expect(region).toHaveTextContent("한도 10%"));
  });

  describe("the result of a day", () => {
    const moved = { ...ACCOUNT, balances: { ...ACCOUNT.balances, KRW: { ...ACCOUNT.balances.KRW, total_equity: "9974966", daily_pnl: "1000", peak_equity: "9974966" } } };
    const day = (last_session: object) => open((path) => path === "/account/summary" ? moved
      : path.startsWith("/account/history") && !path.endsWith("USD") ? { currency: "KRW", started_on: null, points: [], missing_dates: [], last_session } : undefined);
    const shown = async (text: RegExp) => {
      await waitFor(() => expect(screen.getByTestId("krw-day").parentElement).toHaveTextContent(text));
      return screen.getByRole("region", { name: "계좌" });
    };

    it("is today's only when a session has opened today", async () => {
      day(SESSION_TODAY);
      await shown(/^오늘 손익\+1,000원\+0\.01%$/);
    });
    it("is the last session's on a holiday, with its date, whatever the price did since", async () => {
      day({ date: "2020-12-24", is_today: false, change: "-50000", change_pct: "-0.005" });
      expect(await shown(/^지난 거래일 손익-50,000원12\. 24\. \(목\) · -0\.50%$/)).not.toHaveTextContent("1,000원");
    });
    it("is said to be unknown when the last session was not recorded or cannot be read", async () => {
      day({ date: "2020-12-24", is_today: false, change: null, change_pct: null });
      expect(await shown(/^지난 거래일 손익— 기록 없음12\. 24\. \(목\)$/)).not.toHaveTextContent("1,000원");
      cleanup();
      open((path) => path === "/account/summary" ? moved : path.startsWith("/account/history") ? json({ code: "x", message: "down" }, 503) : undefined);
      expect(await shown(/거래일 기록을 읽지 못함/)).not.toHaveTextContent("1,000원");
    });
    it("carries the date of a New York session that is not the owner's day", async () => {
      day({ date: "2020-12-24", is_today: true, change: null, change_pct: null });
      await shown(/^이번 거래일 손익\+1,000원12\. 24\. \(목\) · \+0\.01%$/);
    });
  });

  it("says an account is missing instead of showing zero", async () => {
    open((path) => path === "/account/summary" ? { balances: { KRW: ACCOUNT.balances.KRW }, positions: [] } : undefined);
    expect(await screen.findByTestId("usd-equity")).toHaveTextContent("계좌 정보 없음");
    expect(screen.getByTestId("usd-equity")).not.toHaveTextContent("0");
  });

  it("breaks the equity line at days that were not read, and explains deposits", async () => {
    const point = (date: string, equity: string) => ({ date, equity, is_final: true });
    open((path) => path.startsWith("/account/history") ? { currency: "KRW", started_on: "2026-12-14",
      points: [point("2026-12-14", "100"), point("2026-12-15", "110"), point("2026-12-17", "90"), point("2026-12-18", "95")], missing_dates: ["2026-12-16"], last_session: SESSION_TODAY } : undefined);
    const chart = await screen.findByTestId("equity-history");
    expect(chart.querySelectorAll("[data-run]")).toHaveLength(2);
    expect(chart.querySelector('[data-gap="2026-12-16"]')).toBeInTheDocument();
    expect(screen.getByText(/입금과 출금도 손익처럼 보입니다.*거래일 1일은 비워/)).toBeVisible();
    chart.focus();
    await userEvent.setup().keyboard("{ArrowLeft}{ArrowLeft}");
    expect(screen.getByText("읽지 못한 날")).toBeVisible();
  });

  it("says history starts today instead of drawing a line from one point", async () => {
    open((path) => path.startsWith("/account/history") ? { currency: "KRW", started_on: "2026-12-18", points: [{ date: "2026-12-18", equity: "100", is_final: false }], missing_dates: [], last_session: SESSION_TODAY } : undefined);
    expect(await screen.findByText(/2026-12-18부터 기록합니다/)).toBeVisible();
    expect(screen.queryByTestId("equity-history")).toBeNull();
  });
});

describe("전략 운용", () => {
  const graph = STRATEGY_PRESETS[0]!.graph;
  const table = () => screen.getByRole("table", { name: "전략 운용" });

  it("opens 운용 from a row and shows the permission that really applies (Y3)", async () => {
    const { user } = open((path) => path === "/schedules" ? [schedule({ workflow_id: graph.id, effective_execution_policy: "APPROVAL_REQUIRED" })] : path === "/workflows" ? [graph] : undefined);
    const row = await waitFor(() => within(table()).getByRole("row", { name: /아침 연습/ }));
    expect(row).toHaveTextContent("승인 후 주문");
    await user.click(within(row).getByText("아침 연습"));
    expect(navigation.push).toHaveBeenCalledWith(`/strategies/${graph.id}?tab=run`);
  });

  it("does not count a paused strategy as running", async () => {
    open((path) => path === "/schedules" ? [schedule(), schedule({ schedule_id: "s2", workflow_id: "w2", name: "둘째", enabled: false })] : undefined);
    expect(await screen.findByText(/운용 중 1 · 멈춤 1/)).toBeVisible();
  });

  it("pauses while halted, keeps the state until the server confirms, and does not restart", async () => {
    let current = schedule();
    let writes = 0;
    const { user } = open((path, init) => {
      if (path === "/system/status") return status({ halted: true });
      if (path === "/schedules") return [current];
      if (path !== "/schedules/s1/toggle") return undefined;
      writes += 1;
      if (writes === 1) return json({ code: "failed", message: "not saved" }, 503);
      return current = { ...current, enabled: JSON.parse(String(init?.body)).enabled };
    });
    await user.click(await screen.findByRole("button", { name: "아침 연습 멈추기" }));
    expect(await screen.findByText(/지금은 이 기능을 쓸 수 없다고/)).toBeVisible();
    await user.click(screen.getByRole("button", { name: "아침 연습 멈추기" }));
    expect(await screen.findByRole("button", { name: "아침 연습 다시 시작" })).toBeDisabled();
  });

  it("asks the server again before starting, and refuses when it is no longer paper", async () => {
    let mode = "paper";
    const { user, server } = open((path) => path === "/system/status" ? status({ mode }) : path === "/schedules" ? [schedule({ enabled: false })] : undefined);
    const start = await screen.findByRole("button", { name: "아침 연습 다시 시작" });
    await waitFor(() => expect(start).toBeEnabled());
    mode = "live";
    await user.click(start);
    expect(await screen.findByText(/모의투자 계좌에서만/)).toBeVisible();
    expect(server.sent("/schedules/s1/toggle")).toHaveLength(0);
  });

  it("shows the tested range only for a current test, and never invents one", async () => {
    const range = { status: "current", verdict: { summary: { expected_cagr: { value: "0.05", low: "-0.031", high: "0.124" } } } };
    open((path) => path === "/schedules" ? [schedule(), schedule({ schedule_id: "s2", workflow_id: "w2", name: "둘째" }), schedule({ schedule_id: "s3", workflow_id: "w3", name: "셋째" })]
      : path === "/quant/verdicts/w1" ? range : path === "/quant/verdicts/w2" ? { ...range, status: "stale" } : undefined);
    expect(await screen.findByText("-3.1% ~ +12.4%")).toBeVisible();
    expect(within(table()).getByRole("row", { name: /둘째/ })).toHaveTextContent("다시 검증 필요");
    expect(within(table()).getByRole("row", { name: /셋째/ })).toHaveTextContent("확인 안 됨");
  });
});

describe("간밤과 시장", () => {
  const digest = {
    digest_id: "digest-1", kst_date: "2026-12-19", window_start_utc: NOW, window_end_utc: NOW, blocked_buy_count: 1, capped_buy_count: 1, macro_blackout_block_count: 1, protective_sell_count: 2,
    valuation_status: "partial", estimated_delta_usd: "28.00", estimated_delta_krw: null, calendar_health: "ok", generated_at_utc: NOW, notified: true,
    rows: [{ receipt_id: "r1", symbol: { exchange: "NASDAQ", ticker: "AAPL" }, side: "buy", outcome: "sleep_mode_blocked", primary_reason_code: "SLEEP_MODE_BLOCKED", original_quantity: "4", executed_quantity: "0", protected_quantity: "4",
      reference_price: "200.00", morning_price: null, estimated_delta: null, currency: "USD", decided_at_utc: NOW, valuation_status: "pending_quote" }],
  };
  it("puts the night digest in one line and opens its rows", async () => {
    const { user } = open((path) => path === "/risk/sleep-mode/digest/latest" ? digest : undefined);
    const line = await screen.findByTestId("night-digest");
    expect(line).toHaveTextContent("매수 2건을 막고 1건을 줄였습니다");
    expect(line).toHaveTextContent("$28.00 덜 잃음 (추정)");
    expect(line).toHaveTextContent("일부는 아침 시세를 기다립니다");
    await user.click(within(line).getByRole("button", { name: "자세히" }));
    expect(within(line).getByRole("row", { name: /AAPL/ })).toHaveTextContent("시세 대기 중");
  });

  it("has no Korean left in English, apart from names the server sends", async () => {
    open((path) => path === "/risk/sleep-mode/digest/latest" ? digest : path === "/schedules" ? [schedule({ name: "Morning" })] : undefined, "en");
    await screen.findByText("Morning");
    await screen.findByTestId("night-digest");
    expect(document.querySelector("main")!.textContent!.match(/[가-힣]+/g) ?? []).toEqual([]);
  });
});
