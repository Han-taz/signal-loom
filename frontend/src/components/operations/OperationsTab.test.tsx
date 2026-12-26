import { cleanup, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";

import { OperationsTab } from "@/components/operations/OperationsTab";
import { fakeClient, json, NOW, status, type Handler } from "@/test/fake-server";
import { renderApp } from "@/test/render-app";
import { COUNTERFACTUAL, presetGraph, QUANT, schedule, tabProps, WORKFLOW } from "@/test/strategy-tabs";
import type { StrategySchedule } from "@/lib/workflow-schemas";

vi.mock("@/components/chart/EquityDrawdownChart", () => ({
  EquityDrawdownChart: ({ label, lines }: { label: string; lines: { label: string }[] }) => <div role="img" aria-label={label} data-testid="equity">{lines.map((line) => line.label).join("|")}</div>,
}));
beforeAll(() => {
  // jsdom has no modal dialogs.
  HTMLDialogElement.prototype.showModal ??= function showModal(this: HTMLDialogElement) { this.setAttribute("open", ""); };
  HTMLDialogElement.prototype.close ??= function close(this: HTMLDialogElement) { this.removeAttribute("open"); };
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

/** A server that stores schedules the way the real one does. */
function open(schedules: StrategySchedule[] = [], handle: Handler = () => undefined, props = tabProps()) {
  let stored = [...schedules];
  const server = fakeClient((path, init) => {
    const answer = handle(path, init);
    if (answer !== undefined) return answer;
    const [, id, action] = /^\/schedules\/([^/?]+)(?:\/(.+))?$/.exec(path) ?? [];
    if (path === "/schedules" && init?.method === "POST") {
      const next = schedule(JSON.parse(String(init.body)));
      stored = [...stored.filter(({ schedule_id }) => schedule_id !== next.schedule_id), next];
      return json(next, 201);
    }
    if (path === "/schedules") return stored;
    if (id && init?.method === "DELETE") {
      stored = stored.filter(({ schedule_id }) => schedule_id !== decodeURIComponent(id));
      return new Response(null, { status: 204 });
    }
    if (id && action === "toggle") {
      stored = stored.map((item) => item.schedule_id === decodeURIComponent(id) ? { ...item, enabled: JSON.parse(String(init?.body)).enabled } : item);
      return stored.find(({ schedule_id }) => schedule_id === decodeURIComponent(id));
    }
    if (action?.startsWith("counterfactual")) return { ...COUNTERFACTUAL, insufficient_data: true, bar_count: 1, actual_curve: [], counterfactual_curve: [] };
    if (path === `/quant/verdicts/${WORKFLOW}`) return QUANT.verdict;
    if (path === `/quant/jobs/${QUANT.validation.job_id}`) return QUANT.validation;
    return undefined;
  });
  vi.stubGlobal("fetch", server.fetchImpl);
  return { ...server, props, ...renderApp(<OperationsTab {...props} />, { client: server.client, frame: "bar" }) };
}
const startButton = () => screen.findByRole("button", { name: "저장하고 모의 시작" });

describe("starting on paper", () => {
  it("saves, asks the server for PAPER again, then stores one schedule with the chosen settings", async () => {
    const user = userEvent.setup();
    const save = vi.fn(async () => true);
    const { calls, sent } = open([], undefined, tabProps({ dirty: true, save }));
    await user.selectOptions(await screen.findByLabelText("확인 주기"), "900");
    const checks = () => calls.filter(({ path }) => path === "/system/status").length;
    await waitFor(() => expect(checks()).toBeGreaterThan(0));
    const before = checks();
    await user.click(await startButton());
    expect(await screen.findByTestId(`schedule-paper-${WORKFLOW}`)).toHaveTextContent("모의 운용 중");
    expect(save).toHaveBeenCalledTimes(1);
    expect(checks()).toBe(before + 1);
    expect(sent("/schedules").map(({ body }) => body)).toEqual([{ schedule_id: `paper-${WORKFLOW}`, workflow_id: WORKFLOW, name: presetGraph(WORKFLOW).name, enabled: true, interval_seconds: 900, market_hours_only: true, execution_policy: "APPROVAL_REQUIRED" }]);
  });

  it("warns before the start when one share costs more than one purchase may", async () => {
    // 5% of 50,000,000 won is 2,500,000 won.
    const dear = open([], (path) => path.startsWith("/quotes/KRX/") ? { symbol: { exchange: "KRX", ticker: path.split("/").at(-1) }, currency: "KRW", last_price: "3000000", volume: 1, as_of_utc: NOW } : undefined);
    expect(await screen.findByTestId("one-share")).toHaveTextContent(/이대로는 한 주도 사지 못합니다.*3,000,000원.*비중을 올리거나/);
    expect(await startButton()).toBeEnabled();
    dear.unmount();
    open();
    await startButton();
    expect(screen.queryByTestId("one-share")).toBeNull();
  });

  it("never registers a schedule when trading was halted while the rule was being saved", async () => {
    const user = userEvent.setup();
    let halted = false;
    const save = vi.fn(async () => { halted = true; return true; });
    const { sent } = open([], (path) => path === "/system/status" ? status({ halted }) : undefined, tabProps({ dirty: true, save }));
    await user.click(await startButton());
    expect(await screen.findByRole("alert")).toHaveTextContent("규칙은 저장했지만 시작했는지 확인하지 못했습니다");
    expect(sent("/schedules")).toHaveLength(0);
  });

  it("starts nothing when the rule was not saved, and cannot be pressed in live mode", async () => {
    const user = userEvent.setup();
    const first = open([], undefined, tabProps({ dirty: true, save: vi.fn(async () => false) }));
    await user.click(await startButton());
    expect(first.sent("/schedules")).toHaveLength(0);
    cleanup();
    open([], (path) => path === "/system/status" ? status({ mode: "live" }) : undefined);
    expect(await startButton()).toBeDisabled();
  });

  it("repeats the same schedule after an unanswered write, so it cannot start twice", async () => {
    const user = userEvent.setup();
    let tries = 0;
    const { sent } = open([], (path, init) => path === "/schedules" && init?.method === "POST" && ++tries === 1 ? json({ code: "timeout", message: "504" }, 504) : undefined);
    await user.click(await startButton());
    expect(await screen.findByRole("alert")).toHaveTextContent("두 번 시작되지 않습니다");
    await user.click(await startButton());
    await screen.findByTestId(`schedule-paper-${WORKFLOW}`);
    const [one, two] = sent("/schedules");
    expect(one?.body).toEqual(two?.body);
  });

  it("does not report a start when the server stored something else", async () => {
    const user = userEvent.setup();
    open([], (path, init) => path === "/schedules" && init?.method === "POST" ? json(schedule({ enabled: false }), 201) : undefined);
    await user.click(await startButton());
    expect(await screen.findByRole("alert")).toHaveTextContent("서버가 요청과 다른 일정을 돌려주었습니다");
  });

  it("warns plainly about a rule that failed or skipped its test, and still lets it start", async () => {
    open([], (path) => path === `/quant/verdicts/${WORKFLOW}` ? { ...QUANT.verdict, overall: "review", verdict: { ...QUANT.verdict.verdict, overall: "review" } } : undefined);
    await waitFor(() => expect(screen.getByTestId("start-verdict")).toHaveTextContent("재검토검증에서 걸린 점이 있습니다"));
    expect(await startButton()).toBeEnabled();
    cleanup();
    open([], undefined, tabProps({ dirty: true }));
    expect(await screen.findByTestId("start-verdict")).toHaveTextContent("지금 규칙은 검증하지 않았습니다");
  });

  it("starts a US strategy with market orders, which the server sends as limits that fill", async () => {
    open([], undefined, tabProps({ graph: presetGraph("us-nvda-macd-trend") }));
    await waitFor(async () => expect(await startButton()).toBeEnabled());
  });
});

describe("a running schedule", () => {
  it("shows the permission in force, which is the stricter of the rule and the schedule", async () => {
    open([schedule({ execution_policy: "AUTO" })]);
    const card = await screen.findByTestId(`schedule-paper-${WORKFLOW}`);
    expect(card).toHaveTextContent("주문 권한내 승인 후 주문");
    expect(card).toHaveTextContent("더 조심스러운 쪽을 씁니다");
  });

  it("tests once without skipping market hours, and explains a closed market", async () => {
    const user = userEvent.setup();
    const { sent } = open([schedule()], (path) => path.endsWith("/run-now") ? { run_id: "r", workflow_id: WORKFLOW, schedule_id: "s", mode: "paper", execution_policy: "AUTO", as_of_utc: "2026-12-25T09:00:00Z", status: "skipped_market_closed", intents_emitted: 0, orders_submitted: 0, orders_rejected: 0, halted_reason: null, messages: [] } : undefined);
    await user.click(await screen.findByRole("button", { name: "지금 한 번 실행" }));
    expect(await screen.findByTestId("run-summary")).toHaveTextContent("정규장이 아니어서 규칙을 계산하지 않았습니다");
    expect(sent(`/schedules/paper-${WORKFLOW}/run-now`)[0]?.body).toEqual({ force_market_hours: false });
  });

  it("can be paused and deleted, but not started or tested, while trading is halted", async () => {
    const user = userEvent.setup();
    open([schedule()], (path) => path === "/system/status" ? status({ halted: true }) : undefined);
    expect(await screen.findByRole("button", { name: "지금 한 번 실행" })).toBeDisabled();
    await user.click(screen.getByRole("button", { name: "멈추기" }));
    expect(await screen.findByRole("button", { name: "다시 시작" })).toBeDisabled();
    expect(screen.getByTestId("stop-cause")).toHaveTextContent("직접 멈춘 상태입니다");
    expect(screen.getByRole("button", { name: "일정 삭제" })).toBeEnabled();
  });

  it("does not pass off the last check as the time of the pause", async () => {
    open([schedule({ enabled: false, last_status: "completed", last_run_at_utc: "2026-12-24T01:00:00Z" })]);
    expect((await screen.findByTestId("stop-cause")).textContent).toMatch(/^직접 멈춘 상태입니다\.보유/);
  });

  it("asks for PAPER again before starting a paused one, and shows a refusal", async () => {
    const user = userEvent.setup();
    let mode = "paper";
    const { sent } = open([schedule({ enabled: false })], (path) => path === "/system/status" ? status({ mode }) : undefined);
    const again = await screen.findByRole("button", { name: "다시 시작" });
    await waitFor(() => expect(again).toBeEnabled());
    mode = "live";
    await user.click(again);
    expect(await screen.findByRole("alert")).toHaveTextContent("모의투자 계좌에서만");
    expect(sent(`/schedules/paper-${WORKFLOW}/toggle`)).toHaveLength(0);
  });

  it("shows why pausing failed instead of pretending it worked", async () => {
    const user = userEvent.setup();
    open([schedule()], (path) => path.endsWith("/toggle") ? json({ code: "db_locked", message: "database is locked" }, 500) : undefined);
    await user.click(await screen.findByRole("button", { name: "멈추기" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("서버에서 문제가 생겼습니다 (오류 500)");
    expect(screen.getByRole("button", { name: "멈추기" })).toBeInTheDocument();
  });

  it.each([`paper-${WORKFLOW}`, `watch-${WORKFLOW}`])("deletes only the schedule %s after a confirmation, never its strategy", async (id) => {
    const user = userEvent.setup();
    const { calls } = open([schedule({ schedule_id: id })]);
    await user.click(await screen.findByRole("button", { name: "일정 삭제" }));
    const dialog = await screen.findByRole("alertdialog");
    expect(dialog).toHaveTextContent("전략의 규칙과 검증 결과, 이미 낸 주문, 보유한 종목은 그대로입니다");
    expect(calls.filter(({ method }) => method === "DELETE")).toHaveLength(0);
    await user.click(within(dialog).getByRole("button", { name: "일정 삭제" }));
    expect(await startButton()).toBeInTheDocument();
    expect(calls.filter(({ method }) => method === "DELETE").map(({ path }) => path)).toEqual([`/schedules/${id}`]);
  });

  it("keeps the dialog open with the reason when a delete fails", async () => {
    const user = userEvent.setup();
    open([schedule({ schedule_id: `watch-${WORKFLOW}` })], (_path, init) => init?.method === "DELETE" ? json({ code: "x", message: "x" }, 500) : undefined);
    await user.click(await screen.findByRole("button", { name: "일정 삭제" }));
    const dialog = await screen.findByRole("alertdialog");
    await user.click(within(dialog).getByRole("button", { name: "일정 삭제" }));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent("오류 500");
    expect(screen.getByTestId(`schedule-watch-${WORKFLOW}`)).toBeInTheDocument();
  });

  it("names the stopped block, what happens to holdings, and leads to it", async () => {
    const user = userEvent.setup();
    const { props } = open([schedule({ last_status: "halted_node_error", last_error: "node_error:sma_20", last_run_at_utc: "2026-12-24T01:00:00Z" })]);
    const cause = await screen.findByTestId("stop-cause");
    expect(cause).toHaveTextContent("‘기술 지표: 20일 평균’ 블록을 계산하지 못했습니다");
    expect(cause).toHaveTextContent("새로 사지 않았습니다");
    await user.click(within(cause).getByRole("button", { name: "규칙 열기" }));
    expect(props.showRule).toHaveBeenCalledWith("sma_20");
  });
});

describe("market hours", () => {
  const calendar = { as_of_utc: "2026-12-25T01:00:00Z", calendar_status: "ok", valid_from: "2025-01-01", valid_until: "2027-12-31", markets: [
    { market: "kr", is_open: false, local_date: "2026-12-25", holiday_name: "성탄절", session_opens_at_utc: "2026-12-28T00:00:00Z", session_closes_at_utc: "2026-12-28T06:30:00Z" },
    { market: "us", is_open: true, local_date: "2026-12-24", holiday_name: null, session_opens_at_utc: "2026-12-24T14:30:00Z", session_closes_at_utc: "2026-12-24T21:00:00Z" }] };
  it("names the holiday of the strategy's own market and says it is not a fault", async () => {
    open([schedule()], (path) => path === "/market/calendar" ? calendar : undefined);
    expect(await screen.findByText("휴장일(성탄절)이라 주문하지 않습니다. 고장이 아닙니다.")).toBeInTheDocument();
  });
  it("trusts the server's permission over its own reading", async () => {
    open([schedule({ execution_policy: "AUTO", effective_execution_policy: "DRY_RUN" })]);
    expect(await screen.findByTestId(`schedule-paper-${WORKFLOW}`)).toHaveTextContent("주문 권한신호만 구경하기");
  });
});

describe("watching it", () => {
  const curve = Array.from({ length: 26 }, (_, day) => ({ timestamp_utc: `2026-11-${String(day + 1).padStart(2, "0")}T06:30:00+00:00`, equity: "10000000", cash: "10000000", drawdown_pct: "0" }));
  const long = { ...QUANT.validation, result: { ...QUANT.validation.result, curve: (() => {
    const values = Array.from({ length: 1200 }, (_, day) => String(10_000_000 + day * 1000 + (day % 7) * 4000));
    return { days: values.map((_, day) => String(day)), strategy: values, buy_and_hold: values, matched_exposure: values };
  })() } };
  const tracked = (return_pct: string): Handler => (path) => path === `/quant/jobs/${QUANT.validation.job_id}` ? long
    : path.includes("/counterfactual") ? { ...COUNTERFACTUAL, actual_curve: curve, counterfactual_curve: curve, actual_metrics: { ...COUNTERFACTUAL.actual_metrics, return_pct } } : undefined;

  it("compares the live result with equally long stretches of the test", async () => {
    const { calls } = open([schedule()], tracked("-9.5"));
    expect(await screen.findByText("예상보다 나쁨")).toBeInTheDocument();
    expect(screen.getByText("실제 수익률 (25거래일)").parentElement).toHaveTextContent("-9.50%");
    // Orders of the owner in the same stock are not the strategy's result.
    expect(calls.some(({ path }) => path.includes("window_days=365&include_manual_trades=false"))).toBe(true);
    cleanup();
    open([schedule()], tracked("0.3"));
    expect(await screen.findByText("예상 범위 안")).toBeInTheDocument();
  });

  it("refuses to judge before there is anything to compare", async () => {
    open([schedule()]);
    expect(await screen.findByText(/아직 비교할 거래일이 없습니다/)).toHaveTextContent("일봉이 1개");
    cleanup();
    open([schedule()], (path) => path === `/quant/verdicts/${WORKFLOW}` ? { ...QUANT.verdict, status: "stale", overall: null } : undefined);
    expect(await screen.findByText(/규칙은 그대로이고 고장이 아닙니다. 그래서 비교할 예상 범위가 없습니다/)).toBeInTheDocument();
  });

  it("shows what leaving the rule alone would have done, and the moments behind the difference", async () => {
    const user = userEvent.setup();
    const { calls } = open([schedule()], (path) => path.includes("/counterfactual") ? COUNTERFACTUAL : undefined);
    expect(await screen.findByTestId("rule-only-verdict")).toHaveTextContent("전략대로 두었다면 +500,000원 (+5%p) 더 높았습니다");
    expect(screen.getByTestId("equity")).toHaveTextContent("실제|규칙대로");
    expect(screen.getByTestId("rule-only-note")).toHaveTextContent("추정이라 실제 체결과 다를 수 있습니다");
    await user.click(screen.getByRole("button", { name: "이유 보기" }));
    await waitFor(() => expect(calls.some(({ path }) => path.startsWith("/receipts/rcpt-risk-00000002"))).toBe(true));
    await user.selectOptions(screen.getByLabelText("비교 기간"), "90");
    await user.selectOptions(screen.getByLabelText("비교 기준"), "approve_all_only");
    await waitFor(() => expect(calls.some(({ path }) => path.includes("window_days=90&scenario=approve_all_only"))).toBe(true));
  });

  it("says so when there is not enough data for that comparison", async () => {
    open([schedule()]);
    expect(await screen.findByTestId("rule-only-verdict")).toHaveTextContent("아직 비교할 시세 기록이 충분하지 않습니다");
    expect(screen.queryByTestId("equity")).toBeNull();
  });

  it("lists only this strategy's decisions", async () => {
    const { calls } = open([schedule()]);
    await screen.findByText("이 조건의 기록이 없습니다");
    expect(calls.some(({ path }) => path.startsWith(`/receipts?workflow_id=${WORKFLOW}`))).toBe(true);
  });
});
