"use client";

import { ArrowUp, BookOpen, History, Newspaper, Square, SquarePen, Trash2, X } from "lucide-react";
import { usePathname, useRouter } from "next/navigation";
import { useCallback, useEffect, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import { z } from "zod";

import { AgentAnswer } from "@/components/agent/AgentAnswer";
import { AlertsPanel } from "@/components/agent/AlertsPanel";
import { StepList } from "@/components/agent/AnswerParts";
import { GlossaryPanel } from "@/components/agent/GlossaryPanel";
import { SearchSetup } from "@/components/agent/SearchSetup";
import { useAgentChat, type AnswerMessage, type ChatFailure } from "@/components/agent/use-agent-chat";
import type { Alerts } from "@/components/agent/use-alerts";
import { useSymbolName } from "@/components/frame/symbol-name";
import { useTrading } from "@/components/frame/trading";
import { useWorkbench } from "@/components/frame/workbench";
import { AI_PROVIDERS_CHANGED_EVENT } from "@/components/settings/AIProvidersPanel";
import { mayLeave } from "@/components/strategy/use-workflow-document";
import { Button, ConfirmDialog, EmptyState, LoadingState, ResourceView } from "@/components/ui";
import { useCopy, useI18n } from "@/design-system/i18n";
import type { CopilotThreadSummary } from "@/lib/a2ui-schemas";
import { getSearchStatus } from "@/lib/agent-api";
import type { AgentSelection } from "@/lib/agent-schemas";
import { applyProposal, clearProposalPreview, getOpenStrategy, openStrategyDraft, useOpenStrategy } from "@/lib/strategy-editor-bridge";
import { symbolKey } from "@/lib/symbols";
import { resourceData, usePolledResource } from "@/lib/trading/resource";
import { readPref, writePref } from "@/lib/viewer-prefs";
import type { LlmModelsResponse } from "@/lib/workflow-schemas";
import { describeFailure } from "@/lib/plain-error";

type View = "chat" | "alerts" | "history" | "search" | "glossary";
const PAGES = ["/chart", "/strategies", "/discover", "/settings"] as const;
const MESSAGE_LIMIT = 2000;

const pageOf = (pathname: string) => PAGES.find((page) => pathname.startsWith(page)) ?? "/";

/** What a question is about when the user did not choose: the block, then the strategy, then the stock on the chart. */
function useSelection(): { selection: AgentSelection | null; dismiss: () => void } {
  const { symbol, agentRequest } = useWorkbench();
  const { locale } = useI18n();
  const t = useCopy();
  const page = pageOf(usePathname());
  const open = useOpenStrategy();
  const symbolName = useSymbolName(symbol);
  const [dismissed, setDismissed] = useState<string | null>(null);

  const key = symbolKey(symbol);
  const asked = agentRequest.request.selection;
  const nearest: AgentSelection | null = open?.selection
    ? { kind: "condition", id: open.selection.nodeId, label: `${open.name} · ${locale === "ko" ? open.selection.label.ko : open.selection.label.en}` }
    : open ? { kind: "strategy", id: open.workflowId, label: open.name || t("이름 없는 전략", "Untitled strategy") }
      : page === "/chart" ? { kind: "symbol", id: key, label: symbolName ? `${symbolName} ${symbol.ticker}` : key } : null;
  // Closing the chip of a request leaves none, because the next best guess was not asked for.
  const shown = asked ?? nearest;
  const name = asked ? `ask:${agentRequest.revision}` : `${nearest?.kind}:${nearest?.id}`;
  const selection = shown && dismissed !== name ? { ...shown, id: shown.id.slice(0, 64), label: shown.label.slice(0, 200) } : null;
  return { selection, dismiss: () => setDismissed(name) };
}

/** 대화 and 감시. The agent reads, proposes and watches. It cannot order, enable a strategy or loosen a limit. */
export function AgentPane({ alerts }: { alerts: Alerts }) {
  const { client } = useTrading();
  const { symbol, agentRequest } = useWorkbench();
  const page = pageOf(usePathname());
  const router = useRouter();
  const { locale } = useI18n();
  const t = useCopy();
  const { selection, dismiss } = useSelection();

  const [view, setView] = useState<View>("chat");
  const [model, setModel] = useState("");
  const [input, setInput] = useState("");
  useEffect(() => {
    setModel(readPref("agent.model", z.string()) ?? "");
    setInput((current) => current || (readPref("agent.draft", z.string()) ?? ""));
  }, []);
  const type = useCallback((text: string) => {
    setInput(text);
    writePref("agent.draft", text);
  }, []);

  const chat = useAgentChat(client, model);
  const { messages, turn } = chat;
  const loadSearch = useCallback((signal: AbortSignal) => getSearchStatus(client, signal), [client]);
  const search = usePolledResource(loadSearch, 0);
  const searchStatus = resourceData(search.resource);
  const [actionState, setActionState] = useState<{ busy: boolean; failure: string | null }>({ busy: false, failure: null });

  const field = useRef<HTMLTextAreaElement>(null);
  /** The last suggestion taken. Another one replaces it unless it was edited. */
  const suggested = useRef("");
  const handled = useRef(0);
  useEffect(() => {
    if (handled.current === agentRequest.revision) return;
    handled.current = agentRequest.revision;
    setView("chat");
    const { prompt } = agentRequest.request;
    if (prompt) setInput((current) => (current.trim() && current !== prompt ? `${current.trim()}\n${prompt}` : prompt));
    field.current?.focus();
  }, [agentRequest]);

  const end = useRef<HTMLDivElement>(null);
  const stepCount = turn?.steps.length ?? 0;
  useEffect(() => { end.current?.scrollIntoView?.({ block: "end" }); }, [messages.length, stepCount, view]);

  function ask(text: string) {
    if (!text.trim() || turn) return;
    const open = getOpenStrategy();
    setView("chat");
    void chat.ask(text.slice(0, MESSAGE_LIMIT), {
      page, locale, selection,
      active_symbol: selection?.kind === "symbol" || (selection && page === "/chart") ? symbolKey(symbol) : null,
      active_workflow: open?.graph ?? null,
      selected_node_id: open?.selection?.nodeId ?? null,
      canvas: open?.graph ? { workflowId: open.workflowId, key: open.key } : null,
    });
  }
  /**
   * Puts a suggestion into the field. Sending can create or delete an alert at once, so a press on
   * a ready-made text must never send it: only the send button and Enter in the field do.
   */
  function suggest(text: string) {
    const draft = input.trim();
    type(draft && draft !== suggested.current ? `${draft}\n${text}` : text);
    suggested.current = text;
    setView("chat");
    field.current?.focus();
  }
  function send() {
    if (!input.trim() || turn) return;
    ask(input);
    type("");
    // The button that was pressed is disabled now, and Escape has to reach the pane.
    field.current?.focus();
  }

  /** Buttons on the server's own cards: a new strategy, or the short form that makes one. */
  async function act(message: AnswerMessage, surfaceId: string, componentId: string, name: string, context: Record<string, unknown>) {
    setActionState({ busy: true, failure: null });
    try {
      const open = getOpenStrategy();
      const answer = await client.sendCopilotAction({
        action: { version: "1.0", name, surfaceId, sourceComponentId: componentId, timestamp: new Date().toISOString(), context },
        locale, thread_id: chat.threadId, active_workflow: null,
      });
      const graph = answer.applied_graph;
      if (graph && open?.workflowId === graph.id) {
        const result = applyProposal({ id: `new:${surfaceId}`, graph, baseKey: open.key });
        if (!result.ok) throw new Error(locale === "ko" ? result.message.ko : result.message.en);
      } else if (graph && mayLeave()) {
        openStrategyDraft(graph);
        router.push("/strategies/new");
      }
      chat.dropSurface(message.id, surfaceId, answer.reply_text);
      setActionState({ busy: false, failure: null });
    } catch (error) {
      const detail = describeFailure(error);
      setActionState({ busy: false, failure: detail });
    }
  }

  function onKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.nativeEvent.isComposing) return;
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      // A key still held down from the suggestion that moved the focus here is no decision to send.
      if (!event.repeat) send();
    }
  }

  const activeCount = resourceData(alerts.resource)?.active_count;
  const lastProposal = messages.findLastIndex((message) => message.role === "assistant" && message.extras.change_set !== null);
  const lastAnswer = messages.findLastIndex(({ role }) => role === "assistant");
  const tab = (id: View, label: string, count?: number) => (
    <button type="button" role="tab" id={`agent-tab-${id}`} aria-selected={view === id} onClick={() => { setView(id); if (id === "alerts") alerts.markSeen(); }}
      className="h-6 rounded-sm px-2 text-xs font-medium whitespace-nowrap text-muted-foreground aria-selected:bg-segment aria-selected:text-foreground aria-selected:shadow-sm">
      {label}{count ? <span className="sl-tabular ml-1 font-normal">{count}</span> : null}
    </button>
  );
  const toggle = (id: "history" | "search" | "glossary") => setView((current) => (current === id ? "chat" : id));

  return (
    <div className="flex h-full min-h-0 flex-col" data-testid="agent-pane" onKeyDown={(event) => { if (event.key === "Escape" && turn) chat.stop(); }}>
      <div className="flex min-h-9 shrink-0 items-center gap-1 border-b border-border px-2 max-[759px]:py-1">
        <div role="tablist" aria-label={t("AI 화면", "AI views")} className="flex shrink-0 rounded-md bg-surface-elevated p-0.5">{tab("chat", t("대화", "Chat"))}{tab("alerts", t("감시", "Alerts"), activeCount)}</div>
        <ModelSelect value={model} disabled={turn !== null} onChange={(next) => { setModel(next); writePref("agent.model", next); }} />
        <Button size="sm" variant="ghost" className="w-7 shrink-0 px-0" aria-pressed={view === "history"} aria-label={t("저장된 대화", "Saved chats")} title={t("저장된 대화", "Saved chats")} onClick={() => toggle("history")}><History size={15} aria-hidden /></Button>
        <Button size="sm" variant="ghost" className="w-7 shrink-0 px-0" aria-label={t("새 대화", "New chat")} title={t("새 대화", "New chat")} onClick={() => {
          // Its card goes away with the chat, and with it the only way to end the preview from here.
          if (getOpenStrategy()?.previewId?.startsWith("chg-")) clearProposalPreview();
          chat.startNew(); setView("chat"); field.current?.focus();
        }}><SquarePen size={15} aria-hidden /></Button>
      </div>

      {view === "alerts" && <AlertsPanel alerts={alerts} />}
      {view === "history" && <ChatHistory current={chat.threadId} onOpen={(id) => { void chat.open(id); setView("chat"); }} onDeleted={(id) => { if (id === chat.threadId) chat.startNew(); }} />}
      {view === "search" && (
        <div className="min-h-0 flex-1 overflow-y-auto">
          <PanelTitle title={t("뉴스 검색", "News search")} onClose={() => setView("chat")} />
          <SearchSetup resource={search.resource} onChanged={search.refresh} />
        </div>
      )}
      {view === "glossary" && (
        <div className="min-h-0 flex-1 overflow-y-auto">
          <PanelTitle title={t("용어사전", "Glossary")} onClose={() => setView("chat")} />
          <GlossaryPanel onUse={suggest} />
        </div>
      )}
      {view === "chat" && (
        <div className="min-h-0 flex-1 overflow-y-auto px-3 py-3" data-testid="agent-transcript">
          {alerts.fired.length > 0 && (
            <button type="button" onClick={() => { setView("alerts"); alerts.markSeen(); }} className="mb-3 w-full rounded-md border border-border-strong px-2.5 py-1.5 text-left text-xs font-medium">
              {t(`감시 ${alerts.fired.length}건이 울렸습니다. 보기`, `${alerts.fired.length} alerts fired. Show`)}
            </button>
          )}
          {chat.loading && messages.length === 0 ? <LoadingState title={t("지난 대화를 불러오는 중", "Loading your last chat")} />
            : messages.length === 0 && !turn ? <Starters selection={selection} search={searchStatus?.connected ?? null} onAsk={suggest} onSearch={() => setView("search")} />
              : (
                <div className="space-y-4">
                  {messages.map((message, index) => message.role === "user" ? (
                    <div key={message.id} className="ml-8 rounded-md bg-surface-muted px-2.5 py-1.5 text-[13px] break-words whitespace-pre-wrap">
                      {message.about && <p className="mb-0.5 truncate text-xs text-muted-foreground">{message.about}</p>}{message.text}
                    </div>
                  ) : message.role === "stopped" ? (
                    <div key={message.id} role="status" className="space-y-1.5 text-xs text-muted-foreground">
                      <p>{message.outcome === "nothing_done" ? t("답변을 중지했습니다. 바뀐 것은 없습니다.", "Stopped. Nothing was changed.")
                        : message.outcome === "unknown" ? t("답변을 중지했습니다. 이미 끝난 일이 있는지는 서버에서 확인하지 못했습니다.", "Stopped. The server could not say whether something had already finished.")
                          : t("답변을 중지했습니다.", "Stopped.")}</p>
                      {!turn && index === messages.length - 1 && <Button size="sm" variant="outline" onClick={() => suggest(message.question)}>{t("질문을 입력칸에 다시 넣기", "Put the question back")}</Button>}
                    </div>
                  ) : (
                    <AgentAnswer key={message.id} message={message} last={index === lastAnswer && index === messages.length - 1} replaced={index < lastProposal} busy={turn !== null || actionState.busy} onAsk={suggest}
                      onAlertsChanged={() => void alerts.refresh()} onShowAlerts={() => { setView("alerts"); alerts.markSeen(); void alerts.refresh(); }}
                      onSurface={(surface) => chat.editSurface(message.id, surface)}
                      onAction={(surfaceId, componentId, name, context) => void act(message, surfaceId, componentId, name, context)} />
                  ))}
                  {turn && turn.steps.length > 0 && <StepList steps={turn.steps.map(({ step, label_ko, label_en, state, summary }) => ({ key: step, ko: label_ko, en: label_en, state, summary }))} />}
                </div>
              )}
          {(chat.failure || actionState.failure) && (
            <div role="alert" className="mt-3 rounded-md border border-warning-border bg-warning-surface p-2.5 text-xs text-warning-text">
              {chat.failure ? <FailureText failure={chat.failure} /> : actionState.failure}
            </div>
          )}
          <div ref={end} />
        </div>
      )}

      {turn && <RunningBar startedAt={turn.startedAt} steps={stepCount} onStop={chat.stop} />}
      {(view === "chat" || view === "search" || view === "glossary") && (
        <div className="shrink-0 space-y-1.5 border-t border-border p-2">
          {selection && (
            <span className="flex h-6 w-fit max-w-full items-center gap-1 rounded-sm bg-surface-muted pl-2 text-xs" data-testid="agent-selection">
              <span className="shrink-0 text-muted-foreground">{KIND_NAME[selection.kind][locale]}</span><span className="truncate font-medium">{selection.label}</span>
              <button type="button" aria-label={t("선택 빼기", "Remove selection")} onClick={dismiss} className="grid size-6 shrink-0 place-items-center text-muted-foreground hover:text-foreground"><X size={12} aria-hidden /></button>
            </span>
          )}
          <div className="flex items-end gap-1.5 rounded-md border border-border-strong bg-surface p-1.5 focus-within:ring-2 focus-within:ring-ring">
            <textarea ref={field} rows={2} value={input} maxLength={MESSAGE_LIMIT} aria-label={t("AI에게 보낼 말", "Message to the agent")}
              placeholder={t("뉴스, 감시, 전략 수정을 맡겨 보세요", "Ask for news, an alert or a strategy change")} onChange={({ target }) => type(target.value)} onKeyDown={onKeyDown}
              className="max-h-40 min-h-10 min-w-0 flex-1 resize-none [field-sizing:content] bg-transparent px-1 text-[13px] placeholder:text-muted-foreground focus:outline-none" />
            <Button className="w-8 shrink-0 px-0" disabled={turn !== null || !input.trim()} aria-label={t("보내기", "Send")} onClick={send}><ArrowUp size={16} aria-hidden /></Button>
          </div>
          <div className="flex flex-wrap items-center gap-x-2">
            <button type="button" aria-expanded={view === "search"} onClick={() => toggle("search")} className="flex h-6 items-center gap-1 rounded-sm px-1 text-xs text-muted-foreground hover:text-foreground">
              <Newspaper size={13} aria-hidden />
              {searchStatus === null ? t("뉴스 검색 상태 모름", "News search: unknown") : searchStatus.connected
                ? t(`뉴스 검색 켜짐 · ${searchStatus.providers.find(({ id }) => id === searchStatus.active_provider)?.label ?? ""}`, `News search on · ${searchStatus.active_provider ?? ""}`)
                : t("뉴스 검색 꺼짐. 연결하기", "News search off. Connect")}
            </button>
            <button type="button" aria-expanded={view === "glossary"} onClick={() => toggle("glossary")} className="flex h-6 items-center gap-1 rounded-sm px-1 text-xs text-muted-foreground hover:text-foreground">
              <BookOpen size={13} aria-hidden />{t("용어사전", "Glossary")}
            </button>
          </div>
        </div>
      )}
    </div>
  );
}

const KIND_NAME: Record<AgentSelection["kind"], { ko: string; en: string }> = {
  symbol: { ko: "종목", en: "Stock" }, condition: { ko: "블록", en: "Block" }, strategy: { ko: "전략", en: "Strategy" }, check: { ko: "검증", en: "Check" }, order: { ko: "주문", en: "Order" },
};

function FailureText({ failure }: { failure: ChatFailure }) {
  const t = useCopy();
  switch (failure.kind) {
    case "timeout": return t("AI 모델이 제시간에 답하지 않았습니다. 다시 보내거나 다른 모델을 고르세요.", "The AI model did not answer in time. Send it again or choose another model.");
    case "cut_off": return t("서버와 연결이 끊겨 답을 끝까지 받지 못했습니다. 저장된 대화를 다시 열면 끝난 답을 볼 수 있습니다.", "The connection dropped before the answer was complete. Reopen the saved chat to see an answer that finished.");
    case "open": return t("저장된 대화를 열지 못했습니다.", "Could not open the saved chat.");
    case "other": return failure.text;
    default: {
      const _exhaustive: never = failure;
      return _exhaustive;
    }
  }
}

/** Below every view, so a running answer can always be stopped. */
function RunningBar({ startedAt, steps, onStop }: { startedAt: number; steps: number; onStop: () => void }) {
  const t = useCopy();
  const [seconds, setSeconds] = useState(0);
  useEffect(() => {
    const timer = window.setInterval(() => setSeconds(Math.floor((Date.now() - startedAt) / 1000)), 1000);
    return () => window.clearInterval(timer);
  }, [startedAt]);
  return (
    <div className="flex min-h-9 shrink-0 items-center gap-2 border-t border-border bg-surface-elevated px-3 text-xs">
      <span aria-hidden className="size-1.5 animate-pulse rounded-full bg-foreground" />
      <span role="status">{steps === 0 ? t("모델 답을 기다리는 중", "Waiting for the model") : t(`${steps}단계 진행`, `Step ${steps}`)}</span>
      <span className="sl-tabular text-muted-foreground">{t(`${seconds}초`, `${seconds}s`)}</span>
      <Button size="sm" variant="outline" className="ml-auto" aria-keyshortcuts="Escape" onClick={onStop}><Square size={10} fill="currentColor" aria-hidden />{t("중지", "Stop")}</Button>
    </div>
  );
}

function PanelTitle({ title, onClose, children }: { title: string; onClose?: () => void; children?: ReactNode }) {
  const t = useCopy();
  return (
    <div className="flex min-h-8 items-center gap-2 px-3 pt-2">
      <h3 className="mr-auto text-sm font-semibold">{title}</h3>{children}
      {onClose && <Button size="sm" variant="ghost" onClick={onClose}>{t("대화로 돌아가기", "Back to chat")}</Button>}
    </div>
  );
}

function ModelSelect({ value, disabled, onChange }: { value: string; disabled: boolean; onChange: (model: string) => void }) {
  const { client } = useTrading();
  const t = useCopy();
  const [models, setModels] = useState<LlmModelsResponse | "loading" | "failed">("loading");
  const load = useCallback((refresh: boolean) => {
    client.listLlmModels(refresh).then(setModels, () => setModels("failed"));
  }, [client]);
  useEffect(() => {
    load(false);
    const reload = () => load(true);
    window.addEventListener(AI_PROVIDERS_CHANGED_EVENT, reload);
    return () => window.removeEventListener(AI_PROVIDERS_CHANGED_EVENT, reload);
  }, [load]);

  const short = (name: string) => name.slice(name.indexOf("/") + 1);
  const ready = typeof models === "object" && models.configured && models.models.length > 0 ? models : null;
  const groups = Map.groupBy(ready?.models ?? [], (name) => (name.includes("/") ? name.slice(0, name.indexOf("/")) : ""));
  const none = models === "loading" ? t("모델 확인 중", "Loading models") : models === "failed" ? t("모델 목록을 못 읽음", "Models unavailable") : t("연결된 AI 없음", "No AI connected");
  return (
    <select aria-label={t("AI 모델", "AI model")} title={ready ? value || ready.default_model : none} value={value} disabled={disabled || !ready} onChange={({ target }) => onChange(target.value)}
      className="h-6.5 min-w-0 flex-1 truncate rounded-md bg-transparent px-1 text-xs text-foreground hover:bg-surface-elevated disabled:text-muted-foreground">
      <option value="">{ready ? t(`기본 ${short(ready.default_model || ready.models[0]!)}`, `Default ${short(ready.default_model || ready.models[0]!)}`) : none}</option>
      {/* A model that was disconnected stays visible, so the choice does not change by itself. */}
      {ready && value && !ready.models.includes(value) && <option value={value}>{short(value)} {t("(연결 안 됨)", "(not connected)")}</option>}
      {[...groups].map(([provider, names]) => <optgroup key={provider} label={provider || t("모델", "Models")}>{names.map((name) => <option key={name} value={name}>{short(name)}</option>)}</optgroup>)}
    </select>
  );
}

function ChatHistory({ current, onOpen, onDeleted }: { current: string | null; onOpen: (id: string) => void; onDeleted: (id: string) => void }) {
  const { client } = useTrading();
  const { locale } = useI18n();
  const t = useCopy();
  const load = useCallback((signal: AbortSignal) => client.listCopilotThreads(30, signal), [client]);
  const { resource, refresh } = usePolledResource(load, 0);
  const [deleting, setDeleting] = useState<CopilotThreadSummary | null>(null);
  return (
    <div className="min-h-0 flex-1 overflow-y-auto" data-testid="agent-history">
      <PanelTitle title={t("저장된 대화", "Saved chats")} />
      <ResourceView resource={resource} label={t("저장된 대화", "saved chats")} onRetry={() => void refresh()}>
        {(threads) => threads.length === 0 ? <EmptyState title={t("저장된 대화가 없습니다", "No saved chats")} detail={t("대화는 답이 끝날 때마다 저장됩니다.", "A chat is saved after every answer.")} /> : (
          <ul className="py-1">
            {threads.map((thread) => (
              <li key={thread.thread_id} className={`flex items-center gap-1 pr-2 pl-3 hover:bg-surface-elevated ${thread.thread_id === current ? "bg-surface-muted" : ""}`}>
                <button type="button" aria-current={thread.thread_id === current} onClick={() => onOpen(thread.thread_id)} className="min-w-0 flex-1 py-1.5 text-left">
                  <span className="block truncate text-[13px] font-medium">{thread.title}</span>
                  <span className="sl-tabular block truncate text-xs text-muted-foreground">
                    {new Date(thread.updated_at_utc).toLocaleString(locale, { month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hourCycle: "h23" })} · {t(`메시지 ${thread.message_count}개`, `${thread.message_count} messages`)}
                  </span>
                </button>
                <Button size="sm" variant="ghost" className="w-7 shrink-0 px-0" aria-label={t(`${thread.title} 지우기`, `Delete ${thread.title}`)} onClick={() => setDeleting(thread)}><Trash2 size={13} aria-hidden /></Button>
              </li>
            ))}
          </ul>
        )}
      </ResourceView>
      <ConfirmDialog open={deleting !== null} onOpenChange={(open) => { if (!open) setDeleting(null); }} title={t("이 대화를 지울까요?", "Delete this chat?")}
        description={t(`“${deleting?.title ?? ""}” 대화를 되돌릴 수 없게 지웁니다. 전략과 감시는 그대로 남습니다.`, `“${deleting?.title ?? ""}” is deleted for good. Strategies and alerts stay.`)} confirmLabel={t("지우기", "Delete")}
        onConfirm={async () => {
          if (!deleting) return;
          await client.deleteCopilotThread(deleting.thread_id);
          onDeleted(deleting.thread_id);
          await refresh();
        }} />
    </div>
  );
}

function Starters({ selection, search, onAsk, onSearch }: { selection: AgentSelection | null; search: boolean | null; onAsk: (text: string) => void; onSearch: () => void }) {
  const t = useCopy();
  const name = selection?.kind === "symbol" ? selection.label.replace(/ \S+$/, "") : t("삼성전자", "Samsung Electronics");
  const strategy = selection?.kind === "strategy" || selection?.kind === "condition";
  const questions = strategy
    ? [t("손절 7%를 추가해 줘", "Add a 7% stop loss"), t("비중을 15%로 바꿔 줘", "Set the allocation to 15%"), t("이 전략을 쉽게 설명해 줘", "Explain this strategy simply")]
    : [t(`${name} 지금 시세와 지표를 알려 줘`, `Quote and indicators for ${name}`), ...(search ? [t(`${name} 최근 뉴스 찾아 줘`, `Find recent news on ${name}`)] : []),
      t("내 주문이 왜 거절됐어?", "Why was my order rejected?"), t("매일 아침 8시 50분에 알려 줘", "Remind me every day at 08:50")];
  return (
    <div className="space-y-4 text-xs">
      <div className="space-y-1">
        <h3 className="text-sm font-semibold">{t("무엇을 맡길까요?", "What should it do?")}</h3>
        <p className="text-muted-foreground">{t("시세와 계좌를 읽고, 뉴스를 찾고, 가격을 지켜보고, 전략 변경을 제안합니다. 적용은 직접 합니다.", "It reads prices and your account, finds news, watches prices and proposes strategy changes. You apply them.")}</p>
      </div>
      <ul className="space-y-1" aria-label={t("예시 질문", "Examples")}>
        {questions.map((question) => (
          <li key={question}><button type="button" onClick={() => onAsk(question)} className="w-full rounded-md border border-border px-2.5 py-1.5 text-left text-[13px] hover:bg-surface-elevated">{question}</button></li>
        ))}
      </ul>
      {search === false && (
        <p>{t("뉴스를 찾으려면 검색 서비스를 먼저 연결하세요. ", "Connect a search service first to find news. ")}
          <button type="button" className="font-medium underline underline-offset-2" onClick={onSearch}>{t("연결하기", "Connect")}</button></p>
      )}
      <p className="text-muted-foreground">{t("주문 보내기, 전략 켜기, 한도 풀기는 할 수 없습니다.", "It cannot send orders, turn strategies on or loosen limits.")}</p>
    </div>
  );
}
