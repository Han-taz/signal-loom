import { cleanup, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { useWorkbench } from "@/components/frame/workbench";
import { ValidationTab } from "@/components/validation/ValidationTab";
import { fakeClient, json, type Handler } from "@/test/fake-server";
import { renderApp } from "@/test/render-app";
import { navigation } from "@/test/navigation";
import { presetGraph, QUANT, tabProps, WORKFLOW } from "@/test/strategy-tabs";

// The canvas needs a real browser. What it is given is checked instead.
vi.mock("@/components/chart/EquityDrawdownChart", () => ({
  EquityDrawdownChart: ({ label, lines, unseenFrom }: { label: string; lines: { label: string }[]; unseenFrom?: string }) =>
    <div role="img" aria-label={label} data-testid="equity" data-unseen={unseenFrom}>{lines.map((line) => line.label).join("|")}</div>,
}));
afterEach(cleanup);

const NEVER = { workflow_id: WORKFLOW, revision: 1, status: "never_tested", overall: null, verdict: null, active_jobs: [], recent_jobs: [] };
const PATH = `/quant/verdicts/${WORKFLOW}`;
const { verdict: CURRENT, validation: DONE, plane: PLANE, walk: WALK } = QUANT;
const running = (done: number) => ({ ...DONE, state: "running", done, eta_seconds: 3, result: null });
/** The stored verdict with some checks and an outcome replaced. */
function judged(overall: string, changes: Record<string, object>, summary: object = {}) {
  const { verdict } = CURRENT;
  return { ...CURRENT, overall, verdict: { ...verdict, overall, summary: { ...verdict.summary, ...summary }, checks: verdict.checks.map((check) => ({ ...check, ...changes[check.name] })) } };
}
const healthy: Handler = (path) => path === PATH ? CURRENT : path === `/quant/jobs/${DONE.job_id}` ? DONE
  : path === `/quant/jobs/${PLANE.job_id}` ? PLANE : path === `/quant/jobs/${WALK.job_id}` ? WALK : path === "/quant/parameters" ? [
    { node_id: "sma_20", field: "period", value: "20", suggested: ["12", "16", "20", "24", "28"] }, { node_id: "sma_5", field: "period", value: "5", suggested: ["3", "4", "5", "6", "7"] },
  ] : undefined;

function open(handle: Handler, props = tabProps(), locale?: "ko" | "en") {
  const server = fakeClient((path, init) => {
    const answer = handle(path, init);
    return answer === undefined ? healthy(path, init) : answer;
  });
  const view = renderApp(<ValidationTab {...props} />, { client: server.client, frame: "bar", locale });
  return { ...server, ...view, props };
}

function WaitingQuestion() {
  const { agentRequest: { request }, pane } = useWorkbench();
  return <output data-testid="waiting-question">{pane.open ? pane.tab : ""}|{request.selection?.kind}|{request.prompt}</output>;
}

it("hands a failed check to the agent pane as a question that the owner still has to send", async () => {
  const user = userEvent.setup();
  const server = fakeClient((path, init) => path === PATH ? judged("review", { luck: { status: "fail", numbers: { p_value: "0.42", draws: "2000" } } }) : healthy(path, init));
  renderApp(<><ValidationTab {...tabProps()} /><WaitingQuestion /></>, { client: server.client, frame: "bar" });
  await screen.findByTestId("luck-answer");
  await user.click(screen.getAllByRole("button", { name: "AI에게 묻기" })[0]!);
  expect(screen.getByTestId("waiting-question")).toHaveTextContent(/^ai\|check\|.*통과하지 못했어/);
});

describe("the first screen of a test", () => {
  it("answers whether it beats luck before any return, with the evidence and its size", async () => {
    open(() => undefined);
    const answer = await screen.findByTestId("luck-answer");
    expect(answer).toHaveTextContent("운보다 나은지 확실하지 않습니다");
    expect(screen.getByTestId("luck-why")).toHaveTextContent(/무작위로 옮긴 2,000번과 비교해 상위 8\.3%/);
    const cagr = await screen.findByTestId("cagr");
    expect(answer.compareDocumentPosition(cagr) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    // Range and sample stand beside the number.
    expect(cagr.parentElement).toHaveTextContent("+0.49%2,385일 · 90%는 -0.08% ~ +1.11%");
    expect(screen.getByTestId("excess").parentElement).toHaveTextContent(/같은 비중\(1\.4%\) 보유보다\+0\.29%p.*전액 보유보다 -6\.97%p/);
    expect(screen.getByTestId("trades").parentElement).toHaveTextContent("46회거절된 주문 0건");
    const periods = screen.getByRole("region", { name: "본 기간과 안 본 기간" });
    expect(within(periods).getByRole("row", { name: /연 수익률 \+0\.15% \+1\.28%/ })).toBeInTheDocument();
    const chart = await screen.findByTestId("equity");
    expect(chart).toHaveTextContent("전략|1.4%만 보유|전액 보유");
    expect(chart).toHaveAttribute("data-unseen", "2024-01-15");
  });

  it("always shows what the numbers rest on", async () => {
    open(() => undefined);
    await screen.findByTestId("luck-answer");
    expect(screen.getByTestId("assumptions")).toHaveTextContent(/2017-03-24 ~ 2026-12-24 · 거래일 2,386일 · 분할 반영, 배당 제외 가격 · 수수료 0\.015% · 매도 세금 날짜별 법정 세율 · 슬리피지 0\.05% · 다음 날 시가에 체결 · 10,000,000원 · 시세 받은 때 .+ · 무작위 번호 0/);
  });

  it("puts failed checks first, in words, each with something to do", async () => {
    const user = userEvent.setup();
    const { props } = open((path) => path === PATH ? judged("review", {
      luck: { status: "fail", numbers: { p_value: "0.42", draws: "2000" } },
      unseen: { status: "fail", numbers: { seen_sharpe: "0.8", unseen_sharpe: "-0.1" } },
    }) : undefined);
    expect(await screen.findByTestId("luck-answer")).toHaveTextContent("운과 구별되지 않습니다");
    const items = within(screen.getByTestId("open-checks")).getAllByRole("listitem");
    expect(items.map((item) => item.textContent?.slice(0, 2))).toEqual(["실패", "실패", "약함", "약함", "약함"]);
    expect(screen.getByTestId("luck-why")).toHaveTextContent("상위 42%");
    expect(items[1]).toHaveTextContent("뒤 기간에는 위험을 감수하고도 얻은 것이 없습니다");
    await user.click(within(items[0]!).getByRole("button", { name: "규칙 열기" }));
    expect(props.showRule).toHaveBeenCalled();
    expect(within(items[1]!).getByRole("button", { name: "구간별 시험" })).toBeInTheDocument();
  });

  it("offers a stop as one undo step when reshuffled history loses too often", async () => {
    const user = userEvent.setup();
    const { props } = open((path) => path === PATH ? judged("review", { reshuffle: { status: "fail", numbers: { losing_share: "0.5", draws: "2000" } } }) : undefined);
    await user.click(await screen.findByRole("button", { name: "7% 손절 넣기" }));
    expect(props.edit).toHaveBeenCalledTimes(1);
    expect(props.showRule).toHaveBeenCalled();
  });

  it("explains a missing number and never shows it as zero", async () => {
    const missing = { value: null, low: null, high: null, sample: 40, missing_reason: "too_few_returns" };
    const { verdict } = CURRENT;
    open((path) => path === PATH ? judged("not_enough_evidence", {}, { headline: { ...verdict.summary.headline, cagr: missing } }) : undefined);
    expect(await screen.findByTestId("cagr")).toHaveTextContent("거래일이 60일보다 적습니다");
    expect(screen.getByTestId("cagr")).not.toHaveTextContent("0%");
    expect(screen.getByText("근거 부족")).toBeInTheDocument();
  });

  it("says beside the numbers how many buys and sells a limit missed, and nothing when none was", async () => {
    const missed = { ...DONE, result: { ...DONE.result, rejections: [{ reason: "limit_sell_not_touched", count: 9 }, { reason: "limit_buy_not_touched", count: 3 }, { reason: "insufficient_cash", count: 2 }] } };
    open((path) => path === `/quant/jobs/${DONE.job_id}` ? missed : undefined);
    expect(await screen.findByTestId("missed-orders")).toHaveTextContent("못 산 3번, 못 판 9번");
    expect(screen.getByTestId("missed-orders")).toHaveTextContent("시장가로 바꿔");
    cleanup();
    open(() => undefined);
    await screen.findByTestId("equity");
    expect(screen.queryByTestId("missed-orders")).toBeNull();
  });

  it("does not pass a strategy that is only perhaps better than luck", async () => {
    open((path) => path === PATH ? judged("review", { luck: { status: "weak", numbers: { p_value: "0.08", draws: "2000" } } }) : undefined);
    expect(await screen.findByText(/운보다 낫다는 것이 확실하지 않으면 통과시키지 않습니다/)).toBeInTheDocument();
  });

  it("puts the one trade that made the profit beside the headline, and does not pass", async () => {
    const numbers = { trades: "34", net_profit: "4755884", best_trade_share: "0.877", return_without_best_trade: "0.0582", trades_behind_profit: "2", best_days: "5", return_without_best_days: "0.21" };
    open((path) => path === PATH ? judged("review", { luck: { status: "pass", numbers: { p_value: "0.031", draws: "2000" } }, concentration: { status: "weak", reasons: [], numbers } }) : undefined);
    expect(await screen.findByTestId("profit-source")).toHaveTextContent("이익의 87.7%가 거래 1건에서 나왔습니다");
    expect(screen.getByText(/이익의 절반 넘게 거래 1건에서 나오면 통과시키지 않습니다/)).toBeInTheDocument();
    expect(screen.getByTestId("open-checks")).toHaveTextContent("가장 좋은 2건이 이익 전부이고, 나머지 32건은 합쳐서 이익을 더하지 못했습니다.");
    expect(screen.queryByText(/좋은 날에 기대지/)).toBeNull();
  });

  it("speaks of trends only for a rule that follows one, and only while the tested rule is on screen", async () => {
    const sentence = /추세를 따라가는/;
    open(() => undefined);
    expect(await screen.findByTestId("open-checks")).toHaveTextContent(sentence);
    cleanup();
    open(() => undefined, tabProps({ graph: presetGraph("krx-naver-rsi-30-70") }));
    expect(await screen.findByTestId("open-checks")).toHaveTextContent("거래 1건에서 나왔습니다");
    expect(document.body).not.toHaveTextContent(sentence);
  });

  it("puts no second probability beside the verdict that would seem to contradict it", async () => {
    open((path) => path === PATH ? judged("review", { luck: { status: "fail", numbers: { p_value: "0.757", draws: "2000" } } }) : undefined);
    await screen.findByTestId("cagr");
    expect(screen.getByRole("region", { name: "핵심 숫자" })).not.toHaveTextContent("확률");
  });

  it("names the weak checks of a strategy that is ready, instead of saying there is no problem", async () => {
    open((path) => path === PATH ? judged("paper_ready", { unseen: { status: "weak", numbers: { seen_sharpe: "1", unseen_sharpe: "0.3" } } }) : undefined);
    expect(await screen.findByText(/약한 검사가 \d개 있습니다\(.*안 본 기간/)).toBeInTheDocument();
    expect(screen.queryByText(/문제는 없었습니다/)).toBeNull();
  });

  it("warns that a universe of today's symbols flatters the result", async () => {
    open((path) => path === PATH ? judged("review", {}, { warnings: ["survivorship"] }) : undefined);
    expect(await screen.findByTestId("warnings")).toHaveTextContent("망하거나 상장폐지된 회사가 빠져");
  });

  it("shows a holding plan by its risk and cost, and never as ready", async () => {
    const plan = { rebalances: 12, costs_paid: "15300", yearly_cost_rate: stat("0.0004"), volatility: stat("0.09"), worst_12_months: stat("-0.12"), max_drawdown: stat("0.2"), longest_underwater_sessions: 310 };
    open((path) => path === PATH ? judged("holding_plan", { luck: { status: "not_applicable", numbers: {} }, holding: { status: "fail" } }, { holding_plan: plan }) : undefined);
    expect(await screen.findByTestId("holding-plan")).toHaveTextContent(/가장 나빴던 12개월-12\.0%.*310거래일.*비중 조정12번/);
    expect(screen.getByText("보유 계획")).toBeInTheDocument();
    // There is no rule to improve, so nothing asks for it.
    expect(screen.queryByTestId("open-checks")).toBeNull();
    expect(screen.queryByText("모의투자 가능")).toBeNull();
  });

  it("does not mistake an outcome or a check from a newer server for good news", async () => {
    const strange = judged("brand_new_outcome", { luck: { status: "splendid" } });
    const checks = [...strange.verdict.checks, { name: "moon_phase", status: "fail", code: "moon_phase.fail", reasons: [], numbers: {} }];
    open((path) => path === PATH ? { ...strange, verdict: { ...strange.verdict, checks } } : undefined);
    expect(await screen.findByText("판정을 읽을 수 없음")).toBeInTheDocument();
    expect(screen.queryByText("모의투자 가능")).toBeNull();
    expect(screen.getByTestId("open-checks")).toHaveTextContent("새 검사");
    expect(screen.getByTestId("open-checks")).toHaveTextContent("이 화면이 모르는 검사입니다");
  });

  it("reads in English too", async () => {
    open(() => undefined, tabProps(), "en");
    expect(await screen.findByTestId("luck-answer")).toHaveTextContent("Not clearly better than luck");
    expect(screen.getByText("Needs work")).toBeInTheDocument();
  });
});

const stat = (value: string) => ({ value, low: null, high: null, sample: 2000, missing_reason: null });

describe("running a test", () => {
  it("starts with the default settings, shows progress and then the verdict", async () => {
    const user = userEvent.setup();
    let polls = 0;
    const { sent } = open((path, init) => path === PATH ? (polls < 2 ? NEVER : CURRENT)
      : path === "/quant/jobs" && init?.method === "POST" ? json(running(0), 202)
        : path === `/quant/jobs/${DONE.job_id}` ? (++polls < 2 ? running(2) : DONE) : undefined);
    await user.click(await screen.findByTestId("start-validation"));
    expect(sent("/quant/jobs")[0]?.body).toEqual({ task: { kind: "validation", workflow_id: WORKFLOW, settings: {} } });
    expect(await screen.findByText(/2\/4/, {}, { timeout: 3000 })).toHaveTextContent("약 3초 남음");
    expect(screen.queryByTestId("luck-answer")).toBeNull();
    expect(await screen.findByTestId("luck-answer", {}, { timeout: 4000 })).toBeInTheDocument();
  });

  it("saves the rule on screen first, and tests nothing when it was not saved", async () => {
    const user = userEvent.setup();
    const save = vi.fn(async () => false);
    const { sent } = open((path) => path === PATH ? NEVER : undefined, tabProps({ dirty: true, save }));
    await user.click(await screen.findByRole("button", { name: "저장하고 검증" }));
    await waitFor(() => expect(save).toHaveBeenCalledTimes(1));
    expect(sent("/quant/jobs")).toHaveLength(0);
  });

  it("finds a job again that was started before leaving, and can cancel it", async () => {
    const user = userEvent.setup();
    let cancelled = false;
    const job = () => cancelled ? { ...running(1), state: "cancelled" } : running(1);
    const { sent } = open((path) => path === PATH ? { ...NEVER, overall: "checking", recent_jobs: [{ job_id: DONE.job_id, kind: "validation", state: "running" }] }
      : path === `/quant/jobs/${DONE.job_id}/cancel` ? ((cancelled = true), job()) : path === `/quant/jobs/${DONE.job_id}` ? job() : undefined);
    await user.click(await screen.findByRole("button", { name: "취소" }));
    expect(await screen.findByText("검증 작업을 취소했습니다.")).toBeInTheDocument();
    expect(sent(`/quant/jobs/${DONE.job_id}/cancel`)).toHaveLength(1);
    expect(screen.getByTestId("start-validation")).toBeEnabled();
  });

  it("says why a job ended without a result", async () => {
    open((path) => path === PATH ? { ...NEVER, recent_jobs: [{ job_id: DONE.job_id, kind: "validation", state: "interrupted" }] }
      : path === `/quant/jobs/${DONE.job_id}` ? { ...running(1), state: "interrupted" } : undefined);
    expect(await screen.findByRole("alert")).toHaveTextContent("서버가 다시 시작되어 검증 작업이 끊겼습니다");
  });

  it("leads to the price download with an estimate, then tests by itself", async () => {
    const user = userEvent.setup();
    let loaded = false;
    const { sent } = open((path, init) => path === PATH ? NEVER
      : path === "/quant/jobs" && init?.method === "POST" ? (loaded ? json(running(0), 202) : json({ code: "history_not_loaded", message: "missing", detail: ["KRX:005380"] }, 409))
        : path === "/market/history/backfill" ? ((loaded = true), json({ job_id: "b1", state: "succeeded", paused: false, done_requests: 27, total_requests: 27, eta_seconds: 0, symbols: [] }, 202))
          : path === `/quant/jobs/${DONE.job_id}` ? running(1) : undefined);
    await user.click(await screen.findByTestId("start-validation"));
    const loader = await screen.findByTestId("history-loader");
    expect(loader).toHaveTextContent(/10년 시세가 다 저장되지 않은 종목 1개: 005380/);
    expect(loader).toHaveTextContent("약 70초");
    expect(loader).not.toHaveTextContent("비교용 시장 ETF");
    await user.click(within(loader).getByRole("button", { name: "10년 시세 불러오기" }));
    await waitFor(() => expect(sent("/quant/jobs")).toHaveLength(2));
    expect(sent("/market/history/backfill")[0]?.body).toMatchObject({ symbols: [{ exchange: "KRX", ticker: "005380" }] });
  });

  it("explains the market fund that a rank also needs", async () => {
    const user = userEvent.setup();
    open((path, init) => path === PATH ? NEVER
      : path === "/quant/jobs" && init?.method === "POST" ? json({ code: "history_not_loaded", message: "missing", detail: ["KRX:005380", "KRX:069500"] }, 409) : undefined);
    await user.click(await screen.findByTestId("start-validation"));
    expect(await screen.findByTestId("history-loader")).toHaveTextContent(/005380, 069500.*전략에 없는 종목은 비교용 시장 ETF입니다/);
  });

  it("translates a refusal", async () => {
    const user = userEvent.setup();
    open((path, init) => path === PATH ? NEVER : path === "/quant/jobs" && init?.method === "POST" ? json({ code: "mixed_currencies", message: "KRW and USD", detail: [] }, 422) : undefined);
    await user.click(await screen.findByTestId("start-validation"));
    expect(await screen.findByRole("alert")).toHaveTextContent("원화 종목과 달러 종목을 함께 시험할 수 없습니다");
  });
});

describe("a result that is not the verdict", () => {
  it("reads as normal after an update of the app, not as an error or an edit", async () => {
    open((path) => path === PATH ? { ...CURRENT, status: "stale", overall: null, recent_jobs: [] } : undefined);
    expect(await screen.findByTestId("stale-why")).toHaveTextContent("앱의 검사 방법이 나아져서 다시 검증할 차례입니다. 규칙은 그대로이고 고장이 아닙니다.");
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("hides the old result after an edit until it is asked for, and labels it", async () => {
    const user = userEvent.setup();
    open((path) => path === PATH ? { ...CURRENT, status: "stale", overall: null, revision: 2, recent_jobs: [] } : undefined, tabProps({ revision: 2 }));
    expect(await screen.findByText("다시 검증 필요")).toBeInTheDocument();
    expect(screen.queryByTestId("cagr")).toBeNull();
    await user.click(screen.getByRole("button", { name: "지난 결과 보기 (버전 1)" }));
    expect(await screen.findByTestId("cagr")).toBeInTheDocument();
    expect(screen.getByTestId("stale-verdict")).toHaveTextContent("마지막 검증 뒤에 규칙이나 검사 방법이 바뀌었습니다. 아래는 그 전 결과입니다(버전 1)");
    // A map of the new rule would be read as part of the old verdict.
    expect(screen.queryByRole("button", { name: "지도 만들기" })).toBeNull();
  });

  it("treats unsaved edits the same way", async () => {
    open(() => undefined, tabProps({ dirty: true }));
    expect(await screen.findByText("다시 검증 필요")).toBeInTheDocument();
    expect(screen.queryByTestId("cagr")).toBeNull();
  });

  it("shows changed assumptions as a what-if beside the untouched verdict", async () => {
    const user = userEvent.setup();
    const other = { ...DONE, job_id: "whatif1", what_if: true };
    const { sent } = open((path, init) => path === "/quant/jobs" && init?.method === "POST" ? json(other, 202) : undefined);
    await screen.findByTestId("luck-answer");
    await user.click(screen.getByRole("button", { name: "바꾸기" }));
    await user.click(screen.getByRole("button", { name: "비용 0으로 채우기" }));
    await user.click(screen.getByRole("button", { name: "이 가정으로 시험" }));
    // Zero is sent as an explicit zero, and dates that were not touched stay open.
    expect(sent("/quant/jobs")[0]?.body).toMatchObject({ task: { settings: { commission_rate: "0", slippage_rate: "0", sell_tax_rate: "0", start: null, end: null } } });
    expect(await screen.findByTestId("what-if")).toHaveTextContent("전략의 판정이 아니며");
    expect(screen.queryByText("재검토")).toBeNull();
    await user.click(screen.getByRole("button", { name: "판정으로 돌아가기" }));
    expect(await screen.findByText("재검토")).toBeInTheDocument();
  });

  it("opens on the verdict even when the newest run was a what-if", async () => {
    const user = userEvent.setup();
    const other = { ...DONE, job_id: "whatif1", what_if: true };
    open((path) => path === PATH ? { ...CURRENT, recent_jobs: [{ job_id: "whatif1", kind: "validation", state: "succeeded" }] } : path === "/quant/jobs/whatif1" ? other : undefined);
    await user.click(await screen.findByRole("button", { name: "가정을 바꿔 본 결과 보기" }));
    expect(screen.getByTestId("what-if")).toBeInTheDocument();
  });

  it("refuses a cost that is not a rate", async () => {
    const user = userEvent.setup();
    const { sent } = open(() => undefined);
    await screen.findByTestId("luck-answer");
    await user.click(screen.getByRole("button", { name: "바꾸기" }));
    await user.clear(screen.getByLabelText("수수료 (%)"));
    await user.type(screen.getByLabelText("수수료 (%)"), "12");
    await user.click(screen.getByRole("button", { name: "이 가정으로 시험" }));
    expect(screen.getByRole("alert")).toHaveTextContent("0에서 3 사이");
    expect(sent("/quant/jobs")).toHaveLength(0);
  });
});

describe("trust tests", () => {
  it("draws luck, reshuffling, costs and holding with their readings", async () => {
    open(() => undefined);
    const luck = await screen.findByRole("img", { name: /무작위로 산 2,000번의 총수익 분포/ });
    expect(luck).toHaveTextContent("이 전략");
    expect(screen.getByRole("img", { name: /다시 섞은 2,000번의 연 수익률 분포/ })).toBeInTheDocument();
    const costs = screen.getByRole("region", { name: "비용" });
    expect(within(costs).getAllByRole("row")).toHaveLength(3);
    const holding = screen.getByRole("region", { name: "그냥 보유한 것과 비교" });
    expect(within(holding).getByRole("row", { name: /안 본 기간 전략 \+1\.28%/ })).toBeInTheDocument();
  });

  it("opens the finished map and rolling test of an earlier visit", async () => {
    open(() => undefined);
    const map = await screen.findByRole("region", { name: "값 민감도" });
    expect((await within(map).findAllByRole("cell"))).toHaveLength(25);
    expect(within(map).getByRole("cell", { name: "0.43 지금 값" })).toBeInTheDocument();
    const walk = screen.getByRole("region", { name: "구간을 옮겨 가며 시험" });
    expect(await within(walk).findByText(/시험한 기간의 샤프/)).toHaveTextContent("0.71");
  });

  it("maps with the settings of the verdict, and with chosen values when given", async () => {
    const user = userEvent.setup();
    const { sent } = open((path, init) => path === PATH ? { ...CURRENT, recent_jobs: [] } : path === "/quant/jobs" && init?.method === "POST" ? json(PLANE, 202) : undefined);
    await user.click(await screen.findByRole("button", { name: "지도 만들기" }));
    expect(sent("/quant/jobs")[0]?.body).toEqual({ task: { kind: "parameter_plane", workflow_id: WORKFLOW, settings: {}, axes: [] } });
    const map = screen.getByRole("region", { name: "값 민감도" });
    await user.click(within(map).getByRole("button", { name: "값 직접 고르기" }));
    const values = within(map).getAllByLabelText(/시험할 값/);
    await user.clear(values[0]!);
    await user.type(values[0]!, "10, 20, 40");
    await user.click(within(map).getByRole("button", { name: "다시 실행" }));
    expect(sent("/quant/jobs")[1]?.body).toMatchObject({ task: { axes: [{ node_id: "sma_20", field: "period", values: ["10", "20", "40"] }, { node_id: "sma_5" }] } });
  });

  it("keeps the numbers when the old curves are gone", async () => {
    open((path) => path === `/quant/jobs/${DONE.job_id}` ? json({ code: "not_found", message: "gone" }, 404) : undefined);
    expect(await screen.findByText(/오래된 결과라 곡선이 지워졌습니다/)).toBeInTheDocument();
    expect(screen.getByTestId("cagr")).toHaveTextContent("+0.49%");
  });

  it("ends the histogram at the worst and the best trade of the list", async () => {
    const user = userEvent.setup();
    open(() => undefined);
    const trades = await screen.findByRole("table", { name: "시험에서 끝난 거래" });
    const returns = () => within(trades).getAllByRole("row").slice(1).map((row) => within(row).getAllByRole("cell").at(-1)!.textContent!);
    await user.click(within(trades).getByRole("button", { name: "수익률" }));
    const [best, worst] = [returns()[0]!, returns().at(-1)!];
    expect([worst, best]).toEqual(["-8.98%", "+2.19%"]);
    const figure = screen.getByRole("img", { name: /거래 8회의 수익률 분포/ }).closest("figure")!;
    expect(within(figure).getByText(worst)).toBeInTheDocument();
    expect(within(figure).getByText(best)).toBeInTheDocument();
  });

  it("names the settings that a test varies in the words of the rule", async () => {
    open((path) => path === PATH ? { ...CURRENT, recent_jobs: [] } : path === "/quant/parameters" ? [
      { node_id: "rsi_14", field: "period", value: "14", suggested: ["8", "11", "14"] }, { node_id: "exit", field: "threshold", value: "70", suggested: ["42", "56", "70"] },
    ] : undefined, tabProps({ graph: presetGraph("krx-naver-rsi-30-70") }));
    const walk = await screen.findByRole("region", { name: "구간을 옮겨 가며 시험" });
    expect(await within(walk).findByText("14일 RSI 기간(일)과 파는 조건 14일 RSI 기준값을 20%, 40%씩 바꿉니다.")).toBeInTheDocument();
  });

  it("opens a trade's chart", async () => {
    const user = userEvent.setup();
    open(() => undefined);
    const trades = await screen.findByRole("table", { name: "시험에서 끝난 거래" });
    await user.click(within(trades).getAllByRole("button", { name: "005380 차트 열기" })[0]!);
    expect(navigation.push).toHaveBeenCalledWith("/chart?symbol=KRX%3A005380");
  });
});
