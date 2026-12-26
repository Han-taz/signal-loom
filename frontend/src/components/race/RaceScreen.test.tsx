import { cleanup, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { RaceScreen } from "@/components/race/RaceScreen";
import type { ShadowEntryView, ShadowLeaderboardResponse } from "@/lib/shadow-schemas";
import { fakeClient, json, status, type Handler } from "@/test/fake-server";
import { renderApp } from "@/test/render-app";
import { presetGraph, schedule } from "@/test/strategy-tabs";

vi.mock("@/components/chart/EquityDrawdownChart", () => ({
  EquityDrawdownChart: ({ lines }: { lines: { label: string; points: { value: string }[] }[] }) => <div data-testid="equity">{lines.map(({ label, points }) => `${label} ${points.at(-1)?.value}`).join("|")}</div>,
}));
afterEach(cleanup);

function buildEntry(overrides: Partial<ShadowEntryView> = {}): ShadowEntryView {
  const base: ShadowEntryView = {
    entry_id: "entry-graduated",
    arena_id: "arena-kr-1",
    workflow_id: "wf-sma",
    workflow_name: "삼성전자 골든크로스",
    is_benchmark: false,
    rank: 1,
    status: "graduated",
    enrolled_graph_hash: "aaaa1111bbbb2222",
    live_graph_hash: "aaaa1111bbbb2222",
    version_intact: true,
    cash_krw: "5200000",
    cash_usd: "0",
    equity_krw: "10850000",
    equity_usd: "0",
    peak_equity_krw: "10900000",
    peak_equity_usd: "0",
    net_return_pct: "0.0850",
    benchmark_alpha_pct: "0.0350",
    max_drawdown_pct: "0.0420",
    trading_days_observed: 45,
    total_fills: 14,
    closed_trades: 7,
    winning_trades: 5,
    win_rate_pct: "0.7143",
    halt_count: 0,
    positions: [],
    equity_curve: [
      {
        tick_id: "tick-1",
        entry_id: "entry-graduated",
        trading_date: "2026-10-01",
        timestamp_utc: "2026-10-01T02:00:00Z",
        equity_krw: "10000000",
        equity_usd: "0",
        cash_krw: "10000000",
        cash_usd: "0",
        drawdown_pct: "0",
        net_return_pct: "0",
      },
      {
        tick_id: "tick-2",
        entry_id: "entry-graduated",
        trading_date: "2026-12-18",
        timestamp_utc: "2026-12-18T02:00:00Z",
        equity_krw: "10850000",
        equity_usd: "0",
        cash_krw: "5200000",
        cash_usd: "0",
        drawdown_pct: "0.0420",
        net_return_pct: "0.0850",
      },
    ],
    graduation: {
      eligible: true,
      required_passed_count: 5,
      required_total_count: 5,
      trading_days_observed: 45,
      min_trading_days: 45,
      checks: [
        {
          gate_id: "min_trading_days",
          label_ko: "최소 실전 관측 거래일",
          required: true,
          passed: true,
          observed: "45",
          threshold: "45",
          detail: "45 / 45 거래일",
        },
        {
          gate_id: "max_drawdown",
          label_ko: "최대 낙폭 (MDD) 한도",
          required: true,
          passed: true,
          observed: "0.0420",
          threshold: "0.1000",
          detail: "최대 낙폭 4.20% (한도 10.00% 이하)",
        },
        {
          gate_id: "min_closed_trades",
          label_ko: "최소 완결 거래 수",
          required: true,
          passed: true,
          observed: "7",
          threshold: "5",
          detail: "7 / 5회 완결",
        },
        {
          gate_id: "positive_net_return",
          label_ko: "수수료·세금 반영 순수익률",
          required: true,
          passed: true,
          observed: "0.0850",
          threshold: "0.0000",
          detail: "순수익률 +8.50% (기준 0.00% 초과)",
        },
        {
          gate_id: "version_integrity",
          label_ko: "전략 무결성 및 무오류 가동",
          required: true,
          passed: true,
          observed: "0",
          threshold: "0",
          detail: "전략 규칙 유지 및 무오류 가동",
        },
        {
          gate_id: "beat_benchmark",
          label_ko: "단순보유 대비 초과수익 (알파)",
          required: false,
          passed: true,
          observed: "0.0350",
          threshold: "0",
          detail: "알파 +3.50%",
        },
      ],
      blocking_reasons: [],
      benchmark_alpha_pct: "0.0350",
    },
    promoted_schedule_id: null,
    enrolled_at_utc: "2026-10-01T00:00:00Z",
    graduated_at_utc: "2026-12-18T02:00:00Z",
    promoted_at_utc: null,
    updated_at_utc: "2026-12-18T02:00:00Z",
  };
  return { ...base, ...overrides };
}

function buildLeaderboard(): ShadowLeaderboardResponse {
  const graduated = buildEntry();
  const inProgress = buildEntry({
    entry_id: "entry-progress",
    workflow_id: "wf-rsi",
    workflow_name: "삼성전자 RSI 반등",
    rank: 2,
    status: "active",
    net_return_pct: "0.0210",
    benchmark_alpha_pct: "-0.0290",
    max_drawdown_pct: "0.0310",
    trading_days_observed: 18,
    closed_trades: 3,
    winning_trades: 2,
    win_rate_pct: "0.6667",
    graduated_at_utc: null,
    graduation: {
      eligible: false,
      required_passed_count: 3,
      required_total_count: 5,
      trading_days_observed: 18,
      min_trading_days: 45,
      checks: graduated.graduation.checks,
      blocking_reasons: ["min_trading_days", "min_closed_trades"],
      benchmark_alpha_pct: "-0.0290",
    },
  });
  const drifted = buildEntry({
    entry_id: "entry-drifted",
    workflow_id: "wf-mom",
    workflow_name: "삼성전자 모멘텀 추세",
    rank: 3,
    status: "invalidated_edited",
    version_intact: false,
    live_graph_hash: "ffff9999eeee8888",
    net_return_pct: "0.0600",
    benchmark_alpha_pct: "0.0100",
    graduation: {
      ...graduated.graduation,
      eligible: false,
      required_passed_count: 4,
      blocking_reasons: ["version_integrity"],
    },
  });
  const benchmark = buildEntry({
    entry_id: "bench-kr-1",
    workflow_id: "__benchmark_buy_and_hold__",
    workflow_name: "단순보유 (Buy & Hold)",
    is_benchmark: true,
    rank: null,
    status: "active",
    net_return_pct: "0.0500",
    benchmark_alpha_pct: null,
    max_drawdown_pct: "0.0600",
    trading_days_observed: 45,
  });

  return {
    arena: {
      arena_id: "arena-kr-1",
      name: "삼성전자 3파전 스타터 아레나",
      description: "동일 시세 격리 대결",
      currency: "KRW",
      initial_cash_krw: "10000000",
      initial_cash_usd: "0",
      benchmark_symbol: { exchange: "KRX", ticker: "005930" },
      tick_interval_seconds: 300,
      policy: {
        min_trading_days: 45,
        max_drawdown_pct: "0.10",
        min_closed_trades: 5,
        min_net_return_pct: "0",
        require_beat_benchmark: false,
      },
      status: "active",
      last_tick_at_utc: "2026-12-18T02:00:00Z",
      last_tick_id: "tick-arena-kr-1-1797559200",
      created_at_utc: "2026-10-01T00:00:00Z",
      updated_at_utc: "2026-12-18T02:00:00Z",
    },
    entries: [graduated, inProgress, drifted],
    benchmark,
    latest_evidence: null,
    recent_fills: [],
  };
}

const BOARD = buildLeaderboard();
const SAVED = [presetGraph("krx-hyundai-aligned-averages"), presetGraph("krx-kb-bollinger-to-middle"), presetGraph("us-nvda-macd-trend")];
function open(handle: Handler = () => undefined, arenas = [BOARD.arena]) {
  const server = fakeClient((path, init) => handle(path, init) ?? (path === "/shadow/arenas" && init?.method !== "POST" ? arenas
    : path === `/shadow/arenas/${BOARD.arena.arena_id}` ? BOARD : path === "/workflows" ? SAVED : undefined));
  renderApp(<RaceScreen />, { client: server.client, frame: "bar" });
  return server;
}
const row = async (name: RegExp) => within(await screen.findByRole("table", { name: "경주 순위" })).getByRole("row", { name });

describe("making a race", () => {
  it("enters any saved strategies of one market with equal cash and chosen conditions", async () => {
    const user = userEvent.setup();
    const { sent } = open((path, init) => path === "/shadow/arenas" && init?.method === "POST" ? json(BOARD, 201) : undefined, []);
    await user.click(await screen.findByLabelText(SAVED[0]!.name));
    await user.click(screen.getByLabelText(SAVED[1]!.name));
    // A dollar strategy cannot race with won.
    expect(screen.queryByLabelText(SAVED[2]!.name)).toBeNull();
    await user.clear(screen.getByLabelText("최대 낙폭 한도 (%)"));
    await user.type(screen.getByLabelText("최대 낙폭 한도 (%)"), "7.5");
    await user.click(screen.getByRole("button", { name: "경주 시작" }));
    await waitFor(() => expect(sent("/shadow/arenas")).toHaveLength(1));
    expect(sent("/shadow/arenas")[0]?.body).toEqual({
      name: "내 전략 경주", currency: "KRW", workflow_ids: [SAVED[0]!.id, SAVED[1]!.id], benchmark_symbol: { exchange: "KRX", ticker: "069500" }, initial_cash_krw: "10000000",
      policy: { min_trading_days: 45, max_drawdown_pct: "0.075", min_closed_trades: 5, min_net_return_pct: "0", require_beat_benchmark: false },
    });
  });

  it("still offers the ready-made example, and refuses an empty race", async () => {
    const user = userEvent.setup();
    const { sent } = open((path, init) => path === "/shadow/arenas" && init?.method === "POST" ? json(BOARD, 201) : undefined, []);
    await user.click(await screen.findByRole("button", { name: "경주 시작" }));
    expect(screen.getByRole("alert")).toHaveTextContent("전략을 하나 이상 고르세요");
    await user.click(screen.getByRole("button", { name: /예시로 시작/ }));
    await waitFor(() => expect(sent("/shadow/arenas")[0]?.body).toEqual({ starter_preset: "kr_samsung_race" }));
  });
});

describe("a running race", () => {
  it("compares return, holding, fall, trades and progress on one table and one chart", async () => {
    open();
    expect(await row(/삼성전자 골든크로스/)).toHaveTextContent("+8.50%+3.50%-4.2%5 / 745/45운용 가능");
    expect(await row(/그냥 보유/)).toHaveTextContent("+5.00%—-6%");
    expect(screen.getByTestId("equity")).toHaveTextContent(/삼성전자 골든크로스 108\.50*\|.*그냥 보유/);
  });

  it("checks once without skipping market hours, and explains a closed market", async () => {
    const user = userEvent.setup();
    const { sent } = open((path) => path.endsWith("/tick") ? { arena_id: "a", tick_id: "t", as_of_utc: "2026-12-25T00:00:00Z", skipped_idempotent: false, skipped_market_closed: true, evidence_hash: null, entries_processed: 0, fills_recorded: 0, newly_graduated_entry_ids: [], invalidated_entry_ids: [] } : undefined);
    await user.click(await screen.findByRole("button", { name: "지금 확인" }));
    expect(await screen.findByText(/정규장이 아니어서 확인하지 않았습니다/)).toBeInTheDocument();
    expect(sent("/shadow/arenas/arena-kr-1/tick")[0]?.body).toEqual({ force_market_hours: false });
  });

  it("lets another saved strategy join and one leave after a confirmation", async () => {
    const user = userEvent.setup();
    const { calls, sent } = open((path, init) => path.endsWith("/entries") && init?.method === "POST" ? json(buildEntry({ workflow_name: "새 전략" }), 201) : init?.method === "DELETE" ? buildEntry({ status: "withdrawn" }) : undefined);
    await screen.findByRole("option", { name: SAVED[0]!.name });
    await user.selectOptions(screen.getByLabelText("참가시킬 전략"), SAVED[0]!.id);
    await waitFor(() => expect(sent("/shadow/arenas/arena-kr-1/entries")[0]?.body).toEqual({ workflow_id: SAVED[0]!.id }));
    await user.click(within(await row(/삼성전자 RSI/)).getByRole("button", { name: "빼기" }));
    expect(calls.some(({ method }) => method === "DELETE")).toBe(false);
    await user.click(within(await screen.findByRole("alertdialog")).getByRole("button", { name: "빼기" }));
    await waitFor(() => expect(calls.filter(({ method }) => method === "DELETE").map(({ path }) => path)).toEqual(["/shadow/entries/entry-progress"]));
  });

  it("locks an edited strategy out of promotion and restarts it from day 0", async () => {
    const user = userEvent.setup();
    const { sent } = open((path) => path.endsWith("/fork") ? json(buildEntry({ entry_id: "entry-new" }), 201) : undefined);
    const edited = await row(/삼성전자 모멘텀 추세/);
    expect(edited).toHaveTextContent("규칙이 바뀜");
    expect(within(edited).getByRole("button", { name: "조건 보기" })).toBeDisabled();
    await user.click(within(edited).getByRole("button", { name: "0일부터 다시" }));
    await waitFor(() => expect(sent("/shadow/entries/entry-drifted/fork")).toHaveLength(1));
  });
});

describe("promotion", () => {
  const promoted = json.bind(null, { entry: buildEntry({ status: "promoted" }), schedule: schedule(), trading_mode: "paper", message: "ok" });

  it("shows all five conditions, asks for PAPER again and defaults to approval", async () => {
    const user = userEvent.setup();
    const { calls, sent } = open((path) => path.endsWith("/promote") ? promoted() : undefined);
    await user.click(within(await row(/삼성전자 골든크로스/)).getByRole("button", { name: "운용으로 넘기기" }));
    const dialog = await screen.findByRole("alertdialog");
    expect(within(dialog).getAllByText("충족")).toHaveLength(6);
    expect(within(dialog).getByTestId("gate-max_drawdown")).toHaveTextContent("-4.2%, 한도 -10%");
    const checks = () => calls.filter(({ path }) => path === "/system/status").length;
    const before = checks();
    await user.click(within(dialog).getByRole("button", { name: "모의 운용 시작" }));
    await waitFor(() => expect(sent("/shadow/entries/entry-graduated/promote")[0]?.body).toMatchObject({ confirm: true, target_policy: "APPROVAL_REQUIRED", market_hours_only: true }));
    expect(checks()).toBe(before + 1);
  });

  it("offers no promotion before the conditions are met", async () => {
    const user = userEvent.setup();
    open();
    await user.click(within(await row(/삼성전자 RSI/)).getByRole("button", { name: "조건 보기" }));
    expect(within(await screen.findByRole("alertdialog")).queryByRole("button", { name: /모의 운용 시작/ })).toBeNull();
  });

  it("promotes nothing when the account is no longer on paper", async () => {
    const user = userEvent.setup();
    let mode = "paper";
    const { sent } = open((path) => path === "/system/status" ? status({ mode }) : undefined);
    await user.click(within(await row(/삼성전자 골든크로스/)).getByRole("button", { name: "운용으로 넘기기" }));
    mode = "live";
    await user.click(await screen.findByRole("button", { name: "모의 운용 시작" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("운용으로 넘기지 못했습니다");
    expect(sent("/shadow/entries/entry-graduated/promote")).toHaveLength(0);
  });
});
