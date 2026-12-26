import { cleanup, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it } from "vitest";

import { StrategyListScreen } from "@/components/strategy/StrategyListScreen";
import { fakeClient, json, NOW, type Handler } from "@/test/fake-server";
import { navigation } from "@/test/navigation";
import { renderApp } from "@/test/render-app";

afterEach(cleanup);

const graph = (id: string, name: string, ticker = "005930") => ({
  schema_version: 1, id, name, description: "", execution_policy: "APPROVAL_REQUIRED",
  nodes: [{ id: "data", type: "ohlcv_data", config: { symbol: { exchange: "KRX", ticker }, interval: "1d", lookback: 60 } }], edges: [],
});
const stat = (value: string | null, missing_reason: string | null = null) => ({ value, missing_reason });
const headline = (cagr: string | null) => ({
  cagr: cagr === null ? stat(null, "short_history") : stat(cagr), excess_cagr: stat("-0.12"), max_drawdown: stat("0.081"),
  closed_trades: 34, trade_unit: "round_trip",
});
const verdict = (workflow_id: string, status: string, overall: string | null, cagr: string | null = "0.05") => ({
  workflow_id, revision: 2, status, overall, headline: status === "never_tested" ? null : headline(cagr),
  tested_revision: status === "never_tested" ? null : 1, tested_at_utc: status === "never_tested" ? null : NOW,
});
const detail = (overall: string) => ({ verdict: { overall, summary: { benchmarks: [{ kind: "buy_and_hold", excess_cagr: stat("-0.12") }, { kind: "matched_exposure", excess_cagr: stat("0.012") }] } } });
const schedule = (schedule_id: string, workflow_id: string, enabled: boolean, extra: object = {}) => ({
  schedule_id, workflow_id, name: `${schedule_id} 일정`, enabled, interval_seconds: 300, market_hours_only: true, execution_policy: "AUTO",
  last_run_at_utc: null, last_status: null, last_error: null, created_at_utc: NOW, updated_at_utc: NOW, ...extra,
});

interface World {
  graphs: ReturnType<typeof graph>[];
  verdicts: ReturnType<typeof verdict>[];
  schedules: ReturnType<typeof schedule>[];
  edited: Record<string, string>;
}

/** Ids say what they are. The best return belongs to a strategy that must not sort first. */
function world(): World {
  return {
    graphs: [graph("untested", "새로 만든 것"), graph("review", "재검토 대상"), graph("ready-old", "통과 오래된"), graph("running", "검증 중인 것"),
      graph("stale", "고친 규칙"), graph("ready-new", "통과 최근", "069500")],
    verdicts: [verdict("untested", "never_tested", null), verdict("review", "current", "review", "0.90"), verdict("ready-old", "current", "paper_ready", "0.01"),
      verdict("running", "never_tested", "checking"), verdict("stale", "stale", null), verdict("ready-new", "current", "paper_ready", null)],
    schedules: [schedule("s-on", "ready-new", true), schedule("s-off", "review", false)],
    edited: { untested: "2026-12-20T00:00:00Z", review: "2026-12-19T00:00:00Z", "ready-old": "2026-12-01T00:00:00Z", running: "2026-12-18T00:00:00Z", stale: "2026-12-17T00:00:00Z", "ready-new": "2026-12-10T00:00:00Z" },
  };
}

const gone = () => new Response(null, { status: 204 });

function serve(state: World, override: Handler = () => undefined): Handler {
  return (path, init) => {
    const special = override(path, init);
    if (special !== undefined) return special;
    const method = init?.method ?? "GET";
    const [route = ""] = path.split("?");
    if (method === "GET" && route === "/workflows") return state.graphs;
    if (route === "/workflow-edit-times") return Object.entries(state.edited).map(([workflow_id, updated_at_utc]) => ({ workflow_id, updated_at_utc }));
    if (method === "GET" && route === "/schedules") return state.schedules;
    if (route === "/quant/verdicts") return state.verdicts;
    if (route.startsWith("/quant/verdicts/")) return detail(route.endsWith("stale") ? "review" : "paper_ready");
    const dependencies = /^\/workflows\/([^/]+)\/dependencies$/.exec(route);
    if (dependencies) return { schedules: state.schedules.filter(({ workflow_id }) => workflow_id === dependencies[1]) };
    const schedulePath = /^\/schedules\/([^/]+)$/.exec(route);
    if (method === "DELETE" && schedulePath) {
      state.schedules = state.schedules.filter(({ schedule_id }) => schedule_id !== schedulePath[1]);
      return gone();
    }
    const one = /^\/workflows\/([^/]+)$/.exec(route);
    if (one && method === "GET") return state.graphs.find(({ id }) => id === one[1]);
    if (one && method === "DELETE") {
      state.graphs = state.graphs.filter(({ id }) => id !== one[1]);
      return gone();
    }
    return undefined;
  };
}

function open(state = world(), override?: Handler) {
  const server = fakeClient(serve(state, override));
  renderApp(<StrategyListScreen />, { client: server.client, path: "/strategies", frame: "bar" });
  return { ...server, state, deletes: () => server.calls.filter(({ method }) => method === "DELETE").map(({ path }) => path) };
}

const table = () => screen.findByRole("table", { name: "저장한 전략" });
const names = async () => within(await table()).getAllByRole("row").slice(1).map((row) => within(row).getAllByRole("link")[0]?.textContent);
const rowOf = async (name: string) => within(await table()).getByRole("link", { name }).closest("tr") as HTMLElement;

describe("what the list says", () => {
  it("sorts by verdict, then last edited, never by return", async () => {
    open();
    expect(await screen.findAllByText("모의투자 가능", { selector: "td span" })).toHaveLength(2);
    await waitFor(async () => expect(await names()).toEqual(["통과 최근", "통과 오래된", "재검토 대상", "검증 중인 것", "고친 규칙", "새로 만든 것"]));
  });

  it("shows untested, running, stale and uncomputable differently and never as zero", async () => {
    open();
    await screen.findByText("다시 검증 필요", { selector: "span" });

    const untested = await rowOf("새로 만든 것");
    expect(within(untested).getByText("검증 전", { selector: "span:not(.sr-only)" })).toBeVisible();
    expect(within(untested).getByRole("link", { name: "새로 만든 것 검증하기" })).toHaveAttribute("href", "/strategies/untested?tab=test");
    expect(within(untested).getAllByText("—")).toHaveLength(5);

    const running = await rowOf("검증 중인 것");
    expect(within(running).getByText("검증 중")).toBeVisible();
    expect(within(running).getAllByText("계산 중")).toHaveLength(5);

    const stale = await rowOf("고친 규칙");
    const again = within(stale).getByRole("link", { name: "고친 규칙 다시 검증 필요" });
    expect(again).toHaveAttribute("href", "/strategies/stale?tab=test");
    expect(again.title).toContain("이전 판정: 재검토");
    expect(within(stale).getAllByText("이전")).toHaveLength(4);

    const missing = await rowOf("통과 최근");
    expect(within(missing).getByText("계산 불가")).toHaveAttribute("title", "기간이 짧아 계산할 수 없습니다");
    expect(within(missing).getByText("+1.2%p")).toBeVisible();
    expect(within(missing).getByText("-12.0%p")).toBeVisible();
    expect(within(missing).getByText("-8.1%")).toBeVisible();
    expect(within(await table()).queryByText(/^0(\.0)?%/)).not.toBeInTheDocument();
  });

  it("says which strategies are running", async () => {
    const state = world();
    state.schedules.push(schedule("s-broken", "ready-old", true, { last_error: "broker down" }));
    open(state);
    expect(await within(await rowOf("통과 최근")).findByText("모의투자 자동매매")).toBeVisible();
    expect(within(await rowOf("통과 오래된")).getByText("실행 오류")).toHaveAttribute("title", "모의투자 자동매매: 증권사가 이유를 알 수 없게 거절했습니다.");
    expect(within(await rowOf("재검토 대상")).getByText("멈춤")).toBeVisible();
    expect(within(await rowOf("새로 만든 것")).getByText("일정 없음")).toBeVisible();
  });

  it("shows the stricter permission that the server applies, not the one of the schedule", async () => {
    const state = world();
    state.schedules.push(schedule("s-strict", "untested", true, { execution_policy: "AUTO", effective_execution_policy: "APPROVAL_REQUIRED" }));
    open(state);
    const row = await rowOf("새로 만든 것");
    expect(await within(row).findByText("내 승인 후 주문")).toBeVisible();
    expect(within(row).queryByText("모의투자 자동매매")).not.toBeInTheDocument();
  });

  it("never turns a failed read into 'not tested' or 'no schedule'", async () => {
    open(world(), (path) => (path.startsWith("/quant/verdicts") || path.startsWith("/schedules")
      ? json({ code: "down", message: "서버가 응답하지 않습니다" }, 503) : undefined));
    expect(await screen.findByText(/일정을 읽지 못해/)).toBeVisible();
    expect(screen.getByText(/검증 결과를 읽지 못해/)).toBeVisible();
    const row = await rowOf("새로 만든 것");
    expect(within(row).queryByText("일정 없음")).not.toBeInTheDocument();
    expect(within(row).queryByText("검증 전")).not.toBeInTheDocument();
    expect(within(row).getAllByText("확인 안 됨").length).toBeGreaterThanOrEqual(2);
  });

  it("searches by name or ticker and filters by verdict and state", async () => {
    const user = userEvent.setup();
    open();
    await screen.findByText("다시 검증 필요", { selector: "span" });
    await user.type(screen.getByRole("searchbox", { name: "전략 검색" }), "069500");
    expect(await names()).toEqual(["통과 최근"]);
    await user.clear(screen.getByRole("searchbox", { name: "전략 검색" }));
    await user.selectOptions(screen.getByRole("combobox", { name: "판정으로 거르기" }), "paper_ready");
    expect(await names()).toEqual(["통과 최근", "통과 오래된"]);
    await user.selectOptions(screen.getByRole("combobox", { name: "상태로 거르기" }), "running");
    expect(await names()).toEqual(["통과 최근"]);
    await user.selectOptions(screen.getByRole("combobox", { name: "상태로 거르기" }), "paused");
    expect(screen.getByText("조건에 맞는 전략이 없습니다")).toBeVisible();
    await user.click(screen.getAllByRole("button", { name: "필터 지우기" })[0]!);
    expect(await names()).toHaveLength(6);
  });

  it("opens a row and links to the race and a new strategy", async () => {
    const user = userEvent.setup();
    open();
    const row = await rowOf("재검토 대상");
    row.focus();
    await user.keyboard("{Enter}");
    expect(navigation.push).toHaveBeenCalledWith("/strategies/review");
    expect(screen.getByRole("link", { name: "모의 경주" })).toHaveAttribute("href", "/strategies/race");
    expect(screen.getByRole("link", { name: "새 전략" })).toHaveAttribute("href", "/strategies/new");
  });

  it("offers a new strategy when there is none", async () => {
    open({ graphs: [], verdicts: [], schedules: [], edited: {} });
    expect(await screen.findByText("저장한 전략이 없습니다")).toBeVisible();
    expect(screen.getAllByRole("link", { name: "새 전략" })).toHaveLength(2);
  });
});

describe("what is traded", () => {
  it("names every kind of universe under the strategy's name", async () => {
    const state = world();
    state.graphs = [graph("one", "한 종목")];
    state.graphs.push(
      { ...graph("basket", "비중"), nodes: [{ id: "r", type: "rebalance_allocator", config: { target_weights: { "KRX:005930": "0.5", "KRX:069500": "0.5" } } }] } as never,
      { ...graph("rank", "순위"), nodes: [{ id: "u", type: "universe_rank", config: { symbols: [{ exchange: "KRX", ticker: "005930" }, { exchange: "KRX", ticker: "069500" }, { exchange: "KRX", ticker: "000660" }] } }] } as never,
    );
    state.verdicts = [];
    open(state);
    expect(await within(await rowOf("한 종목")).findByText(/삼성전자 005930/)).toBeVisible();
    expect(await within(await rowOf("비중")).findByText(/삼성전자 005930 외 1/)).toBeVisible();
    expect(within(await rowOf("순위")).getByText("3종목 중 순위 선정")).toBeVisible();
  });
});

describe("comparing", () => {
  it("takes two to five tested strategies", async () => {
    const user = userEvent.setup();
    const state = world();
    state.graphs = ["a", "b", "c", "d", "e", "f"].map((id) => graph(id, id));
    state.graphs.push(graph("untested", "untested"));
    state.verdicts = state.graphs.map(({ id }) => verdict(id, id === "untested" ? "never_tested" : "current", id === "untested" ? null : "review"));
    open(state);
    const pick = (name: string) => screen.getByRole("checkbox", { name: `${name} 비교에 담기` });
    await waitFor(() => expect(pick("a")).toBeEnabled());
    expect(pick("untested")).toBeDisabled();
    expect(screen.getByRole("button", { name: "비교" })).toBeDisabled();
    await user.click(pick("a"));
    await user.click(pick("b"));
    expect(screen.getByRole("link", { name: "비교" })).toHaveAttribute("href", "/strategies/compare?ids=a,b");
    for (const name of ["c", "d", "e"]) await user.click(pick(name));
    expect(pick("f")).toBeDisabled();
    expect(navigation.push).not.toHaveBeenCalled();
  });
});

describe("duplicating", () => {
  it("saves a copy under a free id without ever overwriting", async () => {
    const user = userEvent.setup();
    const server = open(world(), (path, init) => {
      if (init?.method !== "POST" || !path.startsWith("/workflows")) return undefined;
      const body = JSON.parse(String(init.body)) as { id: string };
      return body.id === "review-2" ? json({ code: "workflow_revision_conflict", message: "exists" }, 409) : json(body, 201);
    });
    await user.click(await screen.findByRole("button", { name: "재검토 대상 복제" }));
    expect(await screen.findByRole("link", { name: "사본 열기" })).toHaveAttribute("href", "/strategies/review-3");
    const saves = server.calls.filter(({ method }) => method === "POST");
    expect(saves.map(({ path }) => path)).toEqual(["/workflows?expected_revision=0", "/workflows?expected_revision=0"]);
    expect(saves[1]?.body).toMatchObject({ id: "review-3", name: "재검토 대상 사본" });
  });
});

describe("deleting", () => {
  const ask = async (name: string) => {
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: `${name} 삭제` }));
    return { user, dialog: await screen.findByRole("alertdialog") };
  };

  it("refuses while a schedule is enabled and points to where to pause it", async () => {
    const server = open();
    const { dialog } = await ask("통과 최근");
    expect(await within(dialog).findByText("s-on 일정")).toBeVisible();
    expect(within(dialog).getByRole("link", { name: "운용 탭 열기" })).toHaveAttribute("href", "/strategies/ready-new?tab=run");
    expect(within(dialog).queryByRole("button", { name: "삭제" })).not.toBeInTheDocument();
    expect(server.deletes()).toEqual([]);
  });

  it("names the paused schedule and removes it after the strategy", async () => {
    const server = open();
    const { user, dialog } = await ask("재검토 대상");
    expect(await within(dialog).findByText("s-off 일정")).toBeVisible();
    await user.click(within(dialog).getByRole("button", { name: "삭제" }));
    expect(await screen.findByText("‘재검토 대상’ 전략을 삭제했습니다.")).toBeVisible();
    expect(server.deletes()).toEqual(["/workflows/review", "/schedules/s-off"]);
    await waitFor(() => expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument());
  });

  it("deletes nothing when a schedule was enabled after the dialog opened", async () => {
    const server = open();
    const { user, dialog } = await ask("재검토 대상");
    await within(dialog).findByText("s-off 일정");
    server.state.schedules = [schedule("s-off", "review", true)];
    await user.click(within(dialog).getByRole("button", { name: "삭제" }));
    expect(await within(dialog).findByText(/그사이 일정이 바뀌었습니다/)).toBeVisible();
    expect(server.deletes()).toEqual([]);
  });

  it("explains a refusal by the server and keeps the schedules", async () => {
    const state = world();
    const server = open(state, (path, init) => {
      if (init?.method !== "DELETE" || path !== "/workflows/review") return undefined;
      state.schedules = [schedule("s-off", "review", true)];
      return json({ code: "workflow_dependency_conflict", message: "Cannot delete workflow", detail: ["s-off"] }, 409);
    });
    const { user, dialog } = await ask("재검토 대상");
    await within(dialog).findByText("s-off 일정");
    await user.click(within(dialog).getByRole("button", { name: "삭제" }));
    expect(await within(dialog).findByText(/서버가 삭제를 거절했습니다/)).toBeVisible();
    expect(server.deletes()).toEqual(["/workflows/review"]);
  });

  it("deletes nothing when the schedules cannot be read", async () => {
    const server = open(world(), (path) => (path.endsWith("/dependencies") ? json({ code: "down", message: "no" }, 503) : undefined));
    const { dialog } = await ask("재검토 대상");
    expect(await within(dialog).findByText(/일정을 확인하지 못해/)).toBeVisible();
    expect(within(dialog).queryByRole("button", { name: "삭제" })).not.toBeInTheDocument();
    expect(server.deletes()).toEqual([]);
  });

  it("says when a paused schedule is left behind and removes it on request", async () => {
    let fail = true;
    const server = open(world(), (path, init) => (fail && init?.method === "DELETE" && path === "/schedules/s-off"
      ? json({ code: "down", message: "no" }, 503) : undefined));
    const { user, dialog } = await ask("재검토 대상");
    await within(dialog).findByText("s-off 일정");
    await user.click(within(dialog).getByRole("button", { name: "삭제" }));
    expect(await within(dialog).findByText(/멈춘 일정을 지우지 못했습니다/)).toBeVisible();
    fail = false;
    await user.click(within(dialog).getByRole("button", { name: "일정 다시 지우기" }));
    await waitFor(() => expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument());
    expect(server.deletes()).toEqual(["/workflows/review", "/schedules/s-off", "/schedules/s-off"]);
  });
});
