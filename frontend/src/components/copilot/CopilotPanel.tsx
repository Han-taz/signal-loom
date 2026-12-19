"use client";

import { Badge } from "@astryxdesign/core/Badge";
import { Button } from "@astryxdesign/core/Button";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { Text } from "@astryxdesign/core/Text";
import { VStack } from "@astryxdesign/core/VStack";
import { Cpu, Loader2, RefreshCw, Send, Sparkles, X } from "lucide-react";
import { useCallback, useEffect, useRef, useState, type KeyboardEvent } from "react";

import { A2UISurfaceRenderer } from "@/components/copilot/A2UISurfaceRenderer";
import {
  emitApplyGraph,
  emitFillOrderDraft,
  emitWorkflowDeleted,
  type CopilotPageContext,
} from "@/components/copilot/copilot-events";
import { AI_PROVIDERS_CHANGED_EVENT } from "@/components/settings/AIProvidersPanel";
import { Alert, Input, Select } from "@/components/ui";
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
  baseWorkflowKey?: string;
  orderDraft?: OrderDraftPayload | null;
}

interface CopilotPanelProps {
  client: SignalLoomApiClient;
  context: CopilotPageContext;
  initialPrompt?: string;
  onClose?: () => void;
  onApplyGraphDirect?: (graph: WorkflowGraph) => void;
  onWorkflowDeletedDirect?: (workflowId: string) => void;
  title?: string;
}

export function CopilotPanel({
  client,
  context,
  initialPrompt,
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
  const [loadingModels, setLoadingModels] = useState(false);
  const endRef = useRef<HTMLDivElement | null>(null);

  const loadModels = useCallback(
    async (refresh = false) => {
      setLoadingModels(true);
      try {
        const res = await client.listLlmModels(refresh);
        setLlmModels(res);
      } catch {
        // Fail-soft: rule-based fallback remains available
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

  const starterPrompts =
    context.page === "/studio" && context.activeWorkflow
      ? ko
        ? [
            "여기에 RSI 35 이하 조건 추가하고 손절 -5% 가드 붙여줘",
            "비중을 15%로 바꿔줘",
            "지금 이 전략 쉽게 설명해줘",
            "이 전략 삭제해줘",
          ]
        : [
            "Add RSI <= 35 condition and -5% stop loss guard",
            "Change allocation to 15%",
            "Explain this workflow simply",
            "Delete this workflow",
          ]
      : ko
        ? [
            "엔비디아 200만원어치 RSI 과매도 전략 만들어줘",
            "삼성전자 지금 얼마야? 100만원 안에서 지정가로 살 준비해줘",
            "내 전략 왜 자꾸 거절돼?",
          ]
        : [
            "Build an NVDA RSI oversold strategy",
            "Check Samsung quote and prepare a limit buy within 1M KRW",
            "Why was my order rejected?",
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
      const res = await client.sendCopilotTurn({
        message: text,
        page: context.page,
        locale,
        model: selectedModel || null,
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

  function handleKeyDown(e: KeyboardEvent<HTMLInputElement>) {
    if (e.nativeEvent.isComposing) return;
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      void sendMessage();
    }
  }

  return (
    <div
      className="flex h-full flex-col rounded-xl border border-border-strong bg-surface"
      data-testid="a2ui-copilot-panel"
    >
      <div className="border-b border-border px-4 py-3">
        <HStack justify="between" align="center" gap={2}>
          <HStack gap={2} align="center">
            <Sparkles size={16} className="text-accent" />
            <Heading level={4}>
              {title ?? (ko ? "AI 도우미 (A2UI)" : "AI Copilot (A2UI)")}
            </Heading>
          </HStack>
          {onClose && (
            <Button
              type="button"
              size="sm"
              variant="secondary"
              isIconOnly
              icon={<X size={15} />}
              label={ko ? "닫기" : "Close"}
              data-testid="close-copilot-btn"
              onClick={onClose}
            />
          )}
        </HStack>
        <HStack gap={1.5} wrap="wrap" className="mt-2">
          <Badge variant="info" label={context.page === "/studio" ? (ko ? "스튜디오" : "Studio") : context.page === "/gurus" ? (ko ? "유명인" : "Gurus") : ko ? "홈" : "Home"} />
          {context.activeWorkflow && (
            <Badge variant="neutral" label={context.activeWorkflow.name} />
          )}
          {context.selectedNodeId && (
            <Badge variant="neutral" label={`${ko ? "선택 노드" : "Node"}: ${context.selectedNodeId}`} />
          )}
        </HStack>
      </div>

      <div className="flex-1 space-y-3 overflow-y-auto p-4">
        {messages.length === 0 && (
          <VStack gap={3}>
            <Text size="sm" color="secondary">
              {ko
                ? "말로 시작하고, 카드로 확인한 뒤 직접 결정하세요. 전략 초안·노드 수정·삭제·주문서 준비까지 안전하게 도와드려요."
                : "Start with words, review interactive cards, and decide yourself. Draft strategies, edit/delete Expert nodes, or prepare orders safely."}
            </Text>
            <div className="flex flex-wrap gap-1.5">
              {starterPrompts.map((chip) => (
                <button
                  key={chip}
                  type="button"
                  onClick={() => void sendMessage(chip)}
                  className="rounded-lg border border-border-strong bg-canvas px-2.5 py-1.5 text-left text-xs text-foreground transition-colors hover:bg-surface-elevated"
                >
                  {chip}
                </button>
              ))}
            </div>
          </VStack>
        )}

        {messages.map((msg) => {
          const isStaleTurn =
            Boolean(msg.baseWorkflowKey) &&
            Boolean(context.activeWorkflowKey) &&
            msg.baseWorkflowKey !== context.activeWorkflowKey;
          return (
            <div key={msg.id} className="space-y-2">
              <div
                className={
                  msg.role === "user"
                    ? "ml-8 rounded-lg border border-accent/40 bg-accent/10 px-3 py-2 text-sm text-foreground"
                    : "mr-4 rounded-lg border border-border bg-canvas px-3 py-2 text-sm text-foreground"
                }
              >
                {msg.text}
              </div>

              {msg.surfaceIds.map((sid) => {
                const surf = surfaces[sid];
                if (!surf) {
                  return (
                    <div
                      key={sid}
                      className="rounded-md border border-border bg-canvas px-2.5 py-1 text-xs text-muted-foreground"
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
                                  ? "수동 주문 폼에 값을 채웠어요. 직접 가격·수량을 확인한 뒤 주문 버튼을 눌러 주세요."
                                  : "Populated the manual order form. Review price & quantity before submitting.",
                                surfaceIds: [],
                              },
                            ]);
                          }
                        : undefined
                    }
                  />
                );
              })}
            </div>
          );
        })}

        {busy && (
          <HStack gap={2} align="center" className="text-xs text-muted-foreground">
            <Loader2 size={14} className="animate-spin" />
            <span>{ko ? "안전 검증 및 A2UI 카드 생성 중…" : "Validating and building A2UI card…"}</span>
          </HStack>
        )}

        {error && (
          <Alert role="alert" tone="error">
            {error}
          </Alert>
        )}
        <div ref={endRef} />
      </div>

      <div className="space-y-2 border-t border-border p-3">
        <HStack gap={1.5} align="center">
          <Cpu size={14} className="shrink-0 text-muted-foreground" aria-hidden="true" />
          <Select
            aria-label={ko ? "AI 모델 선택" : "Select AI model"}
            data-testid="copilot-model-select"
            value={selectedModel}
            disabled={busy || loadingModels}
            onChange={(e) => setSelectedModel(e.target.value)}
            className="h-8 text-xs"
          >
            {llmModels?.configured && llmModels.models.length > 0 ? (
              <>
                <option value="">
                  {ko
                    ? `기본 모델 (${llmModels.default_model || llmModels.models[0]})`
                    : `Default (${llmModels.default_model || llmModels.models[0]})`}
                </option>
                {llmModels.models.map((m) => (
                  <option key={m} value={m}>
                    {m}
                  </option>
                ))}
              </>
            ) : (
              <option value="">
                {ko
                  ? "연결된 AI 모델 없음 (규칙 모드 · 상단 AI 설정에서 연결)"
                  : "No AI model connected (Rule mode · connect in AI Settings)"}
              </option>
            )}
          </Select>
          <Button
            type="button"
            size="sm"
            variant="secondary"
            isIconOnly
            icon={<RefreshCw size={13} className={loadingModels ? "animate-spin" : ""} />}
            isDisabled={loadingModels}
            label={ko ? "모델 목록 새로고침" : "Refresh models"}
            onClick={() => void loadModels(true)}
          />
        </HStack>
        <HStack gap={2} align="center">
          <Input
            data-testid="copilot-input"
            value={input}
            disabled={busy}
            placeholder={
              ko
                ? "예: RSI 35 조건 추가해줘 / 삼성전자 100만원 주문 준비..."
                : "e.g. Add RSI <= 35 guard / Prepare Samsung order..."
            }
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={handleKeyDown}
          />
          <Button
            type="button"
            size="sm"
            variant="primary"
            isIconOnly
            icon={<Send size={15} />}
            isDisabled={busy || !input.trim()}
            data-testid="copilot-send-btn"
            label={ko ? "보내기" : "Send"}
            onClick={() => void sendMessage()}
          />
        </HStack>
      </div>
    </div>
  );
}
