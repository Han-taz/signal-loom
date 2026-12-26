import { cleanup, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { CompareScreen, indexedLines } from "@/components/compare/CompareScreen";
import { fakeClient, json, type Handler } from "@/test/fake-server";
import { renderApp } from "@/test/render-app";
import { presetGraph, QUANT, WORKFLOW } from "@/test/strategy-tabs";

vi.mock("@/components/chart/EquityDrawdownChart", () => ({ EquityDrawdownChart: ({ lines }: { lines: { label: string }[] }) => <div data-testid="equity">{lines.map(({ label }) => label).join("|")}</div> }));
afterEach(cleanup);

const IDS = Array.from({ length: 6 }, (_, index) => `s${index}`);
const graph = (id: string) => ({ ...presetGraph(WORKFLOW), id, name: `전략 ${id}` });
const stat = (value: string) => ({ value, low: null, high: null, sample: 2000, missing_reason: null });
function open(ids: string[], handle: Handler = () => undefined) {
  const server = fakeClient((path, init) => {
    const answer = handle(path, init);
    if (answer !== undefined) return answer;
    if (path === "/quant/verdicts") return [...IDS.map((id) => ({ workflow_id: id, status: "current", overall: "review" })), { workflow_id: "untested", status: "never_tested", overall: null }];
    if (path === "/workflows") return IDS.map(graph);
    const id = /^\/(?:quant\/verdicts|workflows)\/(s\d)$/.exec(path)?.[1];
    if (id) return path.startsWith("/workflows") ? graph(id) : { ...QUANT.verdict, workflow_id: id };
    if (path.startsWith("/quant/jobs/")) return QUANT.validation;
    if (path === "/quant/portfolio") return { sample: 1200, correlations: [{ first: "a", second: "b", correlation: stat("0.31") }], cagr: stat("0.02"), sharpe: stat("0.9"), max_drawdown: stat("0.03") };
    return undefined;
  });
  renderApp(<CompareScreen initialIds={ids} />, { client: server.client, frame: "bar" });
  return server;
}

describe("comparing tests", () => {
  it("puts verdicts, checks and unseen results above returns, side by side", async () => {
    const { sent } = open(["s0", "s1"]);
    const table = await screen.findByRole("table", { name: "검증 결과 비교" });
    const heads = within(table).getAllByRole("rowheader").map((cell) => cell.textContent);
    expect(heads[0]).toBe("판정");
    expect(heads.indexOf("그냥 보유한 것과 비교")).toBeLessThan(heads.indexOf("안 본 기간 연 수익률"));
    expect(heads.indexOf("안 본 기간 연 수익률")).toBeLessThan(heads.findIndex((text) => text?.startsWith("연 수익률")));
    expect(screen.getByTestId("equity")).toHaveTextContent("전략 s0|전략 s1");
    expect(sent("/quant/portfolio")[0]?.body).toMatchObject({ members: [{ weight: "0.5000" }, { weight: "0.5000" }] });
    expect(screen.getByText("0.31")).toBeInTheDocument();
    expect(screen.getByText(/검증하지 않은 전략 1개는 빠져 있습니다/)).toBeInTheDocument();
  });

  it("stops at five and remembers the choice in the address", async () => {
    const user = userEvent.setup();
    open(IDS.slice(0, 4));
    await user.click(await screen.findByRole("checkbox", { name: /전략 s4/ }));
    expect(screen.getByRole("checkbox", { name: /전략 s5/ })).toBeDisabled();
    expect(window.location.search).toBe("?ids=s0,s1,s2,s3,s4");
  });

  it("does not add won and dollars together, and marks an outdated test", async () => {
    const { verdict } = QUANT.verdict;
    const { sent } = open(["s0", "s1"], (path) => path === "/quant/verdicts/s1"
      ? { ...QUANT.verdict, status: "stale", overall: null, verdict: { ...verdict, summary: { ...verdict.summary, assumptions: { ...verdict.summary.assumptions, currency: "USD" } } } } : undefined);
    expect(await screen.findByText(/원화 전략과 달러 전략이 섞여/)).toBeInTheDocument();
    expect(screen.getByText("다시 검증 필요")).toBeInTheDocument();
    expect(sent("/quant/portfolio")).toHaveLength(0);
  });

  it("explains when the curves are gone, and keeps the numbers", async () => {
    open(["s0"], (path) => path.startsWith("/quant/jobs/") ? json({ code: "not_found", message: "gone" }, 404) : undefined);
    expect(await screen.findByText(/저장된 곡선이 없습니다/)).toBeInTheDocument();
    await waitFor(() => expect(screen.getByText("46회")).toBeInTheDocument());
  });
});

describe("indexedLines", () => {
  it("starts every line at 100 on the first shared day", () => {
    const lines = indexedLines([
      { id: "a", name: "A", days: ["2026-01-01", "2026-01-02", "2026-01-05"], values: ["50", "200", "300"] },
      { id: "b", name: "B", days: ["2026-01-02", "2026-01-05", "2026-01-06"], values: ["10", "5", "9"] },
    ]);
    expect(lines.map(({ points }) => points.map(({ date, value }) => [date, Number(value)]))).toEqual([[["2026-01-02", 100], ["2026-01-05", 150]], [["2026-01-02", 100], ["2026-01-05", 50]]]);
  });
});
