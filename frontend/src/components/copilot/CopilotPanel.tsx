"use client";

import { Badge } from "@astryxdesign/core/Badge";
import { Button } from "@astryxdesign/core/Button";
import { HStack } from "@astryxdesign/core/HStack";
import {
  AlertCircle,
  ArrowRight,
  ArrowUp,
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Copy,
  Cpu,
  History,
  MessageSquare,
  RefreshCw,
  ShieldAlert,
  ShoppingCart,
  Sparkles,
  Square,
  SquarePen,
  Trash2,
  Wand2,
  Workflow,
  Wrench,
  X,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState, type KeyboardEvent } from "react";

import { A2UISurfaceRenderer } from "@/components/copilot/A2UISurfaceRenderer";
import { CopilotMarkdown } from "@/components/copilot/CopilotMarkdown";
import {
  COPILOT_THREAD_SYNC_EVENT,
  emitApplyGraph,
  emitCopilotThreadSync,
  emitFillOrderDraft,
  emitWorkflowDeleted,
  readCopilotPref,
  writeCopilotPref,
  type CopilotPageContext,
  type CopilotThreadSyncDetail,
} from "@/components/copilot/copilot-events";
import { AI_PROVIDERS_CHANGED_EVENT } from "@/components/settings/AIProvidersPanel";
import { Alert } from "@/components/ui";
import { useI18n } from "@/design-system/i18n";
import {
  applyA2UIEnvelopes,
  type A2UIEnvelope,
  type A2UISurfaceState,
  type CopilotThreadDetail,
  type CopilotThreadSummary,
  type OrderDraftPayload,
  type ToolCallTrace,
} from "@/lib/a2ui-schemas";
import { ApiRequestError, type SignalLoomApiClient } from "@/lib/api";
import type { LlmModelsResponse, WorkflowGraph } from "@/lib/workflow-schemas";

interface ChatEntry {
  id: string;
  role: "user" | "assistant";
  text: string;
  surfaceIds: string[];
  suggestions?: string[];
  toolCalls?: ToolCallTrace[];
  skillsUsed?: string[];
  modelUsed?: string | null;
  baseWorkflowKey?: string;
  orderDraft?: OrderDraftPayload | null;
  proposalExpired?: boolean;
  stopped?: boolean;
}

function ToolCallTraceBar({
  traces,
  ko,
}: {
  traces: ToolCallTrace[];
  ko: boolean;
}) {
  const [expanded, setExpanded] = useState(false);
  if (traces.length === 0) return null;
  const stepNames = traces.map((t) => (ko ? t.label_ko : t.label_en)).join(" → ");
  return (
    <div
      className="rounded-xl border border-border bg-surface-elevated/45 text-xs"
      data-testid="copilot-tool-trace"
    >
      <button
        type="button"
        onClick={() => setExpanded((prev) => !prev)}
        className="flex w-full items-center justify-between gap-2 px-3 py-2 text-left transition-colors hover:bg-surface-elevated/70"
      >
        <span className="flex min-w-0 items-center gap-1.5">
          <Wrench size={12} className="shrink-0 text-accent" />
          <span className="shrink-0 font-medium text-foreground">
            {ko ? `${traces.length}개 도구 조회` : `${traces.length} tools`}
          </span>
          <span className="truncate text-muted-foreground">· {stepNames}</span>
        </span>
        {expanded ? (
          <ChevronDown size={13} className="shrink-0 text-muted-foreground" />
        ) : (
          <ChevronRight size={13} className="shrink-0 text-muted-foreground" />
        )}
      </button>
      {expanded && (
        <div className="space-y-1.5 border-t border-border/70 px-3 py-2">
          {traces.map((t, idx) => (
            <div key={`${t.tool}-${idx}`} className="flex items-center justify-between gap-2">
              <div className="flex min-w-0 items-center gap-1.5">
                {t.ok ? (
                  <CheckCircle2 size={12} className="shrink-0 text-positive-text" />
                ) : (
                  <AlertCircle size={12} className="shrink-0 text-warning-text" />
                )}
                <span className="shrink-0 font-medium text-foreground">
                  {ko ? t.label_ko : t.label_en}
                </span>
                {t.summary && (
                  <span className="truncate font-mono text-[11px] text-muted-foreground">
                    {t.summary}
                  </span>
                )}
              </div>
              <span className="shrink-0 font-mono text-[10.5px] text-muted-foreground">
                {t.latency_ms}ms
              </span>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

function hydrateThreadDetail(detail: CopilotThreadDetail): {
  entries: ChatEntry[];
  surfaces: Record<string, A2UISurfaceState>;
} {
  const allEnvelopes: A2UIEnvelope[] = [];
  const entries: ChatEntry[] = detail.messages.map((m) => {
    const createdIds: string[] = [];
    for (const env of m.surfaces) {
      allEnvelopes.push(env);
      if (env.createSurface?.surfaceId) {
        createdIds.push(env.createSurface.surfaceId);
      }
    }
    return {
      id: m.message_id,
      role: m.role,
      text: m.text,
      surfaceIds: createdIds,
      suggestions: m.suggestions,
      toolCalls: m.tool_calls,
      skillsUsed: m.skills_used,
      modelUsed: m.model_used ?? null,
      orderDraft: m.order_draft ?? null,
      proposalExpired: m.proposal_expired,
    };
  });
  return {
    entries,
    surfaces: applyA2UIEnvelopes({}, allEnvelopes),
  };
}

function formatThreadTime(iso: string, ko: boolean): string {
  const ts = Date.parse(iso);
  if (Number.isNaN(ts)) return "";
  const diffMin = Math.max(0, Math.floor((Date.now() - ts) / 60_000));
  if (diffMin < 1) return ko ? "방금 전" : "Just now";
  if (diffMin < 60) return ko ? `${diffMin}분 전` : `${diffMin}m ago`;
  const diffHr = Math.floor(diffMin / 60);
  if (diffHr < 24) return ko ? `${diffHr}시간 전` : `${diffHr}h ago`;
  const d = new Date(ts);
  return `${d.getMonth() + 1}/${d.getDate()}`;
}

interface StarterCard {
  title: string;
  prompt: string;
  icon: React.ReactNode;
}

interface CopilotPanelProps {
  client: SignalLoomApiClient;
  context: CopilotPageContext;
  initialPrompt?: string;
  variant?: "sheet" | "docked";
  onClose?: () => void;
  onApplyGraphDirect?: (graph: WorkflowGraph) => void;
  onWorkflowDeletedDirect?: (workflowId: string) => void;
  title?: string;
}

const PROVIDER_GROUP_LABELS: Record<string, string> = {
  codex: "Codex (ChatGPT OAuth)",
  openai: "OpenAI",
  gemini: "Google Gemini",
  anthropic: "Anthropic Claude",
  deepseek: "DeepSeek",
  glm: "Zhipu GLM",
  ollama: "Ollama (Local)",
  local_openai: "Self-Hosted",
  litellm: "LiteLLM",
};

function groupModelsByProvider(models: readonly string[]): Array<{ group: string; items: { value: string; label: string }[] }> {
  const buckets = new Map<string, { value: string; label: string }[]>();
  for (const fullRef of models) {
    const slash = fullRef.indexOf("/");
    const prefix = slash > 0 ? fullRef.slice(0, slash) : "other";
    const shortName = slash > 0 ? fullRef.slice(slash + 1) : fullRef;
    const groupLabel = PROVIDER_GROUP_LABELS[prefix] ?? "Models";
    const list = buckets.get(groupLabel) ?? [];
    list.push({ value: fullRef, label: shortName });
    buckets.set(groupLabel, list);
  }
  return Array.from(buckets.entries()).map(([group, items]) => ({ group, items }));
}

export function CopilotPanel({
  client,
  context,
  initialPrompt,
  variant = "docked",
  onClose,
  onApplyGraphDirect,
  onWorkflowDeletedDirect,
  title,
}: CopilotPanelProps) {
  const { locale } = useI18n();
  const ko = locale === "ko";
  const instanceIdRef = useRef(`cp-${Math.random().toString(36).slice(2, 10)}`);
  const [input, setInput] = useState(() => initialPrompt ?? readCopilotPref("draftInput"));
  const [activeThreadId, setActiveThreadId] = useState<string | null>(() => {
    const saved = readCopilotPref("activeThreadId");
    return saved && saved !== "__new__" ? saved : null;
  });
  const [threads, setThreads] = useState<CopilotThreadSummary[]>([]);
  const [showHistory, setShowHistory] = useState(false);
  const [loadingThread, setLoadingThread] = useState(false);
  const [messages, setMessages] = useState<ChatEntry[]>([]);
  const [surfaces, setSurfaces] = useState<Record<string, A2UISurfaceState>>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [llmModels, setLlmModels] = useState<LlmModelsResponse | null>(null);
  const [selectedModel, setSelectedModel] = useState<string>(() => readCopilotPref("selectedModel"));
  const [loadingModels, setLoadingModels] = useState(true);
  const [copiedMsgId, setCopiedMsgId] = useState<string | null>(null);
  const endRef = useRef<HTMLDivElement | null>(null);
  // The one answer being waited for. Null means no turn may still write to this chat.
  const turnRef = useRef<AbortController | null>(null);
  const [turnRunning, setTurnRunning] = useState(false);
  const [waitedSeconds, setWaitedSeconds] = useState(0);

  useEffect(() => {
    if (!turnRunning) return;
    const startedAt = Date.now();
    const timer = setInterval(
      () => setWaitedSeconds(Math.floor((Date.now() - startedAt) / 1000)),
      1000,
    );
    return () => clearInterval(timer);
  }, [turnRunning]);

  /** Drop the running answer without a trace, for when the chat it belongs to is left. */
  function abandonTurn() {
    const running = turnRef.current;
    if (!running) return;
    turnRef.current = null;
    running.abort();
    setTurnRunning(false);
    setBusy(false);
  }

  const openThreadById = useCallback(
    async (threadId: string, options?: { persistPref?: boolean }) => {
      const persistPref = options?.persistPref ?? true;
      setLoadingThread(true);
      try {
        const detail = await client.getCopilotThread(threadId);
        if (turnRef.current) return; // never load an old chat over a running answer
        const { entries, surfaces: restoredSurfaces } = hydrateThreadDetail(detail);
        setActiveThreadId(detail.thread_id);
        setMessages(entries);
        setSurfaces(restoredSurfaces);
        setError(null);
        if (detail.model && !readCopilotPref("selectedModel")) {
          setSelectedModel(detail.model);
        }
        if (persistPref) {
          writeCopilotPref("activeThreadId", detail.thread_id);
        }
      } catch {
        // Thread may have been deleted; stay clean without crashing
      } finally {
        setLoadingThread(false);
      }
    },
    [client],
  );

  const refreshThreadsAndHydrate = useCallback(
    async (preferredThreadId?: string | null) => {
      try {
        const list = await client.listCopilotThreads(30);
        setThreads(list);
        const pref = preferredThreadId !== undefined ? preferredThreadId : readCopilotPref("activeThreadId");
        if (pref === "__new__") {
          return;
        }
        const targetId =
          pref && list.some((t) => t.thread_id === pref)
            ? pref
            : list.length > 0
              ? list[0]!.thread_id
              : null;
        if (targetId) {
          await openThreadById(targetId, { persistPref: true });
        }
      } catch {
        // Fail-soft when backend threads endpoint is unavailable in isolated unit mocks
      }
    },
    [client, openThreadById],
  );

  useEffect(() => {
    void refreshThreadsAndHydrate();
    const onSync = (e: Event) => {
      const detail = (e as CustomEvent<CopilotThreadSyncDetail>).detail;
      if (!detail || detail.sourceId === instanceIdRef.current || turnRef.current) return;
      if (detail.activeThreadId === null) {
        setActiveThreadId(null);
        setMessages([]);
        setSurfaces({});
        setError(null);
        void client.listCopilotThreads(30).then(setThreads).catch(() => {});
      } else {
        void refreshThreadsAndHydrate(detail.activeThreadId);
      }
    };
    window.addEventListener(COPILOT_THREAD_SYNC_EVENT, onSync);
    return () => window.removeEventListener(COPILOT_THREAD_SYNC_EVENT, onSync);
  }, [client, refreshThreadsAndHydrate]);

  async function copyAssistantMessage(id: string, text: string) {
    try {
      await navigator.clipboard.writeText(text);
      setCopiedMsgId(id);
      setTimeout(() => {
        setCopiedMsgId((prev) => (prev === id ? null : prev));
      }, 1500);
    } catch {
      // Clipboard unavailable
    }
  }

  const loadModels = useCallback(
    async (refresh = false) => {
      setLoadingModels(true);
      try {
        const res = await client.listLlmModels(refresh);
        setLlmModels(res);
      } catch {
        // Fail-soft: deterministic rule fallback remains available
      } finally {
        setLoadingModels(false);
      }
    },
    [client],
  );

  useEffect(() => {
    void loadModels(false);
    const onChanged = () => {
      void loadModels(true);
    };
    window.addEventListener(AI_PROVIDERS_CHANGED_EVENT, onChanged);
    return () => window.removeEventListener(AI_PROVIDERS_CHANGED_EVENT, onChanged);
  }, [loadModels]);

  useEffect(() => {
    if (initialPrompt) setInput(initialPrompt);
  }, [initialPrompt]);

  useEffect(() => {
    endRef.current?.scrollIntoView?.({ behavior: "smooth" });
  }, [messages.length, busy]);

  const groupedModels = useMemo(
    () => groupModelsByProvider(llmModels?.models ?? []),
    [llmModels],
  );

  const starterCards: StarterCard[] =
    context.page === "/studio" && context.activeWorkflow
      ? ko
        ? [
            {
              title: "RSI · 손절 가드 추가",
              prompt: "여기에 RSI 35 이하 조건 추가하고 손절 -5% 가드 붙여줘",
              icon: <Workflow size={15} className="text-accent" />,
            },
            {
              title: "투자 비중 조정",
              prompt: "비중을 15%로 바꿔줘",
              icon: <Wand2 size={15} className="text-accent" />,
            },
            {
              title: "현재 워크플로우 요약",
              prompt: "지금 이 전략 쉽게 설명해줘",
              icon: <Sparkles size={15} className="text-accent" />,
            },
            {
              title: "전략 안전 삭제",
              prompt: "이 전략 삭제해줘",
              icon: <Trash2 size={15} className="text-danger-text" />,
            },
          ]
        : [
            {
              title: "Add RSI + Stop-Loss Guard",
              prompt: "Add RSI <= 35 condition and -5% stop loss guard",
              icon: <Workflow size={15} className="text-accent" />,
            },
            {
              title: "Adjust Allocation",
              prompt: "Change allocation to 15%",
              icon: <Wand2 size={15} className="text-accent" />,
            },
            {
              title: "Explain Workflow",
              prompt: "Explain this workflow simply",
              icon: <Sparkles size={15} className="text-accent" />,
            },
          ]
      : ko
        ? [
            {
              title: "전략 초안 만들기",
              prompt: "엔비디아 200만원어치 RSI 과매도 전략 만들어줘",
              icon: <Wand2 size={15} className="text-accent" />,
            },
            {
              title: "시세 조회 · 수동 주문 준비",
              prompt: "삼성전자 지금 얼마야? 100만원 안에서 지정가로 살 준비해줘",
              icon: <ShoppingCart size={15} className="text-accent" />,
            },
            {
              title: "주문 거절 원인 진단",
              prompt: "내 전략 왜 자꾸 거절돼?",
              icon: <ShieldAlert size={15} className="text-warning-text" />,
            },
          ]
        : [
            {
              title: "Draft a Strategy",
              prompt: "Build an NVDA RSI oversold strategy",
              icon: <Wand2 size={15} className="text-accent" />,
            },
            {
              title: "Quote & Order Draft",
              prompt: "Check Samsung quote and prepare a limit buy within 1M KRW",
              icon: <ShoppingCart size={15} className="text-accent" />,
            },
            {
              title: "Diagnose Rejections",
              prompt: "Why was my order rejected?",
              icon: <ShieldAlert size={15} className="text-warning-text" />,
            },
          ];

  async function sendMessage(rawText?: string) {
    const text = (rawText ?? input).trim();
    if (!text || busy) return;
    setInput("");
    writeCopilotPref("draftInput", "");
    setShowHistory(false);
    setError(null);
    const userMsg: ChatEntry = {
      id: `u-${Date.now()}`,
      role: "user",
      text,
      surfaceIds: [],
    };
    setMessages((prev) => [...prev, userMsg]);
    const turn = new AbortController();
    turnRef.current = turn;
    setWaitedSeconds(0);
    setTurnRunning(true);
    setBusy(true);
    try {
      const recentHistory = messages.slice(-6).map((m) => ({
        role: m.role,
        text: m.text.slice(0, 1500),
      }));
      const res = await client.sendCopilotTurn({
        message: text,
        page: context.page,
        locale,
        model: selectedModel || null,
        thread_id: activeThreadId,
        history: recentHistory,
        active_workflow: context.activeWorkflow ?? null,
        selected_node_id: context.selectedNodeId ?? null,
        active_symbol: context.activeSymbol ?? null,
      }, turn.signal);
      if (turnRef.current !== turn) return;
      const nextThreadId = res.thread_id ?? activeThreadId;
      if (nextThreadId) {
        setActiveThreadId(nextThreadId);
        writeCopilotPref("activeThreadId", nextThreadId);
      }
      const createdIds = res.surfaces
        .map((env) => env.createSurface?.surfaceId)
        .filter((sid): sid is string => Boolean(sid));
      setSurfaces((prev) => applyA2UIEnvelopes(prev, res.surfaces));
      setMessages((prev) => [
        ...prev,
        {
          id: res.turn_id,
          role: "assistant",
          text: res.reply_text,
          surfaceIds: createdIds,
          suggestions: res.suggestions ?? [],
          toolCalls: res.tool_calls ?? [],
          skillsUsed: res.skills_used ?? [],
          modelUsed: res.model_used ?? null,
          baseWorkflowKey: context.activeWorkflowKey,
          orderDraft: res.order_draft ?? null,
        },
      ]);
      void client.listCopilotThreads(30).then(setThreads).catch(() => {});
      emitCopilotThreadSync({
        sourceId: instanceIdRef.current,
        activeThreadId: nextThreadId ?? null,
      });
    } catch (err) {
      if (turnRef.current !== turn) return;
      if (turn.signal.aborted) {
        setMessages((prev) => [
          ...prev,
          {
            id: `stopped-${Date.now()}`,
            role: "assistant",
            text: ko
              ? "답변을 중지했어요. 바뀐 내용은 없어요. 다시 보내려면 아래를 눌러 주세요."
              : "Stopped. Nothing was changed. Use the button below to send it again.",
            surfaceIds: [],
            suggestions: [text],
            stopped: true,
          },
        ]);
      } else if (err instanceof ApiRequestError && err.code === "backend_timeout") {
        setError(
          ko
            ? "AI 모델이 제시간에 답하지 않았어요. 다시 보내거나 다른 모델을 골라 주세요."
            : "The AI model did not answer in time. Send it again or choose another model.",
        );
      } else {
        setError(err instanceof ApiRequestError ? err.message : String(err));
      }
    } finally {
      if (turnRef.current === turn) {
        turnRef.current = null;
        setTurnRunning(false);
        setBusy(false);
      }
    }
  }

  function handleUpdateDataModel(surfaceId: string, nextModel: Record<string, unknown>) {
    setSurfaces((prev) => {
      const cur = prev[surfaceId];
      if (!cur) return prev;
      return { ...prev, [surfaceId]: { ...cur, dataModel: nextModel } };
    });
  }

  async function handleDispatchAction(
    surfaceId: string,
    componentId: string,
    actionName: string,
    actionContext: Record<string, unknown>,
  ) {
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      const res = await client.sendCopilotAction({
        action: {
          version: "1.0",
          name: actionName,
          surfaceId,
          sourceComponentId: componentId,
          timestamp: new Date().toISOString(),
          context: actionContext,
        },
        locale,
        thread_id: activeThreadId,
        active_workflow: context.activeWorkflow ?? null,
      });
      setSurfaces((prev) => applyA2UIEnvelopes(prev, res.surfaces));
      let replyText = res.reply_text;
      if (res.applied_graph) {
        if (onApplyGraphDirect) onApplyGraphDirect(res.applied_graph);
        else if (!emitApplyGraph(res.applied_graph)) {
          replyText = ko
            ? "변경안을 준비했어요. **스튜디오**를 열면 캔버스에 올라와요. 영구 반영은 [저장]을 눌러 주세요."
            : "The draft is ready. Open the **Studio** to load it on the canvas, then Save to keep it.";
        }
      }
      if (res.deleted_workflow_id) {
        if (onWorkflowDeletedDirect) onWorkflowDeletedDirect(res.deleted_workflow_id);
        else emitWorkflowDeleted(res.deleted_workflow_id);
      }
      setMessages((prev) => [
        ...prev,
        {
          id: `act-${Date.now()}`,
          role: "assistant",
          text: replyText,
          surfaceIds: [],
        },
      ]);
      if (activeThreadId) {
        void client.listCopilotThreads(30).then(setThreads).catch(() => {});
        emitCopilotThreadSync({
          sourceId: instanceIdRef.current,
          activeThreadId,
        });
      }
    } catch (err) {
      setError(err instanceof ApiRequestError ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  }

  function handleStartNewChat() {
    abandonTurn();
    setActiveThreadId(null);
    writeCopilotPref("activeThreadId", "__new__");
    setMessages([]);
    setSurfaces({});
    setError(null);
    setShowHistory(false);
    emitCopilotThreadSync({
      sourceId: instanceIdRef.current,
      activeThreadId: null,
    });
  }

  async function handleSelectThread(threadId: string) {
    abandonTurn();
    setShowHistory(false);
    await openThreadById(threadId, { persistPref: true });
    emitCopilotThreadSync({
      sourceId: instanceIdRef.current,
      activeThreadId: threadId,
    });
  }

  async function handleDeleteThread(threadId: string) {
    try {
      await client.deleteCopilotThread(threadId);
      setThreads((prev) => prev.filter((t) => t.thread_id !== threadId));
      if (activeThreadId === threadId) {
        handleStartNewChat();
      } else {
        emitCopilotThreadSync({
          sourceId: instanceIdRef.current,
          activeThreadId,
        });
      }
    } catch (err) {
      setError(err instanceof ApiRequestError ? err.message : String(err));
    }
  }

  function handleKeyDown(e: KeyboardEvent<HTMLTextAreaElement>) {
    if (e.nativeEvent.isComposing) return;
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      void sendMessage();
    }
  }

  const pageLabel =
    context.page === "/studio"
      ? ko
        ? "스튜디오"
        : "Studio"
      : context.page === "/gurus"
        ? ko
          ? "유명인"
          : "Gurus"
        : ko
          ? "홈"
          : "Home";

  const containerClass =
    variant === "sheet"
      ? "flex h-full flex-col bg-surface"
      : "flex h-full flex-col rounded-xl border border-border-strong bg-surface";

  return (
    <div className={containerClass} data-testid="a2ui-copilot-panel">
      {/* Sleek single-row header */}
      <div className="flex items-center justify-between gap-2 border-b border-border px-4 py-3">
        <HStack gap={2} align="center" className="min-w-0">
          <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-accent/15 text-accent">
            <Sparkles size={15} />
          </span>
          <span className="truncate text-sm font-semibold text-foreground">
            {title ?? "SignalLoom AI"}
          </span>
          <Badge variant="neutral" label={pageLabel} />
          {context.activeWorkflow && (
            <span className="hidden truncate text-xs text-muted-foreground sm:inline">
              · {context.activeWorkflow.name}
            </span>
          )}
        </HStack>

        <HStack gap={1} align="center">
          <button
            type="button"
            aria-label={ko ? "이전 대화 목록" : "Chat history"}
            data-testid="copilot-history-btn"
            onClick={() => {
              const next = !showHistory;
              setShowHistory(next);
              if (next) {
                void client.listCopilotThreads(30).then(setThreads).catch(() => {});
              }
            }}
            className={`inline-flex h-7 items-center gap-1 rounded-lg px-2 text-xs font-medium transition-colors ${
              showHistory
                ? "bg-accent/15 text-accent"
                : "text-muted-foreground hover:bg-surface-elevated hover:text-foreground"
            }`}
          >
            <History size={14} />
            {threads.length > 0 && (
              <span className="font-mono text-[11px]">{threads.length}</span>
            )}
          </button>
          <Button
            type="button"
            size="sm"
            variant="ghost"
            isIconOnly
            icon={<SquarePen size={14} />}
            label={ko ? "새 대화" : "New chat"}
            data-testid="copilot-new-chat-btn"
            onClick={handleStartNewChat}
          />
          {onClose && (
            <Button
              type="button"
              size="sm"
              variant="ghost"
              isIconOnly
              icon={<X size={16} />}
              label={ko ? "닫기" : "Close"}
              data-testid="close-copilot-btn"
              onClick={onClose}
            />
          )}
        </HStack>
      </div>

      {/* Inline persistent thread history selector */}
      {showHistory && (
        <div
          className="max-h-72 overflow-y-auto border-b border-border bg-canvas/90 px-3 py-2.5"
          data-testid="copilot-history-panel"
        >
          <div className="mb-2 flex items-center justify-between px-1">
            <span className="text-xs font-semibold text-foreground">
              {ko ? "저장된 대화" : "Saved conversations"}
            </span>
            <button
              type="button"
              onClick={handleStartNewChat}
              className="text-xs font-medium text-accent hover:underline"
            >
              {ko ? "+ 새 대화 시작" : "+ New chat"}
            </button>
          </div>
          {threads.length === 0 ? (
            <p className="px-1 py-4 text-center text-xs text-muted-foreground">
              {ko ? "아직 저장된 대화가 없어요." : "No saved conversations yet."}
            </p>
          ) : (
            <div className="space-y-1">
              {threads.map((t) => {
                const isActive = t.thread_id === activeThreadId;
                return (
                  <div
                    key={t.thread_id}
                    className={`group flex items-center gap-2 rounded-xl border px-2.5 py-2 transition-colors ${
                      isActive
                        ? "border-accent/50 bg-accent/10"
                        : "border-transparent bg-surface/60 hover:border-border hover:bg-surface-elevated"
                    }`}
                  >
                    <button
                      type="button"
                      data-testid={`copilot-thread-item-${t.thread_id}`}
                      onClick={() => void handleSelectThread(t.thread_id)}
                      className="flex min-w-0 flex-1 items-start gap-2 text-left"
                    >
                      <MessageSquare
                        size={13}
                        className={`mt-0.5 shrink-0 ${isActive ? "text-accent" : "text-muted-foreground"}`}
                      />
                      <span className="min-w-0 flex-1">
                        <span className="block truncate text-xs font-medium text-foreground">
                          {t.title}
                        </span>
                        <span className="block truncate text-[11px] text-muted-foreground">
                          {formatThreadTime(t.updated_at_utc, ko)} · {t.message_count}
                          {ko ? "개 메시지" : " msgs"}
                        </span>
                      </span>
                    </button>
                    <button
                      type="button"
                      aria-label={ko ? "대화 삭제" : "Delete conversation"}
                      data-testid={`copilot-thread-delete-${t.thread_id}`}
                      onClick={() => void handleDeleteThread(t.thread_id)}
                      className="flex h-6 w-6 shrink-0 items-center justify-center rounded-md text-muted-foreground opacity-70 transition-colors hover:bg-surface hover:text-danger-text hover:opacity-100"
                    >
                      <Trash2 size={12} />
                    </button>
                  </div>
                );
              })}
            </div>
          )}
        </div>
      )}

      {/* Conversation body or balanced centered empty state */}
      <div className="flex flex-1 flex-col overflow-y-auto px-4 py-5">
        {loadingThread && messages.length === 0 ? (
          <div className="my-auto space-y-2.5 px-2">
            <div className="h-3 w-1/3 animate-pulse rounded bg-surface-elevated" />
            <div className="h-16 w-full animate-pulse rounded-2xl bg-canvas" />
            <div className="h-24 w-full animate-pulse rounded-2xl bg-canvas" />
          </div>
        ) : messages.length === 0 ? (
          <div className="my-auto space-y-6">
            <div className="space-y-2 text-center">
              <div className="mx-auto flex h-11 w-11 items-center justify-center rounded-2xl border border-border-strong bg-canvas text-accent shadow-sm">
                <Sparkles size={20} />
              </div>
              <h2 className="text-base font-semibold tracking-tight text-foreground">
                {ko ? "무엇을 함께 만들어 볼까요?" : "What would you like to build?"}
              </h2>
              <p className="mx-auto max-w-xs text-xs leading-relaxed text-muted-foreground">
                {ko
                  ? "대화하면 상황에 맞는 입력·미리보기 카드를 바로 띄워 드려요. 최종 적용과 주문은 항상 직접 확인합니다."
                  : "Describe what you want and review interactive cards before applying or placing any order."}
              </p>
            </div>

            <div className="space-y-2">
              {starterCards.map((card) => (
                <button
                  key={card.title}
                  type="button"
                  onClick={() => void sendMessage(card.prompt)}
                  className="group flex w-full items-center gap-3 rounded-xl border border-border bg-canvas/70 px-3.5 py-3 text-left transition-colors hover:border-accent/60 hover:bg-surface-elevated"
                >
                  <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-border bg-surface">
                    {card.icon}
                  </span>
                  <span className="min-w-0 flex-1">
                    <span className="block text-xs font-semibold text-foreground">
                      {card.title}
                    </span>
                    <span className="block truncate text-xs text-muted-foreground">
                      {card.prompt}
                    </span>
                  </span>
                  <ArrowRight
                    size={14}
                    className="shrink-0 text-muted-foreground transition-transform group-hover:translate-x-0.5 group-hover:text-foreground"
                  />
                </button>
              ))}
            </div>
          </div>
        ) : (
          <div className="space-y-5">
            {messages.map((msg, msgIdx) => {
              const isLastMsg = msgIdx === messages.length - 1;
              const isStaleTurn =
                Boolean(msg.baseWorkflowKey) &&
                Boolean(context.activeWorkflowKey) &&
                msg.baseWorkflowKey !== context.activeWorkflowKey;
              const shortModel = msg.modelUsed ? msg.modelUsed.split("/").pop() : null;
              return (
                <div key={msg.id} className="space-y-2.5">
                  {msg.role === "user" ? (
                    <div className="flex justify-end">
                      <div className="max-w-[85%] whitespace-pre-wrap rounded-2xl rounded-br-sm border border-accent/35 bg-accent/15 px-3.5 py-2.5 text-[13.5px] leading-relaxed text-foreground">
                        {msg.text}
                      </div>
                    </div>
                  ) : (
                    <div className="space-y-2.5">
                      {/* Assistant header row: identity + model badge + copy */}
                      <div className="flex items-center justify-between gap-2">
                        <div className="flex min-w-0 items-center gap-2">
                          <span className="flex h-6 w-6 shrink-0 items-center justify-center rounded-lg bg-accent/15 text-accent">
                            <Sparkles size={13} />
                          </span>
                          <span className="text-xs font-semibold text-foreground">
                            SignalLoom AI
                          </span>
                          {!msg.stopped && (
                            <span className="truncate rounded-full border border-border bg-canvas px-2 py-0.5 font-mono text-[10.5px] text-muted-foreground">
                              {shortModel ?? (ko ? "규칙 엔진" : "Rule engine")}
                            </span>
                          )}
                        </div>
                        <button
                          type="button"
                          aria-label={ko ? "답변 복사" : "Copy answer"}
                          onClick={() => void copyAssistantMessage(msg.id, msg.text)}
                          className="inline-flex items-center gap-1 rounded-md px-1.5 py-1 text-[11px] text-muted-foreground transition-colors hover:bg-surface-elevated hover:text-foreground"
                        >
                          {copiedMsgId === msg.id ? (
                            <>
                              <Check size={12} className="text-accent" />
                              <span>{ko ? "복사됨" : "Copied"}</span>
                            </>
                          ) : (
                            <Copy size={12} />
                          )}
                        </button>
                      </div>

                      {/* Collapsible live tool-calling audit trace */}
                      {msg.toolCalls && msg.toolCalls.length > 0 && (
                        <ToolCallTraceBar traces={msg.toolCalls} ko={ko} />
                      )}

                      {/* Structured Markdown answer card */}
                      <div className="rounded-2xl rounded-tl-sm border border-border bg-canvas/85 px-4 py-3.5 shadow-xs">
                        <CopilotMarkdown content={msg.text} />
                      </div>

                      {/* Interactive A2UI surface cards */}
                      {msg.surfaceIds.map((sid) => {
                        const surf = surfaces[sid];
                        if (!surf) {
                          return (
                            <div
                              key={sid}
                              className="inline-flex items-center gap-1.5 rounded-full border border-border bg-canvas px-2.5 py-1 text-xs text-muted-foreground"
                            >
                              {ko ? "✓ 처리 완료된 카드" : "✓ Completed card"}
                            </div>
                          );
                        }
                        return (
                          <A2UISurfaceRenderer
                            key={sid}
                            surface={surf}
                            busy={busy}
                            stale={isStaleTurn || Boolean(msg.proposalExpired)}
                            onUpdateDataModel={handleUpdateDataModel}
                            onDispatchAction={(sId, cId, act, ctx) =>
                              void handleDispatchAction(sId, cId, act, ctx)
                            }
                            onFillOrderDraft={
                              msg.orderDraft
                                ? () => {
                                    emitFillOrderDraft(msg.orderDraft!);
                                    setMessages((prev) => [
                                      ...prev,
                                      {
                                        id: `filled-${Date.now()}`,
                                        role: "assistant",
                                        text: ko
                                          ? "### 수동 주문 폼에 값을 채웠어요\n\n- **가격 · 수량**을 다시 확인한 뒤 주문 버튼을 눌러 주세요."
                                          : "### Populated the manual order form\n\n- Review **price & quantity** before submitting.",
                                        surfaceIds: [],
                                      },
                                    ]);
                                  }
                                : undefined
                            }
                          />
                        );
                      })}

                      {/* Clickable follow-up suggestion chips on the latest assistant message */}
                      {isLastMsg && !busy && msg.suggestions && msg.suggestions.length > 0 && (
                        <div
                          className="flex flex-wrap gap-1.5 pt-0.5"
                          data-testid="copilot-followups"
                        >
                          {msg.suggestions.map((suggestion) => (
                            <button
                              key={suggestion}
                              type="button"
                              onClick={() => void sendMessage(suggestion)}
                              className="inline-flex items-center gap-1 rounded-full border border-border bg-surface-elevated/70 px-3 py-1.5 text-xs text-foreground transition-colors hover:border-accent/60 hover:bg-surface-elevated"
                            >
                              <ArrowRight size={11} className="shrink-0 text-accent" />
                              <span className="truncate max-w-[320px]">{suggestion}</span>
                            </button>
                          ))}
                        </div>
                      )}
                    </div>
                  )}
                </div>
              );
            })}

            {busy && (
              <div className="space-y-2">
                <div className="flex items-center gap-2">
                  <span className="flex h-6 w-6 shrink-0 items-center justify-center rounded-lg bg-accent/15 text-accent">
                    <Sparkles size={13} className="animate-pulse" />
                  </span>
                  <span className="text-xs font-medium text-muted-foreground">
                    {ko ? "답변 및 카드 구성 중…" : "Composing answer & cards…"}
                    {turnRunning && waitedSeconds >= 3 && (
                      <span className="sl-tabular">
                        {ko ? ` ${waitedSeconds}초` : ` ${waitedSeconds}s`}
                      </span>
                    )}
                  </span>
                </div>
                <div className="space-y-2 rounded-2xl rounded-tl-sm border border-border bg-canvas/70 px-4 py-3.5">
                  <div className="h-3 w-3/5 animate-pulse rounded bg-surface-elevated" />
                  <div className="h-3 w-4/5 animate-pulse rounded bg-surface-elevated" />
                  <div className="h-3 w-2/5 animate-pulse rounded bg-surface-elevated" />
                </div>
              </div>
            )}

            {error && (
              <Alert role="alert" tone="error">
                {error}
              </Alert>
            )}
            <div ref={endRef} />
          </div>
        )}
      </div>

      {/* Unified modern composer card */}
      <div className="border-t border-border p-3">
        <div className="rounded-2xl border border-border-strong bg-canvas p-2.5 transition-colors focus-within:border-accent">
          <textarea
            rows={2}
            data-testid="copilot-input"
            value={input}
            disabled={busy}
            placeholder={
              ko
                ? "전략 만들기, 노드 수정·삭제, 종목 시세·주문 준비를 물어보세요..."
                : "Ask to create a strategy, edit/delete nodes, or prepare an order..."
            }
            onChange={(e) => {
              setInput(e.target.value);
              writeCopilotPref("draftInput", e.target.value);
            }}
            onKeyDown={handleKeyDown}
            className="w-full resize-none bg-transparent px-1 text-sm text-foreground placeholder:text-muted-foreground focus:outline-none disabled:opacity-50"
          />

          <div className="mt-1.5 flex items-center justify-between gap-2 border-t border-border/60 pt-2">
            <div className="flex min-w-0 flex-1 items-center gap-1">
              <div className="flex min-w-0 max-w-[260px] items-center gap-1.5 rounded-full border border-border bg-surface px-2.5 py-1">
                <Cpu size={12} className="shrink-0 text-accent" aria-hidden="true" />
                <select
                  aria-label={ko ? "AI 모델 선택" : "Select AI model"}
                  data-testid="copilot-model-select"
                  value={selectedModel}
                  disabled={busy || loadingModels}
                  onChange={(e) => {
                    setSelectedModel(e.target.value);
                    writeCopilotPref("selectedModel", e.target.value);
                  }}
                  className="min-w-0 flex-1 truncate bg-transparent text-xs font-medium text-foreground focus:outline-none disabled:opacity-60"
                >
                  {loadingModels && !llmModels ? (
                    <option value="">{ko ? "모델 불러오는 중…" : "Loading models…"}</option>
                  ) : llmModels?.configured && llmModels.models.length > 0 ? (
                    <>
                      <option value="">
                        {ko
                          ? `기본 · ${(llmModels.default_model || llmModels.models[0] || "").split("/").pop()}`
                          : `Default · ${(llmModels.default_model || llmModels.models[0] || "").split("/").pop()}`}
                      </option>
                      {groupedModels.map((g) => (
                        <optgroup key={g.group} label={g.group}>
                          {g.items.map((item) => (
                            <option key={item.value} value={item.value}>
                              {item.label}
                            </option>
                          ))}
                        </optgroup>
                      ))}
                    </>
                  ) : (
                    <option value="">
                      {ko ? "규칙 모드 (AI 설정에서 모델 연결)" : "Rule mode (connect in AI Settings)"}
                    </option>
                  )}
                </select>
              </div>
              <button
                type="button"
                aria-label={ko ? "모델 목록 새로고침" : "Refresh models"}
                disabled={loadingModels}
                onClick={() => void loadModels(true)}
                className="flex h-6 w-6 shrink-0 items-center justify-center rounded-full text-muted-foreground transition-colors hover:bg-surface-elevated hover:text-foreground disabled:opacity-40"
              >
                <RefreshCw size={12} className={loadingModels ? "animate-spin" : ""} />
              </button>
            </div>

            {turnRunning ? (
              <button
                type="button"
                aria-label={ko ? "답변 중지" : "Stop answering"}
                title={ko ? "답변 중지" : "Stop answering"}
                data-testid="copilot-stop-btn"
                onClick={() => turnRef.current?.abort()}
                className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-accent text-accent-foreground transition-opacity hover:opacity-90"
              >
                <Square size={12} fill="currentColor" />
              </button>
            ) : (
              <button
                type="button"
                aria-label={ko ? "보내기" : "Send"}
                data-testid="copilot-send-btn"
                disabled={busy || !input.trim()}
                onClick={() => void sendMessage()}
                className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-accent text-accent-foreground transition-opacity hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-35"
              >
                <ArrowUp size={16} />
              </button>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
