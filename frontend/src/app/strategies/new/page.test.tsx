import { act, cleanup, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import NewStrategyPage from "@/app/strategies/new/page";
import { STRATEGY_TECHNIQUES } from "@/lib/recipes";
import { getOpenStrategy, openStrategyDraft } from "@/lib/strategy-editor-bridge";
import { NEW_DRAFT, readDraft } from "@/lib/strategy-drafts";
import { STRATEGY_PRESETS } from "@/lib/workflow-graph";
import type { WorkflowGraph } from "@/lib/workflow-schemas";
import { fakeClient, json, type Handler } from "@/test/fake-server";
import { renderApp } from "@/test/render-app";

beforeEach(() => window.localStorage.clear());
afterEach(cleanup);

const LONG: WorkflowGraph = {
  ...STRATEGY_PRESETS.find(({ key }) => key === "us-nasdaq-200-day-line")!.graph, id: "dna-069500-sma200", name: "KODEX 200 200일선 위 보유",
};
const READ = {
  status: "compiled", source: "rule_fallback", summary_ko: "", warnings: [], diff: [], suggestions: [], graph: LONG, spec: null,
  understanding: {
    clauses: [
      { text: "코스피200 ETF", start: 0, end: 10, section: "universe", meaning_ko: "KODEX 200 (069500)" },
      { text: "200일선 위일 때만", start: 12, end: 23, section: "entry", meaning_ko: "종가가 200일 이동평균선보다 높을 때" },
      { text: "보유", start: 24, end: 26, section: "exit", meaning_ko: "조건이 깨지면 모두 팔아요" },
    ],
    not_understood: ["보름달이면 두 배"],
    assumptions: [{ section: "size", text_ko: "크기를 말하지 않아 20%로 두었어요." }],
    missing: [],
  },
};

async function openNew(search = "", handle: Handler = () => undefined) {
  const page = await NewStrategyPage({ searchParams: Promise.resolve(Object.fromEntries(new URLSearchParams(search))) });
  const server = fakeClient((path, init) => handle(path, init) ?? (path === "/llm/models" ? { configured: false, default_model: "solar", models: ["a/b"] } : undefined));
  renderApp(page, { client: server.client, path: "/strategies/new", frame: "bar" });
  return { user: userEvent.setup(), server, preview: () => within(screen.getByTestId("new-strategy-preview")), way: (name: RegExp) => screen.getByRole("tab", { name }) };
}

describe("links to a new strategy", () => {
  const technique = () => screen.getByTestId("question-technique");
  const symbol = () => screen.getByTestId("question-symbol");

  it.each(STRATEGY_TECHNIQUES.map(({ key }) => key))("opens a radar %s signal as that technique", async (key) => {
    await openNew(`exchange=KRX&ticker=005930&technique=${key}`);
    expect(technique()).toHaveValue(key);
    expect(symbol()).toHaveTextContent("삼성전자 005930");
    expect(screen.queryByTestId("studio-link-rejected")).not.toBeInTheDocument();
    expect(screen.getByTestId("create-strategy")).toBeEnabled();
  });

  it("keeps a US stock outside the built-in ones, and orders it at market", async () => {
    const { user } = await openNew("exchange=NYSE&ticker=LMT&technique=turtle_breakout");
    expect(symbol()).toHaveTextContent("LMT 뉴욕");
    await user.click(screen.getByTestId("create-strategy"));
    const { graph } = getOpenStrategy()!;
    expect(graph!.nodes.find(({ type }) => type === "ohlcv_data")!.config.symbol).toEqual({ exchange: "NYSE", ticker: "LMT" });
    expect(graph!.nodes.find(({ type }) => type === "order_intent")!.config.order_kind).toBe("market");
  });

  it("keeps the stock but warns when the technique is unknown", async () => {
    await openNew("exchange=NASDAQ&ticker=NVDA&technique=martingale");
    expect(symbol()).toHaveTextContent("NVDA 나스닥");
    expect(screen.getByTestId("studio-link-rejected")).toBeVisible();
  });

  it.each(["exchange=MOON&ticker=005930&technique=dip_buy", "exchange=NASDAQ&ticker=%3Cb%3E&technique=dip_buy", "ticker=NVDA&technique=dip_buy"])(
    "shows the starting answers with a warning for %s", async (search) => {
      await openNew(search);
      expect(symbol()).toHaveTextContent("005930");
      expect(screen.getByTestId("studio-link-rejected")).toBeVisible();
    });

  it("keeps the stock-only links, and starts with a sentence when there is no link", async () => {
    await openNew("stock=MSFT");
    expect(symbol()).toHaveTextContent("MSFT 나스닥");
    cleanup();
    const { way } = await openNew();
    expect(way(/문장으로/)).toHaveAttribute("aria-selected", "true");
    expect(screen.queryByTestId("studio-link-rejected")).not.toBeInTheDocument();
  });
});

describe("by sentence", () => {
  const SENTENCE = "코스피200 ETF가 200일선 위일 때만 보유, 보름달이면 두 배";

  it("shows what each part became and what was left out, before anything is made", async () => {
    const { user, server, preview } = await openNew("", (path) => path === "/strategy-dna/compile" ? READ : undefined);
    await user.type(screen.getByTestId("sentence-input"), `${SENTENCE}{Enter}`);
    await screen.findByTestId("understanding");
    expect(screen.getByTestId("understood-entry")).toHaveTextContent("종가가 200일 이동평균선보다 높을 때“200일선 위일 때만”");
    expect(screen.getByTestId("understood-exit")).toHaveTextContent("조건이 깨지면 모두 팔아요");
    expect(screen.getByTestId("understood-size")).toHaveTextContent("크기를 말하지 않아");
    expect(screen.getByTestId("not-understood")).toHaveTextContent("보름달이면 두 배");
    // Entry and exit are one condition, so they share the period.
    const outline = within(preview().getByTestId("rule-outline"));
    expect(outline.getByTestId("section-entry")).toHaveTextContent(/200일 평균보다 높으면 삽니다/);
    expect(outline.getByTestId("section-exit")).toHaveTextContent(/200일 평균 이하면 모두 팝니다/);
    expect(getOpenStrategy()).toBeNull();
    expect(server.sent("/workflows")).toEqual([]);

    await user.click(screen.getByRole("button", { name: "이해한 부분만으로 편집 시작" }));
    expect(getOpenStrategy()).toMatchObject({ workflowId: "069500-sma200", name: "KODEX 200 200일선 위 보유", revision: 0, dirty: true });
    expect(server.sent("/workflows")).toEqual([]);
  });

  it("offers the sentence it understood, and reads that one when it is pressed", async () => {
    const said = "KODEX 200 종가가 200일 이동평균선보다 높을 때만 보유";
    const { user, server } = await openNew("", (path) => path === "/strategy-dna/compile"
      ? { ...READ, graph: null, understanding: { clauses: [], not_understood: ["코덱스 이백일선 위"], assumptions: [], missing: ["universe", "entry"] }, suggestions: [{ label_ko: "이렇게 이해했습니다", prompt: said }] } : undefined);
    await user.type(screen.getByTestId("sentence-input"), "코덱스 이백일선 위{Enter}");
    expect(await screen.findByTestId("sentence-offers")).toHaveTextContent("이런 뜻이면 누르세요");
    expect(screen.queryByTestId("create-strategy")).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: said }));
    expect(screen.getByTestId("sentence-input")).toHaveValue(said);
    await waitFor(() => expect(server.sent("/strategy-dna/compile").map(({ body }) => (body as { prompt: string }).prompt)).toEqual(["코덱스 이백일선 위", said]));
  });

  it("does not offer a strategy when the sentence is not one, and says what is missing", async () => {
    const { user } = await openNew("", (path) => path === "/strategy-dna/compile"
      ? { ...READ, status: "preset_suggestions", graph: null, understanding: { clauses: READ.understanding.clauses.slice(0, 1), not_understood: [], assumptions: [], missing: ["entry"] } } : undefined);
    await user.type(screen.getByTestId("sentence-input"), "코스피200 ETF{Enter}");
    expect(await screen.findByTestId("understood-entry")).toHaveTextContent("언제 살지 찾지 못했습니다");
    expect(screen.queryByTestId("create-strategy")).not.toBeInTheDocument();
  });

  it("says that the sentence could not be read, and keeps it", async () => {
    const { user } = await openNew("", (path) => path === "/strategy-dna/compile" ? json({ code: "x", message: "down" }, 500) : undefined);
    await user.type(screen.getByTestId("sentence-input"), "삼성전자{Enter}");
    expect(await screen.findByRole("alert")).toHaveTextContent("문장을 읽지 못했습니다");
    expect(screen.getByTestId("sentence-input")).toHaveValue("삼성전자");
  });
});

describe("from the library", () => {
  const rows = () => screen.queryAllByTestId(/^preset-/).map(({ dataset }) => dataset.testid);

  it("filters by method, market and words, shows the rule, then opens it", async () => {
    const { user, way, preview } = await openNew();
    await user.click(way(/모음에서/));
    expect(rows()).toHaveLength(STRATEGY_PRESETS.length);
    await user.click(screen.getByRole("button", { name: /^손절·익절/ }));
    expect(rows()).toEqual(STRATEGY_PRESETS.filter(({ category }) => category === "guard").map(({ key }) => `preset-${key}`));
    await user.click(screen.getByRole("button", { name: "미국" }));
    expect(rows()).toEqual(STRATEGY_PRESETS.filter(({ category, currency }) => category === "guard" && currency === "USD").map(({ key }) => `preset-${key}`));
    await user.type(screen.getByRole("searchbox"), "없는전략");
    expect(screen.getByText(/맞는 전략이 없습니다/)).toBeInTheDocument();
    await user.clear(screen.getByRole("searchbox"));
    await user.type(screen.getByRole("searchbox"), "오닐");
    await user.click(screen.getByTestId("preset-us-pltr-oneil-breakout"));
    expect(preview().getByTestId("section-exit")).toHaveTextContent(/8% 내리면 \(손절\)/);
    await user.click(screen.getByTestId("create-strategy"));
    expect(getOpenStrategy()).toMatchObject({ revision: 0, graph: { execution_policy: "APPROVAL_REQUIRED" } });
  });

  it("takes a free ID when the strategy was already saved once", async () => {
    const { graph } = STRATEGY_PRESETS[0]!;
    const { user, way } = await openNew("", (path) => path === "/workflows" ? [graph] : undefined);
    await user.click(way(/모음에서/));
    await user.click(screen.getByTestId(`preset-${STRATEGY_PRESETS[0]!.key}`));
    await user.click(screen.getByTestId("create-strategy"));
    expect(getOpenStrategy()!.workflowId).toBe(`${graph.id}-2`);
  });
});

describe("four questions", () => {
  it("changes the picture with every answer, and refuses an impossible share", async () => {
    const { user, preview } = await openNew("stock=005930");
    await user.selectOptions(screen.getByTestId("question-technique"), "rsi_reversion");
    expect(preview().getByTestId("section-entry")).toHaveTextContent(/14일 RSI가 35 이하면/);
    const share = screen.getByTestId("question-share");
    await user.clear(share);
    expect(screen.queryByTestId("create-strategy")).not.toBeInTheDocument();
    await user.type(share, "7.5");
    expect(preview().getByTestId("section-size")).toHaveTextContent("7.5%");
    await user.selectOptions(await screen.findByTestId("question-model"), await screen.findByRole("option", { name: "a/b" }));
    await user.selectOptions(screen.getByLabelText("주문 권한"), "DRY_RUN");
    await user.click(screen.getByTestId("create-strategy"));
    const { graph } = getOpenStrategy()!;
    expect(graph!.execution_policy).toBe("DRY_RUN");
    expect(graph!.nodes.find(({ type }) => type === "ai_signal")!.config).toMatchObject({ model: "a/b", require_upstream_bullish: true });
  });
});

describe("blank", () => {
  it("builds RSI 30 / RSI 70 / stop 7% with six clicks after choosing a stock, and saves it", async () => {
    const { user, server, way } = await openNew("", (path, init) => path.startsWith("/workflows?") ? JSON.parse(String(init?.body)) : undefined);
    await user.click(way(/빈 전략/));
    await user.click(screen.getByTestId("blank-069500"));
    expect(screen.getByTestId("missing-entry")).toHaveTextContent("사지 않습니다");
    expect(screen.getByTestId("no-entry")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "사는 조건 추가" }));
    await user.click(screen.getByTestId("start-buy-rsi"));
    await user.click(screen.getByRole("button", { name: "파는 조건" }));
    await user.click(screen.getByTestId("start-sell-rsi"));
    await user.click(within(screen.getByTestId("section-exit")).getByRole("button", { name: "손절" }));
    expect(getOpenStrategy()!.graph!.nodes.filter(({ type }) => type === "indicator")).toHaveLength(1);
    await user.click(screen.getByTestId("save-workflow-btn"));
    await waitFor(() => expect(screen.getByTestId("save-state")).toHaveTextContent("저장됨"));
    expect(server.calls.filter(({ path, method }) => path.startsWith("/workflows") && method === "POST").map(({ path }) => path)).toEqual(["/workflows?expected_revision=0"]);
    expect(window.location.pathname).toBe("/strategies/krx-069500");
  });
});

describe("work that is not saved", () => {
  it("is offered again on the next visit until it is discarded", async () => {
    const { user } = await openNew("stock=AAPL");
    await user.click(screen.getByTestId("create-strategy"));
    const name = getOpenStrategy()!.name;
    await waitFor(() => expect(readDraft(NEW_DRAFT)?.graph.name).toBe(name));
    cleanup();
    await openNew();
    expect(await screen.findByTestId("draft-left")).toHaveTextContent(name);
    await user.click(screen.getByRole("button", { name: "이어서 쓰기" }));
    expect(getOpenStrategy()!.name).toBe(name);
    cleanup();
    await openNew();
    await user.click(await screen.findByRole("button", { name: "버리기" }));
    expect(readDraft(NEW_DRAFT)).toBeNull();
  });

  it("survives a strategy handed over by the agent, one undo away", async () => {
    const { user } = await openNew("stock=AAPL");
    act(() => openStrategyDraft(LONG));
    expect(getOpenStrategy()!.name).toBe(LONG.name);
    act(() => openStrategyDraft({ ...LONG, id: "second", name: "Second" }));
    expect(getOpenStrategy()).toMatchObject({ name: "Second", revision: 0 });
    await user.click(screen.getByRole("button", { name: "되돌리기" }));
    expect(getOpenStrategy()!.name).toBe(LONG.name);
  });
});
