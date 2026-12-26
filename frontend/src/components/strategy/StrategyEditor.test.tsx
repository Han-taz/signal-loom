import { act, cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { StrategyDetailScreen } from "@/components/strategy/StrategyDetailScreen";
import { applyProposal, clearProposalPreview, getOpenStrategy, previewProposal } from "@/lib/strategy-editor-bridge";
import { STRATEGY_PRESETS } from "@/lib/workflow-graph";
import type { WorkflowGraph } from "@/lib/workflow-schemas";
import { fakeClient, json, NOW } from "@/test/fake-server";
import { renderApp } from "@/test/render-app";

beforeAll(() => {
  // jsdom does not implement the native dialog methods.
  HTMLDialogElement.prototype.showModal ??= function showModal(this: HTMLDialogElement) { this.open = true; };
  HTMLDialogElement.prototype.close ??= function close(this: HTMLDialogElement) { this.open = false; };
});
beforeEach(() => window.localStorage.clear());
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const preset = (key: string): WorkflowGraph => STRATEGY_PRESETS.find((item) => item.key === key)!.graph;
const MINE: WorkflowGraph = { ...preset("krx-sma-crossover"), id: "mine", name: "My strategy", execution_policy: "APPROVAL_REQUIRED" };
const line = (source: string, target: string) => ({ id: `g-${source}-${target}`, source, target, source_handle: "out", target_handle: "in" });

/** Buys only while a market filter on another stock agrees. */
const GATED: WorkflowGraph = {
  ...MINE, id: "gated", name: "Gated",
  nodes: [
    ...MINE.nodes.map((node) => node.id === "sizer" ? { ...node, config: { ...node.config, signal_node_id: "gate" } } : node),
    { id: "market", type: "ohlcv_data", config: { symbol: { exchange: "KRX", ticker: "069500" }, lookback: 40 }, ui_position: { x: 0, y: 500 } },
    { id: "market_ok", type: "condition_filter", ui_position: { x: 300, y: 500 }, config: { left_node_id: "market", left_field: "latest_close", operator: "gt", threshold: "1" } },
    { id: "gate", type: "logic_gate", ui_position: { x: 600, y: 500 }, config: { source_node_ids: ["signal", "market_ok"], primary_node_id: "signal", operator: "and", bearish_policy: "primary_only" } },
  ],
  edges: [...MINE.edges.filter(({ target }) => target !== "sizer"), line("market", "market_ok"), line("market_ok", "gate"), line("signal", "gate"), line("gate", "sizer")],
};

const PREVIEW = {
  first_day: "2025-01-02", last_day: "2026-12-18", sessions: 480, signals: [], symbols: [], warnings: [], rejections: [],
  conditions: [{ node_id: "signal", node_type: "condition_filter", ready_days: 460, matched_days: 120, last_matched_day: null }],
  trades: [{ day: "2025-03-04", symbol: { exchange: "KRX", ticker: "005930" }, side: "buy", quantity: "3", price: "70000" }],
};

/** Stores workflows with the backend's conditional-save rules. */
function fakeServer(initial: WorkflowGraph[] = [MINE]) {
  const stored = new Map(initial.map((graph) => [graph.id, { graph, revision: 1 }]));
  const posts: { graph: WorkflowGraph; expected: string | null }[] = [];
  let reject: unknown = null;
  const server = fakeClient((path, init) => {
    const url = new URL(path, "http://test");
    const method = init?.method ?? "GET";
    if (path === "/quant/preview") return PREVIEW;
    if (url.pathname === "/workflows" && method === "POST") {
      let graph: WorkflowGraph = JSON.parse(String(init?.body));
      const expected = url.searchParams.get("expected_revision");
      posts.push({ graph, expected });
      if (reject) return json(reject, 422);
      const revision = stored.get(graph.id)?.revision ?? 0;
      if (expected !== null && Number(expected) !== revision) return json({ code: "workflow_revision_conflict", message: "changed", detail: null }, 409);
      if ([...stored.values()].some((other) => other.graph.id !== graph.id && other.graph.name === graph.name)) graph = { ...graph, name: `${graph.name} 2` };
      stored.set(graph.id, { graph, revision: revision + 1 });
      return json(graph, 201);
    }
    if (url.pathname === "/workflows") return [...stored.values()].map(({ graph }) => graph);
    const [, area, id, rest] = url.pathname.split("/");
    if (area !== "workflows" || id === "node-types") return undefined;
    const record = stored.get(id ?? "");
    if (rest === "dependencies") return { workflow_id: id, exists: !!record, revision: record?.revision ?? null };
    return record?.graph;
  });
  return {
    ...server, posts, stored,
    saveElsewhere: (id: string) => {
      const record = stored.get(id)!;
      stored.set(id, { graph: { ...record.graph, name: "Changed elsewhere" }, revision: record.revision + 1 });
    },
    rejectWith: (body: unknown) => { reject = body; },
  };
}

async function openStrategy(id = "mine", server = fakeServer()) {
  const user = userEvent.setup();
  renderApp(<StrategyDetailScreen workflowId={id} />, { client: server.client, path: `/strategies/${id}`, frame: "bar" });
  await screen.findByTestId("rule-outline");
  return {
    user, server,
    field: () => screen.getByLabelText<HTMLInputElement>("전략 이름"),
    name: () => screen.getByLabelText<HTMLInputElement>("전략 이름").value,
    save: () => user.click(screen.getByTestId("save-workflow-btn")),
    state: () => screen.getByTestId("save-state").textContent,
    block: (block: string) => screen.queryByTestId(`block-${block}`),
    section: (section: string) => within(screen.getByTestId(`section-${section}`)),
    select: (block: string) => fireEvent.click(screen.getByTestId(`block-${block}`)),
  };
}
type Opened = Awaited<ReturnType<typeof openStrategy>>;

/** Changes a number where it stands, in the graph or in the outline. */
async function setValue({ user }: Opened, view: HTMLElement, field: string, value: string) {
  await user.click(view.querySelector<HTMLElement>(`[data-field="${field}"]`)!);
  await user.clear(view.querySelector("input")!);
  await user.type(view.querySelector("input")!, `${value}{Enter}`);
}

describe("saving", () => {
  it("saves against the revision it opened, then against its own save, also after undoing past it", async () => {
    const editor = await openStrategy();
    expect(editor.state()).toBe("저장됨");
    await editor.user.type(editor.field(), "!");
    expect(editor.state()).toBe("저장 안 됨");
    await editor.save();
    await waitFor(() => expect(editor.state()).toBe("저장됨"));
    await editor.user.click(screen.getByRole("button", { name: "되돌리기" }));
    await editor.save();
    await waitFor(() => expect(editor.server.stored.get("mine")?.graph.name).toBe("My strategy"));
    expect(editor.server.posts.map(({ expected }) => expected)).toEqual(["1", "2"]);
  });

  it("explains a conflict, keeps both versions, and overwrites only when asked", async () => {
    const editor = await openStrategy();
    editor.server.saveElsewhere("mine");
    await editor.user.type(editor.field(), " v2");
    await editor.save();
    expect(await screen.findByTestId("save-conflict")).toHaveTextContent(/다른 곳에서 ‘My strategy v2’ 전략을 먼저 저장/);
    expect(editor.server.stored.get("mine")?.graph.name).toBe("Changed elsewhere");
    expect(editor.name()).toBe("My strategy v2");

    await editor.user.click(screen.getByRole("button", { name: "내 버전을 새 전략으로 저장" }));
    await waitFor(() => expect(editor.server.stored.get("mine-2")?.graph.name).toBe("My strategy v2 (사본)"));
    expect(editor.server.stored.get("mine")?.graph.name).toBe("Changed elsewhere");

    await editor.user.click(screen.getByRole("button", { name: "되돌리기" }));
    await editor.save();
    await editor.user.click(await screen.findByRole("button", { name: "내 버전으로 덮어쓰기" }));
    await waitFor(() => expect(editor.server.stored.get("mine")?.graph.name).toBe("My strategy v2"));
  });

  it("opens the saved version of a conflict, and undo to mine still conflicts", async () => {
    const editor = await openStrategy();
    editor.server.saveElsewhere("mine");
    await editor.user.type(editor.field(), "!");
    await editor.save();
    await editor.user.click(await screen.findByRole("button", { name: "저장된 버전 열기" }));
    await waitFor(() => expect(editor.name()).toBe("Changed elsewhere"));
    await editor.user.click(screen.getByRole("button", { name: "되돌리기" }));
    expect(editor.name()).toBe("My strategy!");
    await editor.save();
    expect(await screen.findByTestId("save-conflict")).toBeInTheDocument();
    expect(editor.server.stored.get("mine")?.graph.name).toBe("Changed elsewhere");
  });

  it("shows a server rejection in the reader's language on the sentence and the block, and leads there", async () => {
    const server = fakeServer();
    server.rejectWith({ code: "workflow_validation_error", message: "x", detail: ["english"], errors: [
      { op_index: null, node_id: "sizer", field: null, code: "x", message_ko: "서버가 본 문제", message_en: "Server issue" },
    ] });
    const editor = await openStrategy("mine", server);
    await editor.user.type(editor.field(), "!");
    await editor.save();
    await editor.user.click(await screen.findByRole("button", { name: "서버가 본 문제" }));
    expect(screen.getByTestId("block-issue-sizer")).toHaveTextContent("서버가 본 문제");
    expect(editor.section("size").getByText("서버가 본 문제")).toBeInTheDocument();
    expect(getOpenStrategy()?.selection?.nodeId).toBe("sizer");
  });

  it("deletes only after a confirmation", async () => {
    const editor = await openStrategy();
    const deletes = () => editor.server.calls.filter(({ method }) => method === "DELETE").map(({ path }) => path);
    await editor.user.click(screen.getByRole("button", { name: "전략 정보와 삭제" }));
    await editor.user.click(await screen.findByRole("button", { name: "전략 삭제" }));
    const dialog = await screen.findByRole("alertdialog");
    expect(deletes()).toEqual([]);
    await editor.user.click(within(dialog).getByRole("button", { name: "삭제" }));
    await waitFor(() => expect(deletes()).toEqual(["/workflows/mine"]));
  });
});

describe("unsaved work", () => {
  it("comes back after a reload, and the saved version is one click away", async () => {
    const editor = await openStrategy();
    await editor.user.type(editor.field(), "!");
    fireEvent(window, new Event("pagehide"));
    cleanup();
    const again = await openStrategy();
    expect(await screen.findByTestId("draft-restored")).toBeInTheDocument();
    expect(again.name()).toBe("My strategy!");
    expect(again.state()).toBe("저장 안 됨");
    await again.user.click(screen.getByRole("button", { name: "저장된 버전으로" }));
    expect(again.name()).toBe("My strategy");
    cleanup();
    await openStrategy();
    expect(screen.queryByTestId("draft-restored")).not.toBeInTheDocument();
  });

  it("does not overwrite a version somebody saved in the meantime", async () => {
    const server = fakeServer();
    const editor = await openStrategy("mine", server);
    await editor.user.type(editor.field(), "!");
    fireEvent(window, new Event("pagehide"));
    cleanup();
    server.saveElsewhere("mine");
    const again = await openStrategy("mine", server);
    expect(await screen.findByTestId("draft-restored")).toHaveTextContent(/다른 곳에서 저장/);
    await again.save();
    expect(await screen.findByTestId("save-conflict")).toBeInTheDocument();
    expect(server.stored.get("mine")?.graph.name).toBe("Changed elsewhere");
  });

  it("warns before leaving only when the browser cannot keep it", async () => {
    const editor = await openStrategy();
    const leaves = () => fireEvent(window, new Event("beforeunload", { cancelable: true }));
    await editor.user.type(editor.field(), "!");
    fireEvent(window, new Event("pagehide"));
    expect(leaves()).toBe(true);

    vi.spyOn(window.localStorage, "setItem").mockImplementation(() => { throw new Error("full"); });
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(false);
    await editor.user.type(editor.field(), "?");
    fireEvent(window, new Event("pagehide"));
    await waitFor(() => expect(leaves()).toBe(false));
    const link = document.body.appendChild(document.createElement("a"));
    link.href = "/elsewhere";
    expect(fireEvent.click(link)).toBe(false);
    expect(confirm).toHaveBeenCalledTimes(1);
    link.remove();
  });
});

describe("the rule in both views", () => {
  it("shows a value changed in one view in the other, and undoes it from the keyboard", async () => {
    const editor = await openStrategy();
    await setValue(editor, screen.getByTestId("section-entry"), "period", "7");
    expect(screen.getByTestId("block-fast_sma")).toHaveTextContent("7일");
    await setValue(editor, screen.getByTestId("block-slow_sma"), "period", "30");
    expect(editor.section("entry").getByRole("button", { name: "기간(거래일): 30" })).toBeInTheDocument();
    fireEvent.keyDown(document.body, { key: "z", metaKey: true });
    expect(screen.getByTestId("block-slow_sma")).toHaveTextContent("5일");
    fireEvent.keyDown(document.body, { key: "Z", metaKey: true, shiftKey: true });
    expect(screen.getByTestId("block-slow_sma")).toHaveTextContent("30일");
  });

  it("refuses an impossible number where it is typed, and leaves the rule alone", async () => {
    const editor = await openStrategy();
    await setValue(editor, screen.getByTestId("section-entry"), "period", "0");
    expect(editor.section("entry").getByRole("alert")).toHaveTextContent("1부터 500까지의 정수");
    await editor.user.keyboard("{Escape}");
    expect(editor.state()).toBe("저장됨");
  });

  it("counts on how many days each condition was true, for buying and for selling", async () => {
    const editor = await openStrategy();
    await waitFor(() => expect(editor.section("entry").getByText("460일 중 120일")).toBeInTheDocument());
    expect(editor.section("exit").getByText("460일 중 340일")).toBeInTheDocument();
    await waitFor(() => expect(screen.getByTestId("block-signal")).toHaveTextContent("120/460일"));
    expect(screen.getByTestId("strip-summary")).toHaveTextContent("매수 1번 · 매도 0번");
  });

  it("says in amber that a rule never sells, and offers the ways to sell", async () => {
    const editor = await openStrategy();
    await editor.user.click(editor.section("exit").getByRole("button", { name: "이 줄 빼기" }));
    expect(screen.getByTestId("missing-exit")).toHaveTextContent("팔지 않습니다");
    expect(screen.getByTestId("no-exit")).toBeInTheDocument();
    await editor.user.click(editor.section("exit").getByRole("button", { name: "손절" }));
    expect(screen.queryByTestId("missing-exit")).not.toBeInTheDocument();
    expect(editor.section("exit").getByRole("button", { name: "손절 기준: 7%" })).toBeInTheDocument();
  });

  it("marks a problem on the sentence and on the block, does not save, and clears when it is fixed", async () => {
    const editor = await openStrategy();
    editor.select("slow_sma");
    await editor.user.click(screen.getByRole("button", { name: "삭제 (Delete)" }));
    expect(screen.getByTestId("block-issue-signal")).toHaveTextContent("무엇과 비교할지 정하세요");
    expect(editor.section("entry").getByText(/무엇과 비교할지 정하세요/)).toBeInTheDocument();
    await editor.save();
    expect(screen.getByText(/저장하지 않았습니다/)).toBeInTheDocument();
    expect(editor.server.posts).toHaveLength(0);
    await setValue(editor, screen.getByTestId("section-entry"), "threshold", "70000");
    expect(screen.queryByTestId("block-issue-signal")).not.toBeInTheDocument();
    await editor.save();
    await waitFor(() => expect(editor.server.posts).toHaveLength(1));
  });

  it("leaves Ctrl+Z to the browser inside a text field", async () => {
    const editor = await openStrategy();
    await editor.user.type(editor.field(), "!");
    expect(fireEvent.keyDown(editor.field(), { key: "z", ctrlKey: true })).toBe(true);
    expect(editor.name()).toBe("My strategy!");
  });
});

describe("a rule that never trades", () => {
  /** The same server, with another answer about the past. */
  const previewing = (patch: object) => {
    const base = fakeServer();
    const server = fakeClient((path, init) => path === "/quant/preview" ? { ...PREVIEW, ...patch } : base.fetchImpl(`/api/v1${path}`, init));
    return { ...base, ...server };
  };
  const day = { symbol: { exchange: "KRX", ticker: "005930" }, day: "2025-03-04" };

  it.each([
    ["a condition that was never true", { trades: [], conditions: [{ ...PREVIEW.conditions[0], matched_days: 0 }] }, /한 번도 사지 않았습니다.*조건이 맞은 날이 하루도 없습니다/],
    ["orders that a limit refused", { trades: [], rejections: [{ ...day, side: "buy", reason: "order_notional_exceeds_limit:1770000>1000000" }] }, /매수 주문 1번이 모두 거절돼.*1회 매수 한도를 넘어요/],
    ["buying without selling", {}, /사기만 하고 한 번도 팔지 않았습니다/],
  ])("says so for %s", async (_name, patch, text) => {
    await openStrategy("mine", previewing(patch));
    expect(await screen.findByTestId("rule-warnings")).toHaveTextContent(text);
  });

  it("does not call a limit price that was never reached a refusal", async () => {
    await openStrategy("mine", previewing({ rejections: [{ ...day, side: "buy", reason: "limit_buy_not_touched (limit=100)" }, { ...day, side: "buy", reason: "insufficient_cash" }] }));
    await waitFor(() => expect(screen.getByTestId("strip-summary")).toHaveTextContent(/지정가에 닿지 않아 못 산 1번 · 한도나 현금에 걸려 못 낸 주문 1번/));
  });

  it("says nothing about a rule that bought and sold", async () => {
    await openStrategy("mine", previewing({ trades: [...PREVIEW.trades, { ...PREVIEW.trades[0], day: "2025-05-04", side: "sell" }] }));
    await waitFor(() => expect(screen.getByTestId("strip-summary")).toHaveTextContent("매도 1번"));
    expect(screen.queryByTestId("rule-warnings")).toBeNull();
  });

  it("starts a selling formula as the opposite of the buying one, and warns when both are the same", async () => {
    const editor = await openStrategy();
    await editor.user.click(editor.section("entry").getByRole("button", { name: "조건 추가" }));
    await editor.user.type(within(await screen.findByRole("dialog", { name: "사는 조건" })).getByRole("combobox"), "직접 쓴 수식{Enter}");
    await editor.user.click(editor.section("exit").getByRole("button", { name: "파는 조건" }));
    await editor.user.type(within(await screen.findByRole("dialog", { name: "파는 조건" })).getByRole("combobox"), "직접 쓴 수식{Enter}");
    const formulas = () => getOpenStrategy()!.graph!.nodes.filter(({ type }) => type === "formula_condition");
    expect(formulas().map(({ config }) => [config.expression, config.emit_direction])).toEqual([["close > sma(close, 20)", "bullish"], ["close < sma(close, 20)", "bearish"]]);
    editor.select(formulas()[1]!.id);
    await editor.user.click(screen.getByRole("button", { name: "모든 설정 (Enter)" }));
    fireEvent.change(screen.getByLabelText("수식"), { target: { value: "close >  sma(close, 20)" } });
    expect(await screen.findByText(/사는 조건과 파는 조건이 같습니다/)).toBeVisible();
  });
});

describe("the name", () => {
  const NAMED: WorkflowGraph = { ...MINE, name: "2·5일선 돌파" };

  it("offers a new one when the rule leaves it behind, in one undo step", async () => {
    const editor = await openStrategy("mine", fakeServer([NAMED]));
    expect(screen.queryByTestId("name-notice")).toBeNull();
    await setValue(editor, screen.getByTestId("section-entry"), "period", "7");
    expect(screen.getByTestId("name-notice")).toHaveTextContent("이름에 있는 숫자(2)가 지금 규칙에는 없습니다");
    await editor.user.click(screen.getByRole("button", { name: "‘7·5일선 돌파’로 바꾸기" }));
    expect(editor.name()).toBe("7·5일선 돌파");
    expect(screen.queryByTestId("name-notice")).toBeNull();
    await editor.user.click(screen.getByRole("button", { name: "되돌리기" }));
    expect(editor.name()).toBe("2·5일선 돌파");
    await editor.user.click(screen.getByRole("button", { name: "이름 그대로 두기" }));
    expect(screen.queryByTestId("name-notice")).toBeNull();
  });

  it("corrects the description with the name, and alone when only the description is out of date", async () => {
    const editor = await openStrategy("mine", fakeServer([{ ...NAMED, description: "2일선이 5일선 위면 사고 2일선이 5일선 아래면 팔아" }]));
    await setValue(editor, screen.getByTestId("section-entry"), "period", "7");
    await editor.user.click(screen.getByRole("button", { name: "‘7·5일선 돌파’로 바꾸기" }));
    expect(screen.queryByTestId("description-notice")).toBeNull();
    await editor.user.click(screen.getByRole("button", { name: "되돌리기" }));
    expect(editor.name()).toBe("2·5일선 돌파");
    await editor.user.click(screen.getByRole("button", { name: "이름 그대로 두기" }));
    expect(screen.getByTestId("description-notice")).toHaveTextContent("설명에 있는 숫자(2)가 지금 규칙에는 없습니다");
    await editor.user.click(screen.getByRole("button", { name: "설명을 지금 규칙에 맞추기" }));
    expect(screen.queryByTestId("description-notice")).toBeNull();
    await editor.user.click(screen.getByRole("button", { name: "전략 정보와 삭제" }));
    expect(screen.getByLabelText("설명")).toHaveValue("7일선이 5일선 위면 사고 7일선이 5일선 아래면 팔아");
  });

  it("says before saving that a name is taken, and shows the number the server gave it", async () => {
    const server = fakeServer([MINE, { ...GATED, name: "Taken" }]);
    const editor = await openStrategy("mine", server);
    await editor.user.clear(editor.field());
    await editor.user.type(editor.field(), "Taken");
    expect(await screen.findByTestId("name-notice")).toHaveTextContent("저장하면 ‘Taken 2’가 됩니다");
    await editor.save();
    await waitFor(() => expect(editor.name()).toBe("Taken 2"));
    expect(editor.state()).toBe("저장됨");
    expect(screen.getByText(/같은 이름이 있어 ‘Taken 2’로 저장했습니다/)).toBeVisible();
  });
});

describe("blocks and lines", () => {
  const edges = ({ server }: Opened) => server.posts.at(-1)!.graph.edges.map(({ source, target }) => `${source}>${target}`);

  it("adds a block after another one by searching, already connected on both sides", async () => {
    const editor = await openStrategy();
    await editor.user.click(screen.getByTestId("add-after-signal"));
    const palette = within(await screen.findByRole("dialog", { name: "블록 추가" }));
    expect(palette.queryByTestId("add-block-ohlcv_data")).not.toBeInTheDocument();
    await editor.user.type(palette.getByRole("combobox"), "손절{Enter}");
    await editor.save();
    await waitFor(() => expect(editor.server.posts).toHaveLength(1));
    const { nodes } = editor.server.posts[0]!.graph;
    const guard = nodes.find(({ type }) => type === "position_guard")!;
    expect(nodes.find(({ id }) => id === "sizer")!.config).toMatchObject({ signal_node_id: guard.id });
    expect(edges(editor)).toEqual(expect.arrayContaining([`signal>${guard.id}`, `${guard.id}>sizer`]));
    expect(edges(editor)).not.toContain("signal>sizer");
  });

  it("duplicates and rewires, keeping the saved graph consistent", async () => {
    const editor = await openStrategy();
    editor.select("fast_sma");
    fireEvent.keyDown(document.body, { key: "d", metaKey: true });
    const copy = getOpenStrategy()!.selection!.nodeId;
    expect(editor.block(copy)).toBeInTheDocument();
    editor.select("signal");
    await editor.user.click(screen.getByRole("button", { name: "모든 설정 (Enter)" }));
    await editor.user.selectOptions(screen.getByLabelText("비교할 값"), copy);
    await editor.save();
    await waitFor(() => expect(editor.server.posts).toHaveLength(1));
    expect(editor.server.posts[0]!.graph.nodes.find(({ id }) => id === "signal")!.config.right_node_id).toBe(copy);
    expect(edges(editor).filter((edge) => edge.endsWith(">signal")).sort()).toEqual([`${copy}>signal`, "fast_sma>signal"].sort());
  });

  it("copies and pastes blocks with their connections", async () => {
    const editor = await openStrategy();
    editor.select("signal");
    fireEvent.keyDown(document.body, { key: "c", metaKey: true });
    fireEvent.keyDown(document.body, { key: "v", metaKey: true });
    const pasted = getOpenStrategy()!.graph!.nodes.at(-1)!;
    expect(pasted).toMatchObject({ type: "condition_filter", config: { left_node_id: "fast_sma", right_node_id: "slow_sma" } });
  });

  it("says why two blocks cannot be connected, and changes nothing", async () => {
    const editor = await openStrategy();
    editor.select("fast_sma");
    await editor.user.click(screen.getByRole("button", { name: "다른 블록에 연결 (C)" }));
    const menu = within(await screen.findByRole("dialog", { name: "연결할 블록" }));
    const refused = menu.getByRole("button", { name: /주문 생성/ });
    expect(refused).toBeDisabled();
    expect(refused).toHaveTextContent(/연결할 수 있는 블록: 주문 비중/);
    expect(editor.state()).toBe("저장됨");
  });

  it("says why a block cannot be deleted when that would change what is bought", async () => {
    const editor = await openStrategy("gated", fakeServer([MINE, GATED]));
    editor.select("signal");
    await editor.user.click(screen.getByRole("button", { name: "삭제 (Delete)" }));
    expect(screen.getByTestId("graph-notice")).toHaveTextContent(/기준 신호/);
    expect(editor.block("signal")).toBeInTheDocument();
    editor.select("market_ok");
    await editor.user.click(screen.getByRole("button", { name: "삭제 (Delete)" }));
    expect(editor.block("gate")).not.toBeInTheDocument();
    expect(screen.queryByTestId("graph-notice")).not.toBeInTheDocument();
  });

  it("walks the graph along its lines with the arrow keys, opens settings with Enter and comes back with Escape", async () => {
    const editor = await openStrategy();
    const node = (id: string) => screen.getByTestId(`block-${id}`).closest<HTMLElement>(".react-flow__node")!;
    act(() => node("data").focus());
    await editor.user.keyboard("{ArrowDown}");
    await waitFor(() => expect(node("fast_sma")).toHaveFocus());
    await editor.user.keyboard("{Enter}");
    const settings = await screen.findByTestId("block-settings");
    await waitFor(() => expect(settings).toContainElement(document.activeElement as HTMLElement));
    await editor.user.keyboard("{Escape}");
    await waitFor(() => expect(node("fast_sma")).toHaveFocus());
    expect(screen.queryByTestId("block-settings")).not.toBeInTheDocument();
  });
});

describe("the bridge to the agent pane", () => {
  const WITH_STOP: WorkflowGraph = {
    ...MINE,
    nodes: [
      ...MINE.nodes.map((node) => node.id === "sizer" ? { ...node, config: { ...node.config, signal_node_id: "stop" } } : node),
      { id: "stop", type: "position_guard", ui_position: { x: 700, y: 120 }, config: { source_node_id: "signal", stop_loss_pct: "0.07" } },
    ],
    edges: [...MINE.edges.filter(({ target }) => target !== "sizer"), line("signal", "stop"), line("stop", "sizer")],
  };

  it("previews a proposal in both views without changing the strategy, then applies it as one undo step", async () => {
    const editor = await openStrategy();
    const { key, graph } = getOpenStrategy()!;
    expect(graph).toEqual(MINE);
    act(() => { expect(previewProposal({ id: "p1", graph: WITH_STOP, baseKey: key })).toMatchObject({ ok: true }); });
    expect(screen.getByTestId("block-stop")).toHaveAttribute("data-change", "added");
    expect(editor.section("exit").getByText(/내리면 \(손절\)/).closest("li")).toHaveAttribute("data-change", "added");
    expect(getOpenStrategy()).toMatchObject({ previewId: "p1", key, dirty: false });
    act(() => clearProposalPreview());
    expect(editor.block("stop")).not.toBeInTheDocument();

    act(() => { expect(applyProposal({ id: "p1", graph: WITH_STOP, baseKey: key })).toMatchObject({ ok: true }); });
    expect(editor.block("stop")).toBeInTheDocument();
    expect(editor.server.posts).toHaveLength(0);
    await editor.user.click(screen.getByRole("button", { name: "되돌리기" }));
    expect(editor.block("stop")).not.toBeInTheDocument();
    expect(getOpenStrategy()!.key).toBe(key);
  });

  it("refuses a proposal for another canvas, for another strategy, or one that raises the permission", async () => {
    const editor = await openStrategy();
    const { key } = getOpenStrategy()!;
    const apply = (graph: WorkflowGraph, baseKey = key) => { let result; act(() => { result = applyProposal({ id: "p", graph, baseKey }); }); return result; };
    expect(apply({ ...WITH_STOP, execution_policy: "AUTO" })).toMatchObject({ ok: false, reason: "raises_permission" });
    expect(apply({ ...WITH_STOP, id: "other" })).toMatchObject({ ok: false, reason: "other_strategy" });
    await editor.user.type(editor.field(), "!");
    expect(apply(WITH_STOP)).toMatchObject({ ok: false, reason: "canvas_changed" });
    expect(editor.block("stop")).not.toBeInTheDocument();
  });

  it("keeps the opened revision when the agent pane applies a graph", async () => {
    const editor = await openStrategy();
    act(() => { applyProposal({ id: "p", graph: { ...MINE, name: "By chat" }, baseKey: getOpenStrategy()!.key }); });
    expect(editor.name()).toBe("By chat");
    await editor.save();
    await waitFor(() => expect(editor.server.stored.get("mine")?.graph.name).toBe("By chat"));
    expect(editor.server.posts[0]!.expected).toBe("1");
  });
});

it("says how the strategy runs, and never lets the editor start it", async () => {
  const server = fakeServer();
  const { client } = fakeClient((path, init) => path === "/schedules" ? [{
    schedule_id: "watch-mine", workflow_id: "mine", name: "x", enabled: true, interval_seconds: 300, market_hours_only: true, execution_policy: "APPROVAL_REQUIRED",
    last_run_at_utc: null, next_run_at_utc: null, last_status: null, last_error: null, created_at_utc: NOW, updated_at_utc: NOW,
  }] : server.fetchImpl(`http://test/api/v1${path}`, init));
  renderApp(<StrategyDetailScreen workflowId="mine" />, { client, path: "/strategies/mine", frame: "bar" });
  expect(await screen.findByText("모의 운용 중")).toBeInTheDocument();
});
