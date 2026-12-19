"use client";

import { Badge } from "@astryxdesign/core/Badge";
import { Button } from "@astryxdesign/core/Button";
import { HStack } from "@astryxdesign/core/HStack";
import {
  ArrowRight,
  ArrowUp,
  Check,
  Copy,
  Cpu,
  RefreshCw,
  RotateCcw,
  ShieldAlert,
  ShoppingCart,
  Sparkles,
  Trash2,
  Wand2,
  Workflow,
  X,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState, type KeyboardEvent } from "react";

import { A2UISurfaceRenderer } from "@/components/copilot/A2UISurfaceRenderer";
import { CopilotMarkdown } from "@/components/copilot/CopilotMarkdown";
import {
  emitApplyGraph,
  emitFillOrderDraft,
  emitWorkflowDeleted,
  type CopilotPageContext,
} from "@/components/copilot/copilot-events";
import { AI_PROVIDERS_CHANGED_EVENT } from "@/components/settings/AIProvidersPanel";
import { Alert } from "@/components/ui";
import { useI18n } from "@/design-system/i18n";
import {
  applyA2UIEnvelopes,
  type A2UISurfaceState,
  type OrderDraftPayload,
} from "@/lib/a2ui-schemas";
import { ApiRequestError, type SignalLoomApiClient } from "@/lib/api";
import type { LlmModelsResponse, WorkflowGraph } from "@/lib/workflow-schemas";

interface ChatEntry {
  id: string;
  role: "user" | "assistant";
  text: string;
  surfaceIds: string[];
  suggestions?: string[];
  modelUsed?: string | null;
  baseWorkflowKey?: string;
  orderDraft?: OrderDraftPayload | null;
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
  const [input, setInput] = useState(initialPrompt ?? "");
  const [messages, setMessages] = useState<ChatEntry[]>([]);
  const [surfaces, setSurfaces] = useState<Record<string, A2UISurfaceState>>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [llmModels, setLlmModels] = useState<LlmModelsResponse | null>(null);
  const [selectedModel, setSelectedModel] = useState<string>("");
  const [loadingModels, setLoadingModels] = useState(true);
  const [copiedMsgId, setCopiedMsgId] = useState<string | null>(null);
  const endRef = useRef<HTMLDivElement | null>(null);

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
    setError(null);
    const userMsg: ChatEntry = {
      id: `u-${Date.now()}`,
      role: "user",
      text,
      surfaceIds: [],
    };
    setMessages((prev) => [...prev, userMsg]);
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
        history: recentHistory,
        active_workflow: context.activeWorkflow ?? null,
        selected_node_id: context.selectedNodeId ?? null,
        active_symbol: context.activeSymbol ?? null,
      });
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
          modelUsed: res.model_used ?? null,
          baseWorkflowKey: context.activeWorkflowKey,
          orderDraft: res.order_draft ?? null,
        },
      ]);
    } catch (err) {
      setError(err instanceof ApiRequestError ? err.message : String(err));
    } finally {
      setBusy(false);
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
        active_workflow: context.activeWorkflow ?? null,
      });
      setSurfaces((prev) => applyA2UIEnvelopes(prev, res.surfaces));
      if (res.applied_graph) {
        if (onApplyGraphDirect) onApplyGraphDirect(res.applied_graph);
        else emitApplyGraph(res.applied_graph);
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
          text: res.reply_text,
          surfaceIds: [],
        },
      ]);
    } catch (err) {
      setError(err instanceof ApiRequestError ? err.message : String(err));
    } finally {
      setBusy(false);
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
          {messages.length > 0 && (
            <Button
              type="button"
              size="sm"
              variant="ghost"
              isIconOnly
              icon={<RotateCcw size={14} />}
              label={ko ? "새 대화" : "New chat"}
              onClick={() => {
                setMessages([]);
                setSurfaces({});
                setError(null);
              }}
            />
          )}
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

      {/* Conversation body or balanced centered empty state */}
      <div className="flex flex-1 flex-col overflow-y-auto px-4 py-5">
        {messages.length === 0 ? (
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
                          <span className="truncate rounded-full border border-border bg-canvas px-2 py-0.5 font-mono text-[10.5px] text-muted-foreground">
                            {shortModel ?? (ko ? "규칙 엔진" : "Rule engine")}
                          </span>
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
                            stale={isStaleTurn}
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
            onChange={(e) => setInput(e.target.value)}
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
                  onChange={(e) => setSelectedModel(e.target.value)}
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
          </div>
        </div>
      </div>
    </div>
  );
}
