import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { A2UISurfaceRenderer } from "@/components/copilot/A2UISurfaceRenderer";
import {
  COPILOT_APPLY_GRAPH_EVENT,
  emitApplyGraph,
  publishCopilotContext,
} from "@/components/copilot/copilot-events";
import { CopilotMarkdown } from "@/components/copilot/CopilotMarkdown";
import { CopilotPanel } from "@/components/copilot/CopilotPanel";
import { I18nProvider } from "@/design-system/i18n";
import { ThemeProvider } from "@/design-system/theme-provider";
import { resolvePointer, setFormPointer } from "@/lib/a2ui-pointer";
import type { A2UISurfaceState } from "@/lib/a2ui-schemas";
import { SignalLoomApiClient } from "@/lib/api";
import { STRATEGY_PRESETS } from "@/lib/workflow-graph";
import type { WorkflowGraph } from "@/lib/workflow-schemas";

afterEach(() => {
  cleanup();
  try {
    window.localStorage.clear();
  } catch {
    // ignore
  }
});

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

function wrap(ui: React.ReactNode) {
  return render(
    <I18nProvider>
      <ThemeProvider>{ui}</ThemeProvider>
    </I18nProvider>,
  );
}

describe("A2UI v1.0 RFC 6901 pointer security & SurfaceRenderer guarantees", () => {
  it("restricts JSON Pointer reads to /view & /form and writes strictly to /form leaves", () => {
    const model = { view: { title: "Safe" }, form: { equityFraction: "0.15" }, secrets: { key: "nope" } };
    expect(resolvePointer(model, "/view/title")).toBe("Safe");
    expect(resolvePointer(model, "/form/equityFraction")).toBe("0.15");
    expect(resolvePointer(model, "/secrets/key")).toBeUndefined();
    expect(resolvePointer(model, "/__proto__/polluted")).toBeUndefined();
    expect(resolvePointer(model, "/")).toBeUndefined();

    // Writing to /view or prototype keys must be a no-op
    const unchangedView = setFormPointer(model, "/view/title", "hacked");
    expect(unchangedView).toBe(model);
    const unchangedProto = setFormPointer(model, "/form/__proto__", "hacked");
    expect(unchangedProto).toBe(model);

    // Writing to a /form leaf updates immutably
    const updated = setFormPointer(model, "/form/equityFraction", "0.25");
    expect(resolvePointer(updated, "/form/equityFraction")).toBe("0.25");
    expect(resolvePointer(model, "/form/equityFraction")).toBe("0.15");
  });

  it("safely ignores unknown components and locks stale WorkflowDiffCard apply button", () => {
    const unknownSurface: A2UISurfaceState = {
      surfaceId: "s_unknown",
      catalogId: "signalloom.v1",
      components: {
        root: { id: "root", component: "ArbitraryScriptWidget", children: [], props: {} },
      },
      dataModel: {},
    };
    const { container } = wrap(
      <A2UISurfaceRenderer
        surface={unknownSurface}
        onUpdateDataModel={vi.fn()}
        onDispatchAction={vi.fn()}
      />,
    );
    expect(container.querySelector('[data-testid="a2ui-surface-s_unknown"]')).toBeNull();
    cleanup();

    const diffSurface: A2UISurfaceState = {
      surfaceId: "s_diff",
      catalogId: "signalloom.v1",
      components: {
        root: {
          id: "root",
          component: "WorkflowDiffCard",
          children: [],
          props: {
            title: "워크플로우 변경 미리보기",
            workflowName: "삼성전자 전략",
            changes: ["+ 노드 추가: rsi_14 (indicator)"],
            proposalId: "prop-1",
            proposalSignature: "sig-1",
          },
        },
      },
      dataModel: {},
    };

    wrap(
      <A2UISurfaceRenderer
        surface={diffSurface}
        stale={true}
        onUpdateDataModel={vi.fn()}
        onDispatchAction={vi.fn()}
      />,
    );
    expect(screen.getByTestId("a2ui-apply-proposal-btn")).toHaveAttribute("aria-disabled", "true");
    expect(screen.getByText(/이전 규칙 기준/)).toBeVisible();
  });

  it("shows which requests were done and which were not above the actual changes", () => {
    const surface: A2UISurfaceState = {
      surfaceId: "s_req",
      catalogId: "signalloom.v1",
      components: {
        root: {
          id: "root",
          component: "WorkflowDiffCard",
          children: [],
          props: {
            title: "워크플로우 변경 미리보기",
            changes: { "@path": "/view/changes" },
            requests: { "@path": "/view/requests" },
          },
        },
      },
      dataModel: {
        view: {
          changes: ["~ 노드 수정: sizer (equity_fraction: 0.10 → 0.20)"],
          requests: [
            { text: "비중 20%", done: true, detail: "" },
            { text: "텔레그램 알림", done: false, detail: "지원하지 않는 기능" },
            "malformed",
          ],
        },
      },
    };
    wrap(
      <A2UISurfaceRenderer surface={surface} onUpdateDataModel={vi.fn()} onDispatchAction={vi.fn()} />,
    );
    const items = within(screen.getByTestId("a2ui-request-outcomes")).getAllByRole("listitem");
    expect(items.map((item) => item.textContent)).toEqual([
      "완료비중 20%",
      "안 됨텔레그램 알림 · 지원하지 않는 기능",
    ]);
    expect(screen.getByText(/0\.10 → 0\.20/)).toBeVisible();
  });

  it("holds a graph applied outside the Studio until the Studio opens", async () => {
    const received: unknown[] = [];
    const onApply = (e: Event) => received.push((e as CustomEvent).detail);
    const graph = { id: "wf-pending" } as unknown as WorkflowGraph;
    expect(emitApplyGraph(graph)).toBe(false);
    publishCopilotContext({ page: "/" });
    await Promise.resolve();
    publishCopilotContext({ page: "/studio" });
    window.addEventListener(COPILOT_APPLY_GRAPH_EVENT, onApply);
    await Promise.resolve();
    publishCopilotContext({ page: "/studio" });
    await Promise.resolve();
    window.removeEventListener(COPILOT_APPLY_GRAPH_EVENT, onApply);
    expect(received).toEqual([graph]);
  });

  it("blocks ConfirmDangerCard deletion when active schedule dependency exists", () => {
    const blockedSurface: A2UISurfaceState = {
      surfaceId: "s_del",
      catalogId: "signalloom.v1",
      components: {
        root: {
          id: "root",
          component: "ConfirmDangerCard",
          children: [],
          props: {
            title: "워크플로우 삭제 확인",
            targetId: "wf-1",
            targetName: "테스트 전략",
            warning: "실행 중인 스케줄이 있어 삭제할 수 없어요.",
            blocked: true,
            proposalId: "prop-del",
            proposalSignature: "sig-del",
          },
        },
      },
      dataModel: {},
    };
    wrap(
      <A2UISurfaceRenderer
        surface={blockedSurface}
        onUpdateDataModel={vi.fn()}
        onDispatchAction={vi.fn()}
      />,
    );
    expect(screen.getByTestId("a2ui-confirm-delete-btn")).toHaveAttribute("aria-disabled", "true");
  });

  it("renders interactive A2UI diff card in CopilotPanel, sends chosen model, and applies proposal", async () => {
    const user = userEvent.setup();
    const appliedGraphs: unknown[] = [];
    const sentTurns: Array<{ model?: string | null }> = [];
    const baseGraph = STRATEGY_PRESETS[0]!.graph;

    const client = new SignalLoomApiClient("http://test", async (input, init) => {
      const url = String(input);
      if (url.includes("/llm/models")) {
        return jsonResponse({
          configured: true,
          default_model: "litellm/solar-pro4",
          models: ["litellm/solar-pro4", "ollama/qwen3:32b", "codex/gpt-5.4"],
        });
      }
      if (url.endsWith("/copilot/turn") && init?.method === "POST") {
        sentTurns.push(JSON.parse(String(init.body)) as { model?: string | null });
        return jsonResponse({
          turn_id: "turn-1",
          intent: "edit_workflow",
          reply_text: "RSI 35 조건과 손절 -5% 가드 변경안을 만들었어요.",
          proposal_id: "prop-abc",
          proposal_signature: "sig-abc",
          candidate_graph: baseGraph,
          surfaces: [
            { version: "1.0", createSurface: { surfaceId: "diff_1", catalogId: "signalloom.v1", sendDataModel: false } },
            {
              version: "1.0",
              updateComponents: {
                surfaceId: "diff_1",
                components: [
                  {
                    id: "root",
                    component: "WorkflowDiffCard",
                    children: [],
                    props: {
                      title: "워크플로우 변경 미리보기",
                      workflowName: { "@path": "/view/workflowName" },
                      changes: { "@path": "/view/changes" },
                      proposalId: { "@path": "/view/proposalId" },
                      proposalSignature: { "@path": "/view/proposalSignature" },
                    },
                  },
                ],
              },
            },
            {
              version: "1.0",
              updateDataModel: {
                surfaceId: "diff_1",
                path: "/",
                value: {
                  view: {
                    workflowName: baseGraph.name,
                    changes: ["+ 노드 추가: rsi_14 (indicator)", "+ 노드 추가: pos_guard (position_guard)"],
                    proposalId: "prop-abc",
                    proposalSignature: "sig-abc",
                  },
                },
              },
            },
          ],
          llm_used: false,
        });
      }
      if (url.endsWith("/copilot/action") && init?.method === "POST") {
        return jsonResponse({
          ok: true,
          action_name: "apply_proposal",
          reply_text: "캔버스에 적용했어요.",
          surfaces: [{ version: "1.0", deleteSurface: { surfaceId: "diff_1" } }],
          applied_graph: baseGraph,
        });
      }
      return jsonResponse({});
    });

    wrap(
      <CopilotPanel
        client={client}
        context={{ page: "/studio", activeWorkflow: baseGraph, activeWorkflowKey: "k1" }}
        onApplyGraphDirect={(g) => appliedGraphs.push(g)}
      />,
    );

    const modelSelect = await screen.findByTestId("copilot-model-select");
    await waitFor(() => expect(modelSelect).toHaveTextContent("qwen3:32b"));
    await user.selectOptions(modelSelect, "ollama/qwen3:32b");

    const input = screen.getByTestId("copilot-input");
    fireEvent.change(input, { target: { value: "RSI 35 조건 추가해줘" } });
    await user.click(screen.getByTestId("copilot-send-btn"));

    expect(await screen.findByTestId("a2ui-workflow-diff-card")).toHaveTextContent("+ 노드 추가: rsi_14");
    expect(sentTurns[0]?.model).toBe("ollama/qwen3:32b");
    await user.click(screen.getByTestId("a2ui-apply-proposal-btn"));
    await waitFor(() => expect(appliedGraphs).toHaveLength(1));
    expect(screen.getByText("캔버스에 적용했어요.")).toBeVisible();
  });

  it("renders structured GFM Markdown safely without executing raw HTML", () => {
    const md = [
      "### RSI 전략 가이드",
      "",
      "- **과매도 구간**: `RSI <= 30` 매수 신호",
      "- **위험 관리**: <script>alert(1)</script> 안전 텍스트",
      "",
      "| 지표 | 기준값 |",
      "| --- | --- |",
      "| RSI | 30 |",
      "",
      "```json",
      '{"period": 14}',
      "```",
    ].join("\n");

    const { container } = wrap(<CopilotMarkdown content={md} />);
    expect(screen.getByRole("heading", { name: "RSI 전략 가이드" })).toBeVisible();
    expect(screen.getByText("과매도 구간")).toBeVisible();
    expect(screen.getByText("RSI <= 30")).toBeVisible();
    expect(screen.getByRole("table")).toBeVisible();
    expect(screen.getByText('{"period": 14}')).toBeVisible();
    // Raw HTML script tag must NEVER be injected into the DOM
    expect(container.querySelector("script")).toBeNull();
    expect(container.textContent).toContain("<script>alert(1)</script>");
  });

  it("restores persisted threads on reopen, switches/deletes in history, and starts a clean new chat", async () => {
    const user = userEvent.setup();
    let threads = [
      {
        thread_id: "thr-saved-1",
        title: "엔비디아 전략 상담",
        model: "codex/gpt-6.3-astra",
        page: "/",
        message_count: 2,
        last_message_preview: "RSI 30 이하 전략을 추천해요.",
        created_at_utc: "2026-12-19T03:00:00Z",
        updated_at_utc: "2026-12-19T03:05:00Z",
      },
    ];
    const deletedIds: string[] = [];

    const client = new SignalLoomApiClient("http://test.local", async (input, init) => {
      const url = String(input);
      if (url.includes("/llm/models")) {
        return jsonResponse({
          configured: true,
          default_model: "codex/gpt-6.3-astra",
          models: ["codex/gpt-6.3-astra"],
        });
      }
      if (url.includes("/copilot/threads/thr-saved-1") && init?.method === "DELETE") {
        deletedIds.push("thr-saved-1");
        threads = [];
        return jsonResponse({ deleted: true, thread_id: "thr-saved-1" });
      }
      if (url.includes("/copilot/threads/thr-saved-1")) {
        return jsonResponse({
          thread_id: "thr-saved-1",
          title: "엔비디아 전략 상담",
          model: "codex/gpt-6.3-astra",
          page: "/",
          created_at_utc: "2026-12-19T03:00:00Z",
          updated_at_utc: "2026-12-19T03:05:00Z",
          messages: [
            {
              message_id: "u-1",
              seq: 1,
              role: "user",
              text: "엔비디아 전략 알려줘",
              surfaces: [],
              suggestions: [],
              proposal_expired: false,
              created_at_utc: "2026-12-19T03:00:00Z",
            },
            {
              message_id: "a-1",
              seq: 2,
              role: "assistant",
              text: "### 엔비디아 추천\n\n- **RSI 30 이하** 분할 매수",
              model_used: "codex/gpt-6.3-astra",
              surfaces: [],
              suggestions: ["엔비디아 200만원어치 RSI 과매도 전략 만들어줘"],
              tool_calls: [
                {
                  tool: "search_symbol",
                  label_ko: "종목 검색",
                  label_en: "Symbol Search",
                  arguments: { query: "엔비디아" },
                  ok: true,
                  summary: "엔비디아 → NASDAQ:NVDA",
                  latency_ms: 4,
                },
                {
                  tool: "get_live_quote",
                  label_ko: "실시간 시세 조회",
                  label_en: "Live Quote",
                  arguments: { exchange: "NASDAQ", ticker: "NVDA" },
                  ok: true,
                  summary: "NASDAQ:NVDA $138.20",
                  latency_ms: 312,
                },
              ],
              skills_used: ["stock_analysis"],
              proposal_expired: false,
              created_at_utc: "2026-12-19T03:01:00Z",
            },
          ],
        });
      }
      if (url.includes("/copilot/threads")) {
        return jsonResponse(threads);
      }
      return jsonResponse({});
    });

    // Mount simulates reopening the Copilot sheet after closing it
    wrap(<CopilotPanel client={client} context={{ page: "/" }} />);

    // Automatically restores saved thread messages & tool call trace without user clicking anything
    expect(await screen.findByText("엔비디아 전략 알려줘")).toBeVisible();
    expect(await screen.findByRole("heading", { name: "엔비디아 추천" })).toBeVisible();
    const traceBar = screen.getByTestId("copilot-tool-trace");
    expect(traceBar).toHaveTextContent("2개 도구 조회");
    await user.click(traceBar.querySelector("button")!);
    expect(traceBar).toHaveTextContent("NASDAQ:NVDA $138.20");

    // Open history panel, see saved thread, and delete it
    await user.click(screen.getByTestId("copilot-history-btn"));
    expect(await screen.findByTestId("copilot-history-panel")).toBeVisible();
    expect(screen.getByTestId("copilot-thread-item-thr-saved-1")).toHaveTextContent("엔비디아 전략 상담");

    await user.click(screen.getByTestId("copilot-thread-delete-thr-saved-1"));
    await waitFor(() => expect(deletedIds).toEqual(["thr-saved-1"]));
    expect(screen.queryByText("엔비디아 전략 알려줘")).toBeNull();
  });
});
