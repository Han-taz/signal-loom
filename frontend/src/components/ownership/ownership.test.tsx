import { cleanup, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";

import { OperationsTab } from "@/components/operations/OperationsTab";
import { TodayScreen } from "@/components/today/TodayScreen";
import type { OwnerNotice } from "@/lib/ownership";
import type { PendingApproval } from "@/lib/schemas";
import type { ShareProtection } from "@/lib/workflow-schemas";
import { ACCOUNT, fakeClient, json, NOW, orderFor, type Handler } from "@/test/fake-server";
import { renderApp } from "@/test/render-app";
import { schedule, screenServer } from "@/test/screens";
import { QUANT, schedule as strategySchedule, tabProps, WORKFLOW } from "@/test/strategy-tabs";

beforeAll(() => {
  HTMLDialogElement.prototype.showModal ??= function showModal(this: HTMLDialogElement) { this.setAttribute("open", ""); };
  HTMLDialogElement.prototype.close ??= function close(this: HTMLDialogElement) { this.removeAttribute("open"); };
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const holding = (patch: Partial<ShareProtection> = {}): ShareProtection =>
  ({ strategy_id: WORKFLOW, symbol: "KRX:005380", bought: "10", guarded: "4", reason: "outside_sale", updated_at_utc: NOW, avg_cost: "200000", state: "seen-1", ...patch });
const UNCONFIRMED = {
  code: "outside_trading_unconfirmed", message: "이 종목은 앱 밖에서도 거래되고 있습니다. 확실한 해결책은 이 앱에 따로 계좌를 쓰는 것입니다.",
  detail: [{ symbol: "KRX:005380", orders: 26, last_order_at_utc: "2026-12-24T01:15:00Z" }],
};

function openToday(handle: Handler) {
  const user = userEvent.setup();
  const server = screenServer(handle);
  renderApp(<TodayScreen />, { client: server.client });
  return { user, server };
}

function openRun(handle: Handler, account = [{ symbol: { exchange: "KRX", ticker: "005380" }, quantity: "40", avg_cost: "210000", last_price: "205000", currency: "KRW" }]) {
  const user = userEvent.setup();
  const server = fakeClient((path, init) => {
    const answer = handle(path, init);
    if (answer !== undefined) return answer;
    if (path === "/account/summary") return { ...ACCOUNT, positions: account };
    if (path === `/quant/verdicts/${WORKFLOW}`) return QUANT.verdict;
    if (path.includes("counterfactual")) return json({ code: "x", message: "x" }, 503);
    return undefined;
  });
  vi.stubGlobal("fetch", server.fetchImpl);
  renderApp(<OperationsTab {...tabProps()} />, { client: server.client, frame: "bar" });
  return { user, server };
}

describe("shares on 운용", () => {
  it("shows what is guarded, in doubt and left alone, and takes the owner's word after saying what follows", async () => {
    let current = holding();
    const { user, server } = openRun((path, init) => {
      if (path === "/schedules") return [strategySchedule({ holdings: [current], whole_positions: [] }), strategySchedule({ schedule_id: "o", workflow_id: "other", holdings: [holding({ strategy_id: "other", bought: "12", guarded: "12", reason: null })] })];
      if (path === `/workflows/${WORKFLOW}/own-shares` && init?.method === "POST") { current = holding({ guarded: "9", bought: "9", reason: null }); return [current]; }
      return undefined;
    });
    const row = await screen.findByTestId("shares-005380");
    await waitFor(() => expect(row).toHaveTextContent("계좌에 40주 · 전략이 산 것 10주"));
    expect(row).toHaveTextContent("지킴 4주알 수 없음 6주안 지킴 30주");
    expect(row).toHaveTextContent("일부만 지킴");

    await user.click(within(row).getByRole("button", { name: "내 주식 수 알려주기" }));
    const dialog = await screen.findByRole("alertdialog");
    expect(within(dialog).getByTestId("confirm-dialog-confirm")).toBeDisabled();
    // 12 of the 40 belong to another strategy.
    await user.type(within(dialog).getByLabelText("남은 주식 수"), "29");
    expect(dialog).toHaveTextContent("28주까지 적을 수 있습니다");
    expect(within(dialog).getByTestId("confirm-dialog-confirm")).toBeDisabled();
    await user.clear(within(dialog).getByLabelText("남은 주식 수"));
    await user.type(within(dialog).getByLabelText("남은 주식 수"), "9");
    const effect = within(dialog).getByTestId("own-shares-effect");
    expect(effect).toHaveTextContent("매도와 손절에서 9주까지 팝니다");
    expect(effect).toHaveTextContent("나머지 31주는 이 전략이 팔지도 지키지도 않습니다");
    expect(effect).toHaveTextContent("다음 확인 때 바로 팔 수 있습니다");
    expect(server.sent(`/workflows/${WORKFLOW}/own-shares`)).toHaveLength(0);
    await user.click(within(dialog).getByRole("button", { name: "9주라고 알려주기" }));
    await waitFor(() => expect(server.sent(`/workflows/${WORKFLOW}/own-shares`)[0]?.body).toEqual({ symbol: { exchange: "KRX", ticker: "005380" }, shares: "9", state: "seen-1" }));
    await waitFor(() => expect(screen.getByTestId("shares-005380")).toHaveTextContent("산 만큼 지킴"));
  });

  it("shows the new numbers when somebody traded while the dialog was open", async () => {
    let current = holding();
    const { user, server } = openRun((path) => {
      if (path === "/schedules") return [strategySchedule({ holdings: [current], whole_positions: [] })];
      if (!path.endsWith("/own-shares")) return undefined;
      current = holding({ guarded: "1", state: "seen-2" });
      return json({ code: "changed_since_shown", message: "보는 사이에 주식 수가 바뀌었습니다.", detail: null }, 409);
    });
    await user.click(within(await screen.findByTestId("shares-005380")).getByRole("button", { name: "내 주식 수 알려주기" }));
    await user.click(await screen.findByRole("button", { name: "산 수 그대로 10주" }));
    await user.click(screen.getByTestId("confirm-dialog-confirm"));
    const dialog = screen.getByRole("alertdialog");
    expect(await within(dialog).findByRole("alert")).toHaveTextContent("보는 사이에 주식 수가 바뀌었습니다");
    expect(dialog).toHaveTextContent("지금 확실한 것은 1주입니다");
    // The answer was about the old numbers, so it is asked again.
    expect(screen.getByTestId("confirm-dialog-confirm")).toBeDisabled();
    await user.click(screen.getByRole("button", { name: "확실한 1주만" }));
    await user.click(screen.getByTestId("confirm-dialog-confirm"));
    await waitFor(() => expect(server.sent(`/workflows/${WORKFLOW}/own-shares`).map(({ body }) => (body as { state: string }).state)).toEqual(["seen-1", "seen-2"]));
  });

  it("keeps the dialog open with the server's reason when an order is still open", async () => {
    const { user } = openRun((path) => path === "/schedules" ? [strategySchedule({ holdings: [holding()], whole_positions: [] })]
      : path.endsWith("/own-shares") ? json({ code: "order_open", message: "이 종목에 아직 끝나지 않은 주문이 있습니다. 주문이 끝난 뒤 다시 하세요.", detail: null }, 409) : undefined);
    await user.click(within(await screen.findByTestId("shares-005380")).getByRole("button", { name: "내 주식 수 알려주기" }));
    await user.click(await screen.findByRole("button", { name: "확실한 4주만" }));
    await user.click(screen.getByTestId("confirm-dialog-confirm"));
    expect(await within(screen.getByRole("alertdialog")).findByRole("alert")).toHaveTextContent("아직 끝나지 않은 주문이 있습니다");
  });

  it.each([
    [{ enabled: false }, "멈춰 있어 지금은 아무것도 지키지 않습니다"],
    [{ effective_execution_policy: "DRY_RUN" as const }, "실제로 팔지 않습니다"],
    [{ effective_execution_policy: "APPROVAL_REQUIRED" as const }, "30분 안에 승인해야 합니다"],
    [{}, "손절이 없는 규칙이라"],
  ])("never calls shares guarded without saying what prevents the sale: %j", async (patch, words) => {
    openRun((path) => path === "/schedules" ? [strategySchedule({ holdings: [holding({ guarded: "10", reason: null })], whole_positions: [], effective_execution_policy: "AUTO", ...patch })] : undefined);
    await waitFor(() => expect(screen.getByTestId("guarded-shares")).toHaveTextContent(words));
  });

  it("says that shares which the strategy did not buy are not guarded", async () => {
    openRun((path) => path === "/schedules" ? [strategySchedule({ holdings: [], whole_positions: [] })] : undefined);
    await waitFor(() => expect(screen.getByTestId("shares-005380")).toHaveTextContent("팔지도 지키지도 않습니다"));
  });
});

describe("starting on a stock that is traded outside the app", () => {
  it("shows what was seen and the real solution, and starts only after a yes", async () => {
    let stored: unknown[] = [];
    const { user, server } = openRun((path, init) => {
      if (path !== "/schedules") return undefined;
      if (init?.method !== "POST") return stored;
      const body = JSON.parse(String(init.body));
      if (!body.confirm_outside_trading) return json(UNCONFIRMED, 409);
      const { confirm_outside_trading: _, ...rest } = body;
      stored = [strategySchedule(rest)];
      return json(stored[0], 201);
    });
    const start = await screen.findByRole("button", { name: "저장하고 모의 시작" });
    await waitFor(() => expect(start).toBeEnabled());
    await user.click(start);
    let dialog = await screen.findByRole("alertdialog");
    expect(dialog).toHaveTextContent("지난 30일 앱 밖 주문 26건, 마지막 12. 24.");
    expect(dialog).toHaveTextContent("확실한 해결책은 이 앱에 따로 계좌를 쓰는 것입니다");
    await user.click(within(dialog).getByRole("button", { name: "시작하지 않기" }));
    expect(stored).toHaveLength(0);
    expect(screen.queryByRole("alert")).toBeNull();

    await user.click(start);
    dialog = await screen.findByRole("alertdialog");
    await user.click(within(dialog).getByRole("button", { name: "알고 시작하기" }));
    expect(await screen.findByTestId(`schedule-paper-${WORKFLOW}`)).toBeVisible();
    expect(server.sent("/schedules").map(({ body }) => (body as { confirm_outside_trading?: boolean }).confirm_outside_trading)).toEqual([undefined, undefined, true]);
  });

  it.each([["지금 한 번 실행", "run-now"], ["다시 시작", "toggle"]])("asks for %s too", async (button, path) => {
    const { user, server } = openRun((asked) => asked === "/schedules" ? [strategySchedule({ enabled: false, holdings: [], whole_positions: [] })] : asked.endsWith(path) ? json(UNCONFIRMED, 409) : undefined);
    const start = await screen.findByRole("button", { name: button });
    await waitFor(() => expect(start).toBeEnabled());
    await user.click(start);
    await user.click(within(await screen.findByRole("alertdialog")).getByRole("button", { name: "알고 시작하기" }));
    await waitFor(() => expect(server.sent(`/schedules/paper-${WORKFLOW}/${path}`)[1]?.body).toMatchObject({ confirm_outside_trading: true }));
  });

  it("asks from 오늘 as well", async () => {
    const { user, server } = openToday((path) => path === "/schedules" ? [schedule({ enabled: false })] : path.endsWith("/toggle") ? json({ ...UNCONFIRMED, detail: [] }, 409) : undefined);
    const start = await screen.findByRole("button", { name: "아침 연습 다시 시작" });
    await waitFor(() => expect(start).toBeEnabled());
    await user.click(start);
    expect(await screen.findByRole("alertdialog")).toHaveTextContent("앱 밖 거래를 확인하지 못했습니다");
    expect(server.sent("/schedules/s1/toggle")).toHaveLength(1);
  });
});

describe("shares on 오늘", () => {
  const notice = (patch: Partial<OwnerNotice> = {}): OwnerNotice =>
    ({ notice_id: 7, kind: "exit_unfilled", severity: "critical", title: "다 팔리지 않고 끝남: 005380 5주 매도", message: "직접 파세요.", details: {}, occurred_at_utc: NOW, delivery: "no_channel", seen: false, ...patch });
  const holdings = [holding({ strategy_id: "w1" })];

  it("names a stop that covers a part, however long the list is, and leads to where it is settled", async () => {
    const failed = Array.from({ length: 6 }, (_, index) => schedule({ schedule_id: `f${index}`, last_status: "error", last_error: "node_error:data" }));
    openToday((path) => path === "/schedules" ? [...failed, schedule({ holdings })] : undefined);
    const row = (await screen.findByText("손절이 10주 중 4주만 지킵니다")).closest("li")!;
    expect(row).toBe(screen.getByTestId("attention").querySelector("li"));
    expect(within(row).getByRole("link", { name: "내 주식 수 알려주기" })).toHaveAttribute("href", "/strategies/w1?tab=run");
    expect(screen.getByTestId("today-badge")).toHaveTextContent("1");
  });

  it("marks a stored notice as read only when the owner says so", async () => {
    let notices = [notice(), notice({ notice_id: 8, kind: "outside_trading", severity: "warning", title: "앱 밖에서도 거래되는 종목: 전략" })];
    const { user, server } = openToday((path, init) => {
      if (path === "/owner-notices/seen") { const ids = JSON.parse(String(init?.body)).notice_ids as number[]; notices = notices.map((item) => ids.includes(item.notice_id) ? { ...item, seen: true } : item); }
      return path.startsWith("/owner-notices") ? { notices, changed_strategies: [], not_protected: [] } : undefined;
    });
    const row = (await screen.findByText("다 팔리지 않고 끝남: 005380 5주 매도")).closest("li")!;
    expect(screen.getByText("앱 밖에서도 거래되는 종목: 전략")).toBeVisible();
    expect(server.sent("/owner-notices/seen")).toHaveLength(0);
    await user.click(within(row).getByRole("button", { name: "확인함" }));
    await waitFor(() => expect(screen.queryByText("다 팔리지 않고 끝남: 005380 5주 매도")).toBeNull());
    expect(server.sent("/owner-notices/seen").map(({ body }) => body)).toEqual([{ notice_ids: [7] }]);
    expect(screen.getByText("앱 밖에서도 거래되는 종목: 전략")).toBeVisible();
  });

  const approval = { approval_id: "approval-1", schedule_id: "s1", schedule_name: "아침 연습", workflow_id: "w1", status: "pending", decision_reason: "", order_idempotency_key: null, created_at_utc: NOW, expires_at_utc: new Date(Date.now() + 1_200_000).toISOString(), decided_at_utc: null,
    intent: { strategy_id: "w1", run_id: "sc-1", symbol: { exchange: "KRX", ticker: "005380" }, side: "sell", quantity: "10", spec: { kind: "market" }, reference_price: "205000", rationale: "position_guard stop_loss triggered", created_at_utc: NOW } } satisfies PendingApproval;

  it("says before and after an approval that fewer shares are sold than proposed, and why", async () => {
    const { user } = openToday((path) => path === "/schedules" ? [schedule({ holdings })] : path.startsWith("/approvals?") ? [approval]
      : path.endsWith("/approve") ? { approval: { ...approval, status: "approved" }, order: orderFor({ ...approval.intent, quantity: "4" }) } : undefined);
    await waitFor(() => expect(screen.getByTestId("approval-less")).toHaveTextContent("지금 승인하면 4주만 팝니다"));
    await user.click(screen.getByTestId("approve-order-approval-1"));
    expect(await screen.findByText(/제안한 것은 10주였지만 4주만 주문했습니다. 앱 밖에서 팔린 주식이 있거나/)).toBeVisible();
  });

  it("does not advise declining a sale that only has to wait", async () => {
    const { user } = openToday((path) => path.startsWith("/approvals?") ? [approval] : path.endsWith("/approve") ? json({ code: "risk_rejected", message: "", detail: ["account_not_explained"] }, 422) : undefined);
    await user.click(await screen.findByTestId("approve-order-approval-1"));
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("1분쯤 뒤에 다시 하세요");
    expect(alert).not.toHaveTextContent("거절될 수 있습니다");
  });
});

describe("shares in the dock", () => {
  const openDock = async (schedules: unknown) => {
    const user = userEvent.setup();
    renderApp(<p>screen</p>, { client: fakeClient((path) => path === "/schedules" ? schedules : undefined).client });
    await user.click(within(screen.getByTestId("dock")).getByRole("tab", { name: /^보유/ }));
    return screen.findByRole("row", { name: /005930/ });
  };
  const samsung = holding({ strategy_id: "w1", symbol: "KRX:005930" });

  it("names the strategy that bought shares and how many it can sell", async () => {
    const row = await openDock([schedule({ holdings: [samsung] })]);
    await waitFor(() => expect(row).toHaveTextContent("10주 중 4주 지킴아침 연습"));
    expect(within(await screen.findByRole("row", { name: /AAPL/ })).getByTitle(/어떤 전략의 손절도 지키지 않습니다/)).toHaveTextContent("없음");
  });

  it("does not call shares nobody's when the strategies could not be read", async () => {
    const row = await openDock(json({ code: "x", message: "x" }, 503));
    await waitFor(() => expect(row).toHaveTextContent("확인 안 됨"));
  });
});
