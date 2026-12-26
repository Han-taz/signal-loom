import { act, cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it } from "vitest";

import { AgentMarkdown } from "@/components/agent/AgentMarkdown";
import type { AgentStep } from "@/lib/agent-schemas";
import { takeStrategyDraft } from "@/lib/strategy-editor-bridge";
import { writePref } from "@/lib/viewer-prefs";
import { STRATEGY_PRESETS } from "@/lib/workflow-graph";
import type { WorkflowGraph } from "@/lib/workflow-schemas";
import { openFakeEditor } from "@/test/fake-editor";
import { fakeClient, json, NOW, type Handler } from "@/test/fake-server";
import { navigation } from "@/test/navigation";
import { renderApp } from "@/test/render-app";

type Json = Record<string, unknown>;
let editor: ReturnType<typeof openFakeEditor> | null = null;
afterEach(() => {
  cleanup();
  act(() => editor?.detach());
  editor = null;
  takeStrategyDraft();
});

const LATER = "2099-01-01T00:00:00Z";
let turns = 0;
const answer = (patch: Json = {}): Json => ({
  type: "done", turn_id: `turn-${++turns}`, thread_id: "thr-server", intent: "general_help", reply_text: "정상 답변", model_used: "ollama/qwen", ...patch,
});
const stream = (...records: unknown[]) => new Response(records.map((record) => `${JSON.stringify(record)}\n`).join(""), { headers: { "content-type": "application/x-ndjson" } });
const step = (patch: Partial<AgentStep> = {}): Json => ({ type: "step", step: 1, tool: "web_search", label_ko: "뉴스 검색", label_en: "Web search", state: "running", summary: "", ...patch });

/** A stream the test writes to, which ends with an abort like a real connection does. */
function openStream(signal: AbortSignal | null | undefined) {
  let controller!: ReadableStreamDefaultController<Uint8Array>;
  const body = new ReadableStream<Uint8Array>({ start(created) { controller = created; } });
  signal?.addEventListener("abort", () => controller.error(new DOMException("Aborted", "AbortError")));
  return { response: new Response(body), send: (record: unknown) => controller.enqueue(new TextEncoder().encode(`${JSON.stringify(record)}\n`)), close: () => controller.close() };
}

const MODELS = { configured: true, default_model: "codex/gpt", models: ["codex/gpt", "ollama/qwen"] };
const SEARCH = {
  connected: false, active_provider: null, how_to_connect_ko: "", how_to_connect_en: "",
  providers: [{ id: "gdelt", label: "GDELT", needs_key: false, configured: true, signup_url: null, terms_url: "https://t.example", limits_ko: "제목만 찾습니다.", limits_en: "Titles only." },
    { id: "tavily", label: "Tavily", needs_key: true, configured: false, signup_url: "https://app.tavily.com", terms_url: "https://t.example", limits_ko: "키가 필요합니다.", limits_en: "Needs a key." }],
};
const watch = (patch: Json = {}): Json => ({
  watch_id: "watch-1", condition: { kind: "price", symbol: { exchange: "KRX", ticker: "005930" }, operator: "gte", price: "80000" }, note: "", status: "active", created_by: "user",
  created_at_utc: NOW, expires_at_utc: LATER, next_due_at_utc: null, last_checked_at_utc: null, last_error: null, last_triggered_at_utc: null, last_price: null, notice: "none", ...patch,
});

async function openPane(handle: Handler = () => undefined, path = "/") {
  const user = userEvent.setup();
  const server = fakeClient((url, init) => handle(url, init) ?? (url === "/llm/models" ? MODELS : url === "/agent/search" ? SEARCH
    : url === "/watches" ? { watches: [], active_count: 0, active_limit: 20 } : url.startsWith("/copilot/threads/") ? json({ detail: "not found" }, 404) : undefined));
  renderApp(<p>screen</p>, { client: server.client, path });
  await user.click(within(screen.getByTestId("right-pane")).getByRole("tab", { name: /^AI/ }));
  await waitFor(() => expect(screen.queryByText("지난 대화를 불러오는 중")).toBeNull());
  return { user, server, questions: () => server.sent("/copilot/stream").map(({ body }) => body as Json) };
}
async function say(user: ReturnType<typeof userEvent.setup>, text: string) {
  await user.type(screen.getByLabelText("AI에게 보낼 말"), text);
  await user.click(screen.getByRole("button", { name: "보내기" }));
}

describe("asking", () => {
  it("sends the chosen model, shows the answer, and keeps one chat across questions", async () => {
    const { user, questions } = await openPane((path) => path === "/copilot/stream" ? stream(answer()) : undefined);
    await waitFor(() => expect(screen.getByLabelText("AI 모델")).toBeEnabled());
    await user.selectOptions(screen.getByLabelText("AI 모델"), "ollama/qwen");
    await say(user, "안녕{Enter}");
    expect(await screen.findByText("정상 답변")).toBeVisible();
    await say(user, "또 질문");
    await waitFor(() => expect(questions()).toHaveLength(2));
    expect(questions()[0]).toMatchObject({ message: "안녕", model: "ollama/qwen", page: "/", locale: "ko", selection: null });
    expect(questions()[1]?.thread_id).toBe(questions()[0]?.thread_id);
  });

  it("shows each step while the agent works, before any answer", async () => {
    let live!: ReturnType<typeof openStream>;
    const { user } = await openPane((path, init) => path === "/copilot/stream" ? (live = openStream(init?.signal)).response : undefined);
    await say(user, "삼성전자 뉴스");
    expect(await screen.findByText("모델 답을 기다리는 중")).toBeVisible();
    act(() => live.send(step()));
    const steps = await screen.findByRole("list", { name: "진행 단계" });
    expect(within(steps).getByLabelText("진행 중")).toBeInTheDocument();
    act(() => live.send(step({ state: "done", summary: "2건" })));
    await waitFor(() => expect(within(steps).getByLabelText("완료")).toBeInTheDocument());
    expect(within(steps).getAllByRole("listitem")).toHaveLength(1);
    act(() => { live.send(answer()); live.close(); });
    expect(await screen.findByText("정상 답변")).toBeVisible();
    expect(screen.queryByRole("button", { name: "중지" })).toBeNull();
  });

  it.each([
    ["a model that took too long", () => json({ code: "backend_timeout", message: "timed out" }, 504), "AI 모델이 제시간에 답하지 않았습니다"],
    ["a failed turn", () => stream(step(), { type: "error", code: "turn_failed", message: "The turn failed." }), "The turn failed."],
    ["an answer that was cut off", () => stream(step()), "연결이 끊겨"],
  ])("explains %s and frees the input", async (_name, reply, text) => {
    const { user } = await openPane((path) => path === "/copilot/stream" ? reply() : undefined);
    await say(user, "질문");
    expect(await screen.findByRole("alert")).toHaveTextContent(text);
    expect(screen.queryByRole("button", { name: "중지" })).toBeNull();
  });
});

/** Sending "매일 아침 8시 50분에 알려 줘" makes an alert at once, so a press on it must not send it. */
describe("ready-made texts", () => {
  const field = () => screen.getByLabelText("AI에게 보낼 말");
  const starter = () => screen.getByRole("button", { name: "매일 아침 8시 50분에 알려 줘" });
  const changes = (server: { calls: readonly { method: string; path: string }[] }) => server.calls.filter(({ method, path }) => method !== "GET" && !path.startsWith("/risk/"));

  it("sends nothing when every control on the way is tabbed to and the example is pressed", async () => {
    const { user, server, questions } = await openPane((path) => path === "/copilot/stream" ? stream(answer()) : undefined);
    screen.getByRole("tab", { name: /^AI/ }).focus();
    for (let presses = 0; presses < 40 && document.activeElement !== starter(); presses += 1) await user.tab();
    expect(starter()).toHaveFocus();
    await user.keyboard("{Enter}");
    expect(field()).toHaveValue("매일 아침 8시 50분에 알려 줘");
    expect(field()).toHaveFocus();
    // The key is still down when the focus arrives in the field.
    fireEvent.keyDown(field(), { key: "Enter", repeat: true });
    expect(changes(server)).toEqual([]);
    await user.keyboard("{Enter}");
    await waitFor(() => expect(questions()).toHaveLength(1));
  });

  it("puts a follow-up into the field, replaces an unedited one and keeps the owner's own words", async () => {
    const { user, questions } = await openPane((path) => path === "/copilot/stream" ? stream(answer({ suggestions: ["가격 도달 알림 추가", "알림 시간 변경"] })) : undefined);
    await say(user, "안녕");
    await user.click(await screen.findByRole("button", { name: "가격 도달 알림 추가" }));
    await user.click(screen.getByRole("button", { name: "알림 시간 변경" }));
    expect(field()).toHaveValue("알림 시간 변경");
    await user.type(field(), " 9시로");
    await user.click(screen.getByRole("button", { name: "가격 도달 알림 추가" }));
    expect(field()).toHaveValue("알림 시간 변경 9시로\n가격 도달 알림 추가");
    expect(questions()).toHaveLength(1);
  });

  it("starts an alert from the form with its button only", async () => {
    const { user, server } = await openPane();
    await user.click(screen.getByRole("tab", { name: "감시" }));
    await user.click(await screen.findByRole("button", { name: "새 감시" }));
    await user.click(screen.getByRole("radio", { name: "시각" }));
    for (const input of [screen.getByRole("radio", { name: "시각" }), screen.getByLabelText("시각", { selector: "#alert-at" }), screen.getByLabelText("메모 (선택)")]) {
      input.focus();
      await user.keyboard("{Enter}");
    }
    expect(server.sent("/watches").filter(({ method }) => method === "POST")).toHaveLength(0);
    await user.click(screen.getByRole("button", { name: "감시 시작" }));
    await waitFor(() => expect(server.sent("/watches").filter(({ method }) => method === "POST")).toHaveLength(1));
  });
});

describe("stopping", () => {
  function stalled(threads: () => unknown) {
    const seen: { signal: AbortSignal | null | undefined }[] = [];
    const handle: Handler = (path, init) => {
      if (path.startsWith("/copilot/threads/")) return threads();
      if (path !== "/copilot/stream") return undefined;
      seen.push({ signal: init?.signal });
      return seen.length === 1 ? openStream(init?.signal).response : stream(answer());
    };
    return { handle, aborted: () => seen[0]?.signal?.aborted };
  }

  it("ends the request at once from any view, says that nothing changed, and can send it again", async () => {
    const { handle, aborted } = stalled(() => json({ detail: "none" }, 404));
    const { user, questions } = await openPane(handle);
    await say(user, "손절 5% 추가");
    await user.click(screen.getByRole("tab", { name: "감시" }));
    await user.click(screen.getByRole("button", { name: "중지" }));
    expect(aborted()).toBe(true);
    expect(screen.queryByRole("button", { name: "중지" })).toBeNull();
    await user.click(screen.getByRole("tab", { name: "대화" }));
    expect(await screen.findByText("답변을 중지했습니다. 바뀐 것은 없습니다.", {}, { timeout: 3000 })).toBeVisible();
    await user.click(screen.getByRole("button", { name: "질문을 입력칸에 다시 넣기" }));
    expect(questions()).toHaveLength(1);
    await user.click(screen.getByRole("button", { name: "보내기" }));
    expect(await screen.findByText("정상 답변")).toBeVisible();
    expect(questions()[1]?.message).toBe("손절 5% 추가");
  });

  it("shows the answer when the server had finished it before the stop arrived", async () => {
    const { handle } = stalled(() => ({
      thread_id: "thr-x", title: "t", created_at_utc: NOW, updated_at_utc: NOW,
      messages: [{ message_id: "u", seq: 1, role: "user", text: "감시 걸어 줘", created_at_utc: NOW }, { message_id: "a", seq: 2, role: "assistant", text: "감시를 시작했어요", created_at_utc: NOW }],
    }));
    const { user } = await openPane(handle);
    await say(user, "감시 걸어 줘");
    await user.click(screen.getByRole("button", { name: "중지" }));
    expect(await screen.findByText("감시를 시작했어요", {}, { timeout: 3000 })).toBeVisible();
    expect(screen.queryByText(/바뀐 것은 없습니다/)).toBeNull();
  });

  it("does not claim that nothing changed when the server cannot say", async () => {
    const { handle } = stalled(() => json({ code: "down", message: "down" }, 503));
    const { user } = await openPane(handle);
    await say(user, "질문");
    await user.keyboard("{Escape}");
    expect(await screen.findByText(/서버에서 확인하지 못했습니다/, {}, { timeout: 3000 })).toBeVisible();
  });

  /** The saved chats that a freshly loaded page asks for. */
  async function askedOnLoad() {
    cleanup();
    const asked: string[] = [];
    await openPane((path) => { if (path.startsWith("/copilot/threads/")) asked.push(path); return undefined; });
    return asked;
  }

  it("does not ask for a stopped first chat again after the page loads", async () => {
    writePref("agent.thread", "new");
    const { handle } = stalled(() => json({ detail: "none" }, 404));
    const { user } = await openPane(handle);
    await say(user, "첫 질문");
    await user.click(screen.getByRole("button", { name: "중지" }));
    await screen.findByText("답변을 중지했습니다. 바뀐 것은 없습니다.", {}, { timeout: 3000 });
    expect(await askedOnLoad()).toEqual([]);
  });

  it("forgets a remembered chat that no longer exists after asking for it once", async () => {
    writePref("agent.thread", "thr-gone");
    expect(await askedOnLoad()).toEqual(["/copilot/threads/thr-gone"]);
    expect(await askedOnLoad()).toEqual([]);
  });

  it("drops the running answer when a new chat starts", async () => {
    const { handle, aborted } = stalled(() => json({ detail: "none" }, 404));
    const { user } = await openPane(handle);
    await say(user, "첫 질문");
    await user.click(screen.getByRole("button", { name: "새 대화" }));
    expect(aborted()).toBe(true);
    expect(screen.queryByText("첫 질문")).toBeNull();
    expect(screen.queryByText(/중지했습니다/)).toBeNull();
  });
});

describe("saved chats", () => {
  it("opens the last chat again, and deletes one only after a confirmation", async () => {
    let threads = [{ thread_id: "thr-1", title: "엔비디아 전략 상담", message_count: 2, created_at_utc: NOW, updated_at_utc: NOW }];
    const { user } = await openPane((path, init) => {
      if (path === "/copilot/threads/thr-1" && init?.method === "DELETE") { threads = []; return { deleted: true, thread_id: "thr-1" }; }
      if (path === "/copilot/threads/thr-1") {
        return { ...threads[0], messages: [{ message_id: "u", seq: 1, role: "user", text: "엔비디아 알려줘", created_at_utc: NOW }, {
          message_id: "a", seq: 2, role: "assistant", text: "### 엔비디아 추천", created_at_utc: NOW,
          tool_calls: [{ tool: "get_live_quote", label_ko: "실시간 시세 조회", label_en: "Live quote", ok: true, summary: "NASDAQ:NVDA $138.20" }],
        }] };
      }
      return path.startsWith("/copilot/threads?") ? threads : undefined;
    });
    expect(await screen.findByRole("heading", { name: "엔비디아 추천" })).toBeVisible();
    await user.click(screen.getByRole("button", { name: /확인한 자료 1건/ }));
    expect(screen.getByText("NASDAQ:NVDA $138.20")).toBeVisible();

    await user.click(screen.getByRole("button", { name: "저장된 대화" }));
    await user.click(await screen.findByRole("button", { name: "엔비디아 전략 상담 지우기" }));
    expect(threads).toHaveLength(1);
    await user.click(screen.getByTestId("confirm-dialog-confirm"));
    expect(await screen.findByText("저장된 대화가 없습니다")).toBeVisible();
    await user.click(screen.getByRole("tab", { name: "대화" }));
    expect(screen.queryByText("엔비디아 알려줘")).toBeNull();
  });
});

describe("what the question is about", () => {
  it("names the stock on the chart, and sends nothing about it once removed", async () => {
    const { user, questions } = await openPane((path) => path === "/copilot/stream" ? stream(answer()) : undefined, "/chart");
    expect(await screen.findByTestId("agent-selection")).toHaveTextContent("삼성전자 005930");
    await say(user, "뉴스");
    await waitFor(() => expect(questions()[0]).toMatchObject({ page: "/chart", active_symbol: "KRX:005930", selection: { kind: "symbol", id: "KRX:005930" } }));
    await screen.findByText("정상 답변");
    await user.click(screen.getByRole("button", { name: "선택 빼기" }));
    await say(user, "다른 얘기");
    await waitFor(() => expect(questions()[1]).toMatchObject({ active_symbol: null, selection: null }));
  });

  it("names the selected block of the open strategy and sends the canvas untouched", async () => {
    editor = openFakeEditor(BASE, BASE.nodes[0]!.id);
    const { user, questions } = await openPane((path) => path === "/copilot/stream" ? stream(answer()) : undefined, "/strategies/wf");
    expect(screen.getByTestId("agent-selection")).toHaveTextContent("손절·익절 가드");
    await say(user, "설명해 줘");
    await waitFor(() => expect(questions()[0]).toMatchObject({ page: "/strategies", active_workflow: BASE, selected_node_id: BASE.nodes[0]!.id, selection: { kind: "condition" } }));
  });
});

const BASE: WorkflowGraph = STRATEGY_PRESETS[0]!.graph;
const CHANGES = [["c1", "손절 7% 추가", []], ["c2", "비중 20%", []], ["c3", "손절 뒤 5일 쉬기", ["c1"]]] as const;

/** The server's side of a change set: replays the chosen rows and refuses a canvas it does not know. */
function changeServer() {
  const dropped = new Set<string>();
  const states = new Map<string, string[]>([[JSON.stringify(BASE), []]]);
  const view = () => ({
    change_set_id: `chg-${turns}`, workflow_id: BASE.id, base_hash: "h", expires_at_utc: LATER,
    changes: CHANGES.map(([change_id, title, requires]) => ({ change_id, request: `말: ${title}`, title_ko: title, title_en: title, also_ko: change_id === "c1" ? ["3거래일 동안 다시 사지 않아요"] : [], also_en: [],
      requires, summary_ko: [], summary_en: [], node_ids: [change_id], dropped: dropped.has(change_id) })),
  });
  const calls: string[] = [];
  const handle: Handler = (path, init) => {
    if (path === "/copilot/stream") return stream(answer({ extras: { change_set: view() } }));
    const call = /^\/agent\/change-sets\/[^/]+\/(preview|apply|drop)$/.exec(path)?.[1];
    if (!call) return undefined;
    const body = JSON.parse(String(init?.body)) as { change_ids: string[]; active_workflow: WorkflowGraph };
    calls.push(`${call}:${body.change_ids.join("+")}`);
    if (call === "drop") {
      for (const id of body.change_ids) dropped.add(id);
      for (const [id, , requires] of CHANGES) if (requires.some((need) => dropped.has(need))) dropped.add(id);
      return view();
    }
    const already = states.get(JSON.stringify(body.active_workflow));
    if (!already) return json({ code: "workflow_revision_conflict", message: "changed" }, 409);
    const applied = CHANGES.map(([id]) => id).filter((id) => already.includes(id) || body.change_ids.includes(id));
    const graph = { ...BASE, description: `적용 ${applied.join("+")}` };
    if (call === "apply") states.set(JSON.stringify(graph), applied);
    const diff = { base_hash: "a", candidate_hash: "b", policy_before: BASE.execution_policy, policy_after: BASE.execution_policy };
    return { graph, diff, applied, change_set: view(), rule_ko: [`규칙 ${applied.join("+")}`], rule_en: [] };
  };
  return { handle, calls };
}

describe("strategy changes, one row per request", () => {
  const row = (name: string) => screen.getByRole("listitem", { name });
  async function propose() {
    editor = openFakeEditor(BASE);
    const server = changeServer();
    const pane = await openPane(server.handle, "/strategies/wf");
    await say(pane.user, "손절 7% 넣고 비중 20%로");
    await screen.findByTestId("change-set");
    await waitFor(() => expect(server.calls).toEqual(["preview:c1+c2+c3"]));
    return { ...pane, ...server, editor };
  }

  it("previews on arrival without changing the canvas", async () => {
    const { editor: opened } = await propose();
    await waitFor(() => expect(opened.preview()?.description).toBe("적용 c1+c2+c3"));
    expect(opened.canvas()).toEqual(BASE);
    expect(row("손절 7% 추가")).toHaveTextContent("요청한 말: “말: 손절 7% 추가”");
    expect(row("손절 7% 추가")).toHaveTextContent("함께: 3거래일 동안 다시 사지 않아요");
  });

  it("says the whole rule after each choice", async () => {
    const { user } = await propose();
    expect(await screen.findByRole("region", { name: "바뀐 뒤의 규칙" })).toHaveTextContent("이대로 적용하면규칙 c1+c2+c3");
    await user.click(within(row("비중 20%")).getByRole("button", { name: "이것만 보기" }));
    await waitFor(() => expect(screen.getByTestId("rule-after")).toHaveTextContent("보고 있는 1건만 적용하면규칙 c2"));
    await user.click(within(row("비중 20%")).getByRole("button", { name: "적용" }));
    await waitFor(() => expect(screen.getByTestId("rule-after")).toHaveTextContent("적용한 뒤의 규칙규칙 c2"));
  });

  it("applies every card with one press, and says the rule after all of them", async () => {
    const { user, editor: opened, calls } = await propose();
    expect(await screen.findByTestId("rule-after")).toHaveTextContent("이대로 적용하면규칙 c1+c2+c3");
    await user.click(screen.getByRole("button", { name: "모두 적용" }));
    await waitFor(() => expect(opened.canvas().description).toBe("적용 c1+c2+c3"));
    expect(calls.at(-1)).toBe("apply:c1+c2+c3");
    expect(screen.queryByRole("button", { name: "모두 적용" })).toBeNull();
  });

  it("closes an older proposal when a newer one stands below it, and ends the preview with the chat", async () => {
    const { user, editor: opened } = await propose();
    await user.type(screen.getByRole("textbox", { name: "AI에게 보낼 말" }), "하나 더");
    await user.click(screen.getByRole("button", { name: "보내기" }));
    await waitFor(() => expect(screen.getAllByTestId("change-set")).toHaveLength(2));
    const [older, newer] = screen.getAllByTestId("change-set");
    expect(older).toHaveTextContent("아래에 더 새로운 제안이 있습니다.");
    for (const button of within(older!).queryAllByRole("button", { name: /적용$/ })) expect(button).toBeDisabled();
    expect(within(newer!).getAllByRole("button", { name: "적용" })[0]).toBeEnabled();
    await waitFor(() => expect(opened.preview()).not.toBeNull());
    await user.click(screen.getByRole("button", { name: "새 대화" }));
    expect(opened.preview()).toBeNull();
  });

  it("applies only the accepted row, then a second one, and follows undo", async () => {
    const { user, editor: opened } = await propose();
    await user.click(within(row("손절 7% 추가")).getByRole("button", { name: "적용" }));
    expect(await within(row("손절 7% 추가")).findByText("적용됨")).toBeVisible();
    expect(opened.canvas().description).toBe("적용 c1");
    expect(within(row("비중 20%")).queryByText("적용됨")).toBeNull();

    await user.click(within(row("비중 20%")).getByRole("button", { name: "적용" }));
    await waitFor(() => expect(opened.canvas().description).toBe("적용 c1+c2"));
    act(() => opened.undo());
    expect(within(row("비중 20%")).getByRole("button", { name: "적용" })).toBeEnabled();
    expect(within(row("손절 7% 추가")).getByText("적용됨")).toBeVisible();
    act(() => opened.undo());
    expect(opened.canvas()).toEqual(BASE);
    expect(screen.queryByText("적용됨")).toBeNull();
  });

  it("applies a row together with the row it needs, and discards the pair together", async () => {
    const { user, calls } = await propose();
    expect(row("손절 뒤 5일 쉬기")).toHaveTextContent("먼저 필요한 변경: 손절 7% 추가");
    await user.click(within(row("손절 7% 추가")).getByRole("button", { name: "버리기" }));
    expect(await within(row("손절 뒤 5일 쉬기")).findByText("버림")).toBeVisible();
    expect(within(row("손절 7% 추가")).queryByRole("button", { name: "적용" })).toBeNull();
    expect(calls.at(-1)).toBe("drop:c1");
  });

  it("sends the needed row along", async () => {
    const { user, editor: opened } = await propose();
    await user.click(within(row("손절 뒤 5일 쉬기")).getByRole("button", { name: "함께 적용" }));
    await waitFor(() => expect(opened.canvas().description).toBe("적용 c1+c3"));
  });

  it("locks after an edit by hand and asks the same question again", async () => {
    const { user, editor: opened, questions } = await propose();
    act(() => opened.edit({ name: "내가 고침" }));
    expect(within(row("비중 20%")).getByRole("button", { name: "적용" })).toBeDisabled();
    act(() => opened.undo());
    expect(within(row("비중 20%")).getByRole("button", { name: "적용" })).toBeEnabled();
    act(() => opened.edit({ name: "내가 고침" }));
    await user.click(screen.getByRole("button", { name: "질문을 입력칸에 다시 넣기" }));
    expect(questions()).toHaveLength(1);
    await user.click(screen.getByRole("button", { name: "보내기" }));
    await waitFor(() => expect(questions()).toHaveLength(2));
    expect(questions()[1]).toMatchObject({ message: "손절 7% 넣고 비중 20%로", active_workflow: { name: "내가 고침" } });
  });

  it("leads to the strategy when the agent changed one that is not open", async () => {
    const server = changeServer();
    const { user } = await openPane(server.handle);
    await say(user, "내 전략에 손절 7%");
    await screen.findByTestId("change-set");
    expect(within(row("비중 20%")).getByRole("button", { name: "적용" })).toBeDisabled();
    await user.click(screen.getByRole("button", { name: "전략 열기" }));
    expect(navigation.push).toHaveBeenCalledWith(`/strategies/${BASE.id}`);
    act(() => { editor = openFakeEditor(BASE); });
    await user.click(within(row("비중 20%")).getByRole("button", { name: "적용" }));
    await waitFor(() => expect(editor?.canvas().description).toBe("적용 c2"));
  });

  it("lists every part that was not understood, with or without a change", async () => {
    const { user } = await openPane((path) => path === "/copilot/stream" ? stream(answer({ extras: { not_understood: [
      { text: "보름달 뜨면 매수", reason: "지원하지 않는 조건" }, { text: "텔레그램 알림", reason: "설정에서 켭니다" }] } })) : undefined);
    await say(user, "질문");
    const list = await screen.findByRole("region", { name: "처리하지 못한 부분" });
    expect(within(list).getAllByRole("listitem").map(({ textContent }) => textContent)).toEqual(["“보름달 뜨면 매수” 지원하지 않는 조건", "“텔레그램 알림” 설정에서 켭니다"]);
  });
});

describe("news and what may start after it", () => {
  const PROPOSAL = { proposal_id: "act-1", tool: "create_watch", summary_ko: "감시 추가: 삼성전자 80,000원 이상", summary_en: "Add", reason: "web_text_in_turn", expires_at_utc: LATER };
  let used = 0;
  const news = (patch: Json) => answer({ extras: patch });

  it("shows source, date and link, says when a date is only the time found, credits GDELT, and drops an unsafe address", async () => {
    const source = { title: "삼성 실적", url: "https://etnews.com/a", source: "etnews.com", snippet: "", date: "2026-12-24T01:15:00Z", date_kind: "seen", provider: "gdelt" };
    const { user } = await openPane((path) => path === "/copilot/stream" ? stream(news({ web_sources: [source, { ...source, title: "둘째", url: "https://b.example", date_kind: "published" }, { ...source, title: "나쁨", url: "javascript:alert(1)" }] })) : undefined);
    await say(user, "뉴스");
    const list = await screen.findByRole("region", { name: "출처" });
    const [first, second, ...rest] = within(within(list).getByRole("list")).getAllByRole("listitem");
    expect(rest).toHaveLength(0);
    expect(within(first!).getByRole("link", { name: /삼성 실적/ })).toHaveAttribute("href", "https://etnews.com/a");
    expect(first).toHaveTextContent(/etnews\.com · 2026.*수집/);
    expect(second).toHaveTextContent(/발행/);
    expect(within(list).getByRole("link", { name: "The GDELT Project" })).toHaveAttribute("href", "https://www.gdeltproject.org/");
  });

  async function proposal(respond: (path: string) => unknown) {
    const id = `act-${++used}`;
    const pane = await openPane((path) => path === "/copilot/stream" ? stream(news({ action_proposals: [{ ...PROPOSAL, proposal_id: id }] }))
      : path.startsWith("/agent/proposals/") ? respond(path) : undefined);
    await say(pane.user, "뉴스 보고 감시 걸어");
    return { ...pane, card: await screen.findByTestId("action-proposal"), id };
  }
  const outcome = (ok: boolean, error: string | null = null) => ({ tool: "create_watch", ok, summary_ko: "", summary_en: "", result_id: ok ? "watch-1" : null, error });

  it("starts nothing until the user accepts, and then only once", async () => {
    const { user, card, server, id } = await proposal(() => outcome(true));
    expect(card).toHaveTextContent("바로 시작하지 않았습니다");
    expect(server.calls.some(({ path }) => path.startsWith("/agent/proposals/"))).toBe(false);
    await user.click(within(card).getByRole("button", { name: "적용" }));
    expect(await within(card).findByText("적용됨")).toBeVisible();
    expect(within(card).queryByRole("button")).toBeNull();
    expect(server.sent(`/agent/proposals/${id}/accept`)).toHaveLength(1);
  });

  it("keeps a proposal that could not start, and says why", async () => {
    const { user, card } = await proposal(() => outcome(false, "There are already 20 active watches."));
    await user.click(within(card).getByRole("button", { name: "적용" }));
    expect(await within(card).findByRole("alert")).toHaveTextContent("20 active watches");
    expect(within(card).getByRole("button", { name: "적용" })).toBeEnabled();
  });

  it("discards one, and closes one that is already gone", async () => {
    const first = await proposal(() => new Response(null, { status: 204 }));
    await first.user.click(within(first.card).getByRole("button", { name: "버리기" }));
    expect(await within(first.card).findByText("버림")).toBeVisible();
    cleanup();
    const second = await proposal(() => json({ detail: "gone" }, 404));
    await second.user.click(within(second.card).getByRole("button", { name: "적용" }));
    expect(await within(second.card).findByText("이미 처리했거나 시간이 지난 제안입니다.")).toBeVisible();
  });

  it("connects a news search from the pane", async () => {
    let connected = false;
    const { user, server } = await openPane((path, init) => {
      if (path !== "/agent/search") return undefined;
      if (init?.method === "PUT") connected = true;
      return connected ? { ...SEARCH, connected, active_provider: "gdelt" } : SEARCH;
    });
    await user.click(await screen.findByRole("button", { name: /뉴스 검색 꺼짐/ }));
    const gdelt = screen.getByRole("region", { name: "GDELT" });
    expect(within(screen.getByRole("region", { name: "Tavily" })).getByRole("button", { name: "연결" })).toBeDisabled();
    await user.click(within(gdelt).getByRole("button", { name: "연결" }));
    expect(await screen.findByRole("button", { name: /뉴스 검색 켜짐 · GDELT/ })).toBeVisible();
    expect(server.calls.find(({ method }) => method === "PUT")?.body).toEqual({ provider: "gdelt" });
  });
});

describe("orders", () => {
  const draft = { exchange: "NASDAQ", ticker: "MSFT", name: "Microsoft", side: "sell", order_kind: "limit", quantity: "3", limit_price: "410", currency: "USD", estimated_total: "1230", quote_as_of_utc: NOW };

  it("fills the ticket on any screen and never sends the order (Y8)", async () => {
    const { user, server } = await openPane((path) => path === "/copilot/stream" ? stream(answer({ order_draft: draft })) : undefined, "/settings");
    await say(user, "MSFT 3주 팔 준비");
    await user.click(within(await screen.findByTestId("order-draft")).getByRole("button", { name: "주문서에 채우기" }));
    expect(screen.getByRole("form", { name: "주문서" })).toBeVisible();
    expect(screen.getByLabelText("지정가")).toHaveValue("410");
    expect(screen.getByLabelText("수량 (주)")).toHaveValue("3");
    expect(screen.getByRole("radio", { name: "매도" })).toBeChecked();
    expect(server.sent("/orders/intents")).toHaveLength(0);
  });
});

describe("cards from the server", () => {
  const surface = (root: Json, view: Json = {}) => [
    { version: "1.0", createSurface: { surfaceId: "s1", catalogId: "signalloom.v1" } },
    { version: "1.0", updateComponents: { surfaceId: "s1", components: [{ id: "root", children: [], ...root }] } },
    { version: "1.0", updateDataModel: { surfaceId: "s1", path: "/", value: { view } } },
  ];

  it("opens a new strategy as an unsaved draft", async () => {
    const { user, server } = await openPane((path) => path === "/copilot/stream" ? stream(answer({ surfaces: surface({
      component: "WorkflowDiffCard", props: { title: "새 전략 미리보기", workflowName: "내 전략", changes: ["+ 노드 추가: g (position_guard) · stop_loss_pct=0.05"], proposalId: "p1", proposalSignature: "sig" } }) }))
      : path === "/copilot/action" ? { ok: true, action_name: "apply_proposal", reply_text: "초안을 만들었어요.", applied_graph: BASE } : undefined);
    await say(user, "전략 만들어 줘");
    const card = await screen.findByRole("region", { name: "새 전략 미리보기" });
    expect(card).toHaveTextContent("추가: 손절·익절 가드 (손절 5%)");
    await user.click(within(card).getByRole("button", { name: "편집기에서 열기" }));
    await waitFor(() => expect(navigation.push).toHaveBeenCalledWith("/strategies/new"));
    expect(takeStrategyDraft()).toEqual(BASE);
    expect(server.sent("/copilot/action")[0]?.body).toMatchObject({ action: { name: "apply_proposal", context: { proposalId: "p1", proposalSignature: "sig" } } });
    expect(server.sent("/workflows")).toHaveLength(0);
  });

  it("draws nothing for a component it does not know", async () => {
    const { user } = await openPane((path) => path === "/copilot/stream" ? stream(answer({ surfaces: surface({ component: "ArbitraryScriptWidget", props: { title: "evil" } }) })) : undefined);
    await say(user, "질문");
    await screen.findByText("정상 답변");
    expect(screen.queryByText("evil")).toBeNull();
  });

  it("never deletes a strategy from the chat", async () => {
    const { user, server } = await openPane((path) => path === "/copilot/stream" ? stream(answer({ surfaces: surface({
      component: "ConfirmDangerCard", props: { targetName: "테스트 전략", warning: "실행 중인 스케줄이 있어 삭제할 수 없어요.", blocked: true } }) })) : undefined);
    await say(user, "전략 삭제해 줘");
    const card = await screen.findByRole("region", { name: "삭제할 전략" });
    expect(card).toHaveTextContent("실행 중인 스케줄이 있어");
    expect(within(card).queryByRole("button")).toBeNull();
    expect(within(card).getByRole("link")).toHaveAttribute("href", "/strategies");
    expect(server.calls.some(({ method }) => method === "DELETE")).toBe(false);
  });

  it.each([[{ llm_used: true }, "AI가 쓴 답이라 틀릴 수 있음 · qwen"], [{ llm_used: false, model_used: null }, "앱의 규칙으로 바로 답함"]])("says who wrote the answer: %o", async (patch, line) => {
    const { user } = await openPane((path) => path === "/copilot/stream" ? stream(answer(patch)) : undefined);
    await say(user, "안녕");
    expect(await screen.findByText(line)).toBeVisible();
  });

  it("finds a word in the glossary and puts an example into the field without sending it", async () => {
    const { user, questions } = await openPane((path) => path === "/copilot/glossary" ? {
      frames: [{ form: "A 말고 B", example: "RSI 70 말고 80에서 팔아", means: "A를 빼고 B로 바꿔요." }],
      groups: [{ title: "파는 규칙", words: [{ name: "손절", means: "내리면 팔아요.", says: ["로스컷", "손절선"], example: "손절 5%로 바꿔줘" }, { name: "익절", means: "오르면 팔아요.", says: ["목표 수익"], example: "" }] }],
    } : undefined);
    await user.click(screen.getByRole("button", { name: "용어사전" }));
    expect(await screen.findByText("로스컷 · 손절선")).toBeVisible();
    await user.type(screen.getByLabelText("용어 찾기"), "로스 컷");
    expect(screen.queryByText("익절")).toBeNull();
    await user.type(screen.getByLabelText("용어 찾기"), "무지개");
    expect(screen.getByText("찾는 말이 사전에 없습니다")).toBeVisible();
    await user.clear(screen.getByLabelText("용어 찾기"));
    await user.click(screen.getByRole("button", { name: "손절 5%로 바꿔줘" }));
    expect(screen.getByLabelText("AI에게 보낼 말")).toHaveValue("손절 5%로 바꿔줘");
    expect(questions()).toHaveLength(0);
  });

  it("keeps the result of each offered sentence with its number", () => {
    const { container } = renderApp(<AgentMarkdown content={"1. 손절만 없애줘\n   - 그 뒤 파는 규칙 1개: 익절 20%\n2. 익절만 없애줘\n   - 그 뒤 파는 규칙 1개: 손절 8%"} />, { client: fakeClient().client, frame: "bar" });
    const items = [...container.querySelectorAll("ol > li")].map((li) => li.textContent);
    expect(container.querySelectorAll("ol")).toHaveLength(1);
    expect(items).toEqual(["손절만 없애줘그 뒤 파는 규칙 1개: 익절 20%", "익절만 없애줘그 뒤 파는 규칙 1개: 손절 8%"]);
  });

  it("renders Markdown without running HTML from it", () => {
    const { container } = renderApp(<AgentMarkdown content={"### 제목\n\n- **굵게** <script>alert(1)</script>\n\n| 지표 | 값 |\n| --- | --- |\n| RSI | 30 |\n\n[나쁨](javascript:alert(1))"} />, { client: fakeClient().client, frame: "bar" });
    expect(screen.getByRole("heading", { name: "제목" })).toBeVisible();
    expect(screen.getByRole("table")).toBeVisible();
    expect(container.querySelector("script")).toBeNull();
    expect(container.textContent).toContain("<script>alert(1)</script>");
    expect(screen.queryByRole("link", { name: "나쁨" })).toBeNull();
  });
});

describe("alerts", () => {
  function watchServer(first: Json[] = []) {
    let watches = first;
    const bodies: [string, unknown][] = [];
    const handle: Handler = (path, init) => {
      if (!path.startsWith("/watches")) return undefined;
      const method = init?.method ?? "GET";
      const body = init?.body ? JSON.parse(String(init.body)) as Json : undefined;
      if (method !== "GET") bodies.push([method, body]);
      if (method === "POST") { watches = [watch({ ...body, expires_in_days: undefined }), ...watches]; return watches[0]; }
      if (method === "PATCH") { watches = watches.map((item) => ({ ...item, ...body, expires_in_days: undefined })); return watches[0]; }
      if (method === "DELETE") { watches = []; return new Response(null, { status: 204 }); }
      return { watches, active_count: watches.length, active_limit: 20 };
    };
    return { handle, bodies };
  }

  it("creates, edits and deletes a price alert", async () => {
    const server = watchServer();
    const { user } = await openPane(server.handle);
    await user.click(screen.getByRole("tab", { name: "감시" }));
    await user.click(await screen.findByRole("button", { name: "새 감시" }));
    expect(screen.getByRole("button", { name: "감시 시작" })).toBeDisabled();
    await user.type(screen.getByLabelText("가격 (원)"), "80000");
    await user.click(screen.getByRole("button", { name: "감시 시작" }));
    const row = await screen.findByTestId("alert-watch-1");
    expect(row).toHaveTextContent("80,000원 이상");

    await user.click(within(row).getByRole("button", { name: "고치기" }));
    await user.clear(screen.getByLabelText("가격 (원)"));
    await user.type(screen.getByLabelText("가격 (원)"), "70000");
    await user.selectOptions(screen.getByLabelText("비교"), "이하");
    await user.click(screen.getByRole("button", { name: "저장" }));
    expect(await screen.findByTestId("alert-watch-1")).toHaveTextContent("70,000원 이하");

    await user.click(screen.getByRole("button", { name: "지우기" }));
    expect(server.bodies.map(([method]) => method)).toEqual(["POST", "PATCH"]);
    await user.click(screen.getByTestId("confirm-dialog-confirm"));
    expect(await screen.findByText("감시가 없습니다")).toBeVisible();
    const samsung = { exchange: "KRX", ticker: "005930" };
    expect(server.bodies).toEqual([
      ["POST", { condition: { kind: "price", symbol: samsung, operator: "gte", price: "80000" }, note: "", expires_in_days: 30 }],
      ["PATCH", { condition: { kind: "price", symbol: samsung, operator: "lte", price: "70000" }, note: "" }],
      ["DELETE", undefined],
    ]);
  });

  it("creates a daily time alert and shows the server's refusal in its own words", async () => {
    const server = watchServer();
    const { user } = await openPane((path, init) => path === "/watches" && init?.method === "POST" ? json({ detail: "기한이 알림 시각보다 먼저 끝납니다. 기간을 늘리세요." }, 422) : server.handle(path, init));
    await user.click(screen.getByRole("tab", { name: "감시" }));
    await user.click(await screen.findByRole("button", { name: "새 감시" }));
    await user.click(screen.getByRole("radio", { name: "시각" }));
    await user.selectOptions(screen.getByLabelText("반복"), "매일");
    await user.click(screen.getByRole("button", { name: "감시 시작" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("기한이 알림 시각보다 먼저 끝납니다. 기간을 늘리세요.");
    expect(screen.getByRole("button", { name: "감시 시작" })).toBeEnabled();
  });

  it("counts a fired alert on the closed tab until it was seen, because no channel may exist", async () => {
    const fired = watch({ status: "triggered", last_triggered_at_utc: NOW, last_price: "80100", notice: "no_channel" });
    const { user } = await openPane(watchServer([fired]).handle);
    const tab = () => within(screen.getByTestId("right-pane")).getByRole("tab", { name: /^AI/ });
    expect(tab()).toHaveTextContent("AI1");
    await user.click(await screen.findByRole("button", { name: /감시 1건이 울렸습니다/ }));
    const row = await screen.findByTestId("alert-watch-1");
    expect(row).toHaveTextContent("80,100원");
    expect(row).toHaveTextContent("알림 채널이 없어 여기에만 표시합니다");
    expect(tab()).toHaveTextContent(/^AI$/);
  });
});
