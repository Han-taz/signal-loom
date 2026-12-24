import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";

import { StudioClient } from "@/components/studio/StudioClient";
import { I18nProvider } from "@/design-system/i18n";
import { ThemeProvider } from "@/design-system/theme-provider";
import { SignalLoomApiClient } from "@/lib/api";
import { COPILOT_APPLY_GRAPH_EVENT } from "@/components/copilot/copilot-events";
import { STRATEGY_PRESETS } from "@/lib/workflow-graph";
import type { WorkflowGraph } from "@/lib/workflow-schemas";

beforeAll(() => {
  // jsdom does not implement native <dialog> showModal/close methods
  HTMLDialogElement.prototype.showModal ??= function showModal(this: HTMLDialogElement) { this.open = true; };
  HTMLDialogElement.prototype.close ??= function close(this: HTMLDialogElement) { this.open = false; };
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });
const MINE = { ...STRATEGY_PRESETS[0]!.graph, id: "mine", name: "My strategy" };
const OTHER = { ...STRATEGY_PRESETS[1]!.graph, id: "other", name: "Other strategy" };

/** The first preset, buying only while a market filter on another stock agrees. */
const GATED: WorkflowGraph = {
  ...MINE, id: "gated", name: "Gated",
  nodes: [
    ...MINE.nodes.map((node) => node.id === "sizer" ? { ...node, config: { ...node.config, signal_node_id: "gate" } } : node),
    { id: "market", type: "ohlcv_data", config: { symbol: { exchange: "KRX", ticker: "069500" }, lookback: 40 }, ui_position: { x: 0, y: 500 } },
    { id: "market_ok", type: "condition_filter", ui_position: { x: 300, y: 500 },
      config: { left_node_id: "market", left_field: "latest_close", operator: "gt", threshold: "1" } },
    { id: "gate", type: "logic_gate", ui_position: { x: 600, y: 500 },
      config: { source_node_ids: ["signal", "market_ok"], primary_node_id: "signal", operator: "and", bearish_policy: "primary_only" } },
  ],
  edges: [
    ...MINE.edges.filter(({ target }) => target !== "sizer"),
    ...([["market", "market_ok"], ["market_ok", "gate"], ["signal", "gate"], ["gate", "sizer"]] as const)
      .map(([source, target]) => ({ id: `g-${source}-${target}`, source, target, source_handle: "out", target_handle: "in" })),
  ],
};

/** Stores workflows with the backend's conditional-save rules. */
function fakeServer(initial: WorkflowGraph[] = [MINE, OTHER]) {
  const stored = new Map(initial.map((graph) => [graph.id, { graph, revision: 1 }]));
  const posts: { graph: WorkflowGraph; expected: string | null }[] = [];
  let reject: unknown = null;
  const client = new SignalLoomApiClient("http://test", async (input, init) => {
    const url = new URL(String(input));
    const path = url.pathname.replace("/api/v1", "");
    if (path === "/system/status") return json({
      trading_mode: "paper", broker: "kis", kill_switch: { active: false, reason: "", updated_at_utc: "2026-12-15T12:00:00Z" },
    });
    if (path === "/workflows" && init?.method === "POST") {
      const graph: WorkflowGraph = JSON.parse(String(init.body));
      const expected = url.searchParams.get("expected_revision");
      posts.push({ graph, expected });
      if (reject) return json(reject, 422);
      const revision = stored.get(graph.id)?.revision ?? 0;
      if (expected !== null && Number(expected) !== revision) {
        return json({ code: "workflow_revision_conflict", message: "changed", detail: null }, 409);
      }
      stored.set(graph.id, { graph, revision: revision + 1 });
      return json(graph, 201);
    }
    if (path === "/workflows") return json([...stored.values()].map(({ graph }) => graph));
    const [, , id, rest] = path.split("/");
    const record = stored.get(id ?? "");
    if (path.startsWith("/workflows/") && rest === "dependencies") {
      return json({ workflow_id: id, exists: !!record, revision: record?.revision ?? null });
    }
    if (path.startsWith("/workflows/") && record) return json(record.graph);
    return json([]);
  });
  return {
    client, posts, stored,
    saveElsewhere: (id: string) => {
      const record = stored.get(id)!;
      stored.set(id, { graph: { ...record.graph, name: "Changed elsewhere" }, revision: record.revision + 1 });
    },
    rejectWith: (body: unknown) => { reject = body; },
  };
}

async function openExpert(server = fakeServer()) {
  const user = userEvent.setup();
  render(<I18nProvider><ThemeProvider><StudioClient apiClient={server.client} /></ThemeProvider></I18nProvider>);
  await user.click(screen.getByTestId("expert-mode"));
  await screen.findByRole("option", { name: /My strategy/ });
  const load = async (id: string) => user.selectOptions(screen.getByLabelText("저장된 전략"), id);
  const name = () => screen.getByLabelText<HTMLInputElement>("전략 이름").value;
  const step = (id: string) => screen.queryAllByRole("button", { name: new RegExp(`· ${id}(?!\\w)`) })
    .find((button) => button.closest("ol")) ?? null;
  return { user, server, load, name, step };
}

describe("saving and opening", () => {
  it("saves against the revision it opened, then against its own save", async () => {
    const { user, server, load, name } = await openExpert();
    await load("mine");
    await waitFor(() => expect(name()).toBe("My strategy"));
    await user.type(screen.getByLabelText("전략 이름"), "!");
    expect(screen.getByTestId("unsaved-badge")).toBeInTheDocument();
    await user.click(screen.getByTestId("save-workflow-btn"));
    await screen.findByRole("status", { name: "전략 저장" });
    expect(screen.queryByTestId("unsaved-badge")).not.toBeInTheDocument();
    await user.type(screen.getByLabelText("전략 이름"), "?");
    await user.click(screen.getByTestId("save-workflow-btn"));
    await waitFor(() => expect(server.stored.get("mine")?.revision).toBe(3));
    expect(server.posts.map(({ expected }) => expected)).toEqual(["1", "2"]);
  });

  it("explains a conflict, keeps both versions, and overwrites only when asked", async () => {
    const { user, server, load, name } = await openExpert();
    await load("mine");
    await waitFor(() => expect(name()).toBe("My strategy"));
    server.saveElsewhere("mine");
    await user.type(screen.getByLabelText("전략 이름"), " v2");
    await user.click(screen.getByTestId("save-workflow-btn"));
    expect(await screen.findByTestId("save-conflict")).toHaveTextContent(/다른 곳에서.*먼저 저장/);
    expect(server.stored.get("mine")?.graph.name).toBe("Changed elsewhere");
    expect(name()).toBe("My strategy v2");

    await user.click(screen.getByRole("button", { name: "내 버전을 새 전략으로 저장" }));
    await waitFor(() => expect(server.stored.get("mine-2")?.graph.name).toBe("My strategy v2 (사본)"));
    expect(server.stored.get("mine")?.graph.name).toBe("Changed elsewhere");

    await user.click(screen.getByTestId("studio-undo-btn"));
    await user.click(screen.getByTestId("save-workflow-btn"));
    await user.click(await screen.findByRole("button", { name: "내 버전으로 덮어쓰기" }));
    await waitFor(() => expect(server.stored.get("mine")?.graph.name).toBe("My strategy v2"));
  });

  it("treats undo to an earlier opened copy as that copy, not as the newest one", async () => {
    const { user, server, load, name } = await openExpert();
    await load("mine");
    await waitFor(() => expect(name()).toBe("My strategy"));
    await load("other");
    await waitFor(() => expect(name()).toBe("Other strategy"));
    server.saveElsewhere("mine");
    await load("mine");
    await waitFor(() => expect(name()).toBe("Changed elsewhere"));
    await user.click(screen.getByTestId("studio-undo-btn"));
    await user.click(screen.getByTestId("studio-undo-btn"));
    expect(name()).toBe("My strategy");
    await user.type(screen.getByLabelText("전략 이름"), "!");
    await user.click(screen.getByTestId("save-workflow-btn"));
    expect(await screen.findByTestId("save-conflict")).toBeInTheDocument();
    expect(server.stored.get("mine")?.graph.name).toBe("Changed elsewhere");
  });

  it("does not conflict with its own save after undoing past it", async () => {
    const { user, server, load, name } = await openExpert();
    await load("mine");
    await waitFor(() => expect(name()).toBe("My strategy"));
    await user.type(screen.getByLabelText("전략 이름"), "!");
    await user.click(screen.getByTestId("save-workflow-btn"));
    await waitFor(() => expect(server.stored.get("mine")?.graph.name).toBe("My strategy!"));
    await user.click(screen.getByTestId("studio-undo-btn"));
    await user.click(screen.getByTestId("save-workflow-btn"));
    await waitFor(() => expect(server.stored.get("mine")?.graph.name).toBe("My strategy"));
    expect(server.posts.map(({ expected }) => expected)).toEqual(["1", "2"]);
  });

  it("keeps the opened revision when a Copilot edit of the open strategy is applied", async () => {
    const { user, server, load, name } = await openExpert();
    await load("mine");
    await waitFor(() => expect(name()).toBe("My strategy"));
    act(() => void window.dispatchEvent(new CustomEvent(COPILOT_APPLY_GRAPH_EVENT, { detail: { ...MINE, name: "By chat" } })));
    expect(name()).toBe("By chat");
    await user.click(screen.getByTestId("save-workflow-btn"));
    await waitFor(() => expect(server.stored.get("mine")?.graph.name).toBe("By chat"));
  });

  it("does not overwrite a strategy that already uses a preset's ID", async () => {
    const taken = { ...STRATEGY_PRESETS[0]!.graph, name: "Taken" };
    const { user, server, name } = await openExpert(fakeServer([taken, MINE]));
    await user.click(screen.getByTestId("save-workflow-btn"));
    expect(await screen.findByTestId("save-conflict")).toHaveTextContent(/이미 있어요/);
    expect(server.stored.get(taken.id)?.graph.name).toBe("Taken");
    await user.click(screen.getByRole("button", { name: "저장된 버전 열기" }));
    await waitFor(() => expect(name()).toBe("Taken"));
  });

  it("browses strategies by category and search, opens one and explains it", async () => {
    const { user, name } = await openExpert();
    const browse = async () => {
      await user.click(screen.getByRole("button", { name: "전략 둘러보기" }));
      return within(await screen.findByTestId("preset-picker"));
    };
    const cards = (picker: Awaited<ReturnType<typeof browse>>) =>
      picker.queryAllByTestId(/^preset-/).map((card: HTMLElement) => card.dataset.testid);

    let picker = await browse();
    expect(cards(picker)).toHaveLength(STRATEGY_PRESETS.length);
    await user.click(picker.getByRole("button", { name: /^손절·익절/ }));
    expect(cards(picker)).toEqual(STRATEGY_PRESETS.filter(({ category }) => category === "guard").map(({ key }) => `preset-${key}`));
    await user.type(picker.getByRole("searchbox"), "없는전략");
    expect(picker.getByRole("status")).toHaveTextContent(/맞는 전략이 없어요/);
    await user.clear(picker.getByRole("searchbox"));
    await user.type(picker.getByRole("searchbox"), "오닐 미국");
    await user.click(picker.getByTestId("preset-us-pltr-oneil-breakout"));

    expect(screen.queryByTestId("preset-picker")).not.toBeInTheDocument();
    expect(name()).toMatch(/팔란티어 오닐식 돌파/);
    expect(screen.getByRole("combobox", { name: /^실행 정책/ })).toHaveValue("APPROVAL_REQUIRED");
    expect(screen.getByTestId("expert-summary")).toHaveTextContent(/50일 최고가.*8% 내리거나 20% 오르면/);
    expect(screen.getByTestId("run-backtest-btn")).toBeEnabled();

    await user.type(screen.getByLabelText("전략 이름"), "!");
    picker = await browse();
    await user.click(picker.getByTestId("preset-krx-sma-crossover"));
    await user.click(await screen.findByTestId("unsaved-discard"));
    await waitFor(() => expect(name()).toBe("삼성전자 SMA 추세 추종"));
  });

  it("asks before opening another strategy over unsaved changes", async () => {
    const { user, server, load, name } = await openExpert();
    await load("mine");
    await waitFor(() => expect(name()).toBe("My strategy"));
    await load("other");
    await waitFor(() => expect(name()).toBe("Other strategy"));

    await user.type(screen.getByLabelText("전략 이름"), "!");
    await load("mine");
    await user.click(within(await screen.findByTestId("unsaved-dialog")).getByRole("button", { name: "취소" }));
    expect(name()).toBe("Other strategy!");

    await load("mine");
    await user.click(await screen.findByTestId("unsaved-save"));
    await waitFor(() => expect(name()).toBe("My strategy"));
    expect(server.stored.get("other")?.graph.name).toBe("Other strategy!");

    await user.type(screen.getByLabelText("전략 이름"), "!");
    await load("other");
    await user.click(await screen.findByTestId("unsaved-discard"));
    await waitFor(() => expect(name()).toBe("Other strategy!"));
    expect(server.stored.get("mine")?.graph.name).toBe("My strategy");
  });

  it("warns before a link or reload drops unsaved changes, and only then", async () => {
    const { user } = await openExpert();
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(false);
    const link = document.body.appendChild(document.createElement("a"));
    link.href = "/elsewhere";
    const reload = () => fireEvent(window, new Event("beforeunload", { cancelable: true }));
    expect(reload()).toBe(true);
    await user.type(screen.getByLabelText("전략 이름"), "!");
    expect(reload()).toBe(false);
    expect(fireEvent.click(link)).toBe(false);
    expect(confirm).toHaveBeenCalledTimes(1);
    link.remove();
  });

  it("warns about unsaved changes in Easy mode too", async () => {
    const { user } = await openExpert();
    const reload = () => fireEvent(window, new Event("beforeunload", { cancelable: true }));
    await user.click(screen.getByTestId("easy-mode"));
    expect(screen.getByTestId("expert-mode")).toBeInTheDocument();
    expect(reload()).toBe(true);
    await user.click(screen.getByRole("radio", { name: /내 승인 후 주문/ }));
    expect(reload()).toBe(false);
  });

  it("shows located server rejections in the reader's language and leads to the block", async () => {
    const server = fakeServer();
    server.rejectWith({ code: "workflow_validation_error", message: "x", detail: ["english"], errors: [
      { op_index: null, node_id: "sizer", field: null, code: "x", message_ko: "서버가 본 문제", message_en: "Server issue" },
    ] });
    const { user } = await openExpert(server);
    await user.click(screen.getByTestId("save-workflow-btn"));
    await user.click(await screen.findByRole("button", { name: "서버가 본 문제" }));
    expect(screen.getByLabelText("수량 계산 방식")).toBeInTheDocument();
  });
});

describe("building", () => {
  it("shows a problem on its block while editing, blocks the save, and clears when fixed", async () => {
    const { user, server } = await openExpert();
    const lookback = screen.getByLabelText("조회 기간 (봉)");
    await user.clear(lookback);
    expect(screen.getByTestId("inspector-issues")).toHaveTextContent("조회 기간 값은 2부터 2000 사이의 정수여야 해요.");
    await user.click(screen.getByText("노드 캔버스"));
    expect(await screen.findByTestId("node-issue-data")).toHaveAttribute("data-severity", "error");
    await user.click(screen.getByTestId("save-workflow-btn"));
    expect(screen.getByText(/저장하지 않았어요/)).toBeInTheDocument();
    expect(server.posts).toHaveLength(0);
    await user.type(screen.getByLabelText("조회 기간 (봉)"), "30");
    expect(screen.queryByTestId("node-issue-data")).not.toBeInTheDocument();
    await user.click(screen.getByTestId("save-workflow-btn"));
    await waitFor(() => expect(server.posts).toHaveLength(1));
  });

  it("adds a pre-wired block from + with a search, and undoes and redoes it from the keyboard", async () => {
    const { user, server, step } = await openExpert();
    await user.click(step("signal")!);
    await user.click(screen.getByTestId("add-after-selected"));
    const palette = await screen.findByTestId("block-palette");
    expect(within(palette).queryByTestId("block-ohlcv_data")).not.toBeInTheDocument();
    await user.type(within(palette).getByRole("searchbox"), "손절{Enter}");
    const guard = await screen.findByRole("button", { name: /· position_guard_/ });
    expect(guard).toHaveAttribute("aria-pressed", "true");
    const steps = within(guard.closest("ol")!).getAllByRole("button").map(({ textContent }) => textContent);
    expect(steps.findIndex((text) => text?.includes("position_guard_"))).toBe(steps.findIndex((text) => text?.includes("· sizer")) - 1);
    expect(screen.queryByTestId("block-palette")).not.toBeInTheDocument();

    fireEvent.keyDown(document.body, { key: "z", metaKey: true });
    expect(screen.queryByRole("button", { name: /· position_guard_/ })).not.toBeInTheDocument();
    fireEvent.keyDown(document.body, { key: "Z", metaKey: true, shiftKey: true });
    expect(screen.getByRole("button", { name: /· position_guard_/ })).toBeInTheDocument();

    await user.click(screen.getByTestId("save-workflow-btn"));
    await waitFor(() => expect(server.posts).toHaveLength(1));
    const { nodes, edges } = server.posts[0]!.graph;
    const added = nodes.find(({ type }) => type === "position_guard")!;
    expect(added.config).toMatchObject({ source_node_id: "signal" });
    expect(nodes.find(({ id }) => id === "sizer")!.config).toMatchObject({ signal_node_id: added.id });
    expect(edges.map(({ source, target }) => `${source}>${target}`)).toEqual(
      expect.arrayContaining([`signal>${added.id}`, `${added.id}>sizer`]));
  });

  it("leaves Ctrl+Z to the browser inside a text field", async () => {
    const { user, name } = await openExpert();
    const field = screen.getByLabelText("전략 이름");
    await user.type(field, "!");
    const before = name();
    expect(fireEvent.keyDown(field, { key: "z", ctrlKey: true })).toBe(true);
    expect(name()).toBe(before);
  });

  it("deletes, duplicates and rewires from the form, keeping the saved graph consistent", async () => {
    const { user, server, step } = await openExpert();
    await user.click(step("slow_sma")!);
    await user.click(screen.getByRole("button", { name: "노드 삭제" }));
    await user.click(step("signal")!);
    expect(screen.getByTestId("inspector-issues")).toHaveTextContent("무엇과 비교할지 정하세요");
    await user.click(step("fast_sma")!);
    await user.click(screen.getByRole("button", { name: "복제" }));
    const copyId = screen.getByRole("button", { name: /· indicator_/ }).textContent!.match(/indicator_\d+/)![0];
    await user.click(step("signal")!);
    await user.selectOptions(screen.getByLabelText("비교 지표"), copyId);
    expect(screen.queryByTestId("workflow-issues")).not.toBeInTheDocument();
    await user.click(screen.getByTestId("save-workflow-btn"));
    await waitFor(() => expect(server.posts).toHaveLength(1));
    const { nodes, edges } = server.posts[0]!.graph;
    expect(nodes.find(({ id }) => id === "signal")!.config.right_node_id).toBe(copyId);
    expect(edges.filter(({ target }) => target === "signal").map(({ source }) => source).sort()).toEqual(["fast_sma", copyId].sort());
  });

  it("says why a block cannot be deleted when that would change what is bought", async () => {
    const { user, server, load, name, step } = await openExpert(fakeServer([MINE, GATED]));
    await load("gated");
    await waitFor(() => expect(name()).toBe("Gated"));
    await user.click(step("signal")!);
    await user.click(screen.getByRole("button", { name: "노드 삭제" }));
    expect(screen.getByTestId("removal-refused")).toHaveTextContent(/기준 신호/);
    expect(step("signal")).toBeInTheDocument();
    expect(server.posts).toHaveLength(0);
    await user.click(step("market_ok")!);
    expect(screen.queryByTestId("removal-refused")).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "노드 삭제" }));
    expect(step("gate")).not.toBeInTheDocument();
    expect(screen.queryByTestId("removal-refused")).not.toBeInTheDocument();
  });

  it("tidies the layout as one undoable step", async () => {
    const { user, server } = await openExpert();
    await user.click(screen.getByTestId("auto-layout"));
    await user.click(screen.getByTestId("save-workflow-btn"));
    await waitFor(() => expect(server.posts).toHaveLength(1));
    const at = Object.fromEntries(server.posts[0]!.graph.nodes.map(({ id, ui_position }) => [id, ui_position]));
    expect(at.data!.x).toBeLessThan(at.fast_sma!.x);
    expect(at.fast_sma!.x).toBe(at.slow_sma!.x);
    expect(at.fast_sma!.y).not.toBe(at.slow_sma!.y);
  });
});
