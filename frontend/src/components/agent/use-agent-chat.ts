import { useCallback, useEffect, useRef, useState } from "react";
import { z } from "zod";

import { applyA2UIEnvelopes, type A2UISurfaceState, type OrderDraftPayload, type ToolCallTrace } from "@/lib/a2ui-schemas";
import { askAgent, getAgentThread, type AgentQuestion } from "@/lib/agent-api";
import type { AgentExtras, AgentStep, AgentThread } from "@/lib/agent-schemas";
import { ApiRequestError, type SignalLoomApiClient } from "@/lib/api";
import { readPref, writePref } from "@/lib/viewer-prefs";

/** The canvas an answer was made for. */
export interface CanvasRef { workflowId: string; key: string }

export interface AnswerMessage {
  role: "assistant";
  id: string;
  text: string;
  /** The question this answers, to ask again when a proposal went stale. */
  question: string;
  /** Null for a saved answer without a model name: it cannot be told apart from fixed rules. */
  by: { kind: "model"; name: string | null } | { kind: "rules" } | null;
  steps: readonly ToolCallTrace[];
  suggestions: readonly string[];
  surfaces: Readonly<Record<string, A2UISurfaceState>>;
  orderDraft: OrderDraftPayload | null;
  extras: AgentExtras;
  /** Proposals that can still be used. Null means all of them, because the answer just arrived. */
  usable: readonly string[] | null;
  canvas: CanvasRef | null;
}

export type ChatMessage =
  | { role: "user"; id: string; text: string; about: string | null }
  | AnswerMessage
  /** `outcome` says whether the server confirmed that the stopped turn left nothing behind. */
  | { role: "stopped"; id: string; question: string; outcome: "checking" | "nothing_done" | "unknown" };

export interface RunningTurn { question: string; steps: readonly AgentStep[]; startedAt: number }
export type AskContext = Omit<AgentQuestion, "message" | "thread_id" | "model"> & { canvas: CanvasRef | null };

const THREAD = "agent.thread";
const NEW_CHAT = "new";
/** Long enough for the server to notice the closed connection and finish a save it had begun. */
const SETTLE_MS = 700;

const newId = (prefix: string) => `${prefix}-${Array.from(crypto.getRandomValues(new Uint8Array(6)), (byte) => byte.toString(16).padStart(2, "0")).join("")}`;

function fromThread(thread: AgentThread): ChatMessage[] {
  let question = "";
  return thread.messages.map((message): ChatMessage => {
    if (message.role === "user") {
      question = message.text;
      return { role: "user", id: message.message_id, text: message.text, about: null };
    }
    return {
      role: "assistant", id: message.message_id, text: message.text, question, by: message.model_used ? { kind: "model", name: message.model_used } : null,
      steps: message.tool_calls, suggestions: message.suggestions,
      // A card whose proposal is gone would only offer a button that fails.
      surfaces: message.proposal_expired ? {} : applyA2UIEnvelopes({}, message.surfaces),
      orderDraft: message.order_draft ?? null, extras: message.extras, usable: message.open_proposal_ids, canvas: null,
    };
  });
}

export type ChatFailure = { kind: "timeout" | "cut_off" | "open" } | { kind: "other"; text: string };

/** One conversation: its messages, the turn that is running, and the saved chat it belongs to. */
export function useAgentChat(client: SignalLoomApiClient, model: string) {
  const [threadId, setThreadId] = useState<string | null>(null);
  const [messages, setMessages] = useState<readonly ChatMessage[]>([]);
  const [turn, setTurn] = useState<RunningTurn | null>(null);
  const [failure, setFailure] = useState<ChatFailure | null>(null);
  const [loading, setLoading] = useState(true);
  // The one answer being waited for. Null means no answer may still write to this chat.
  const running = useRef<AbortController | null>(null);
  const opened = useRef(0);

  const abandon = useCallback(() => {
    running.current?.abort();
    running.current = null;
    setTurn(null);
  }, []);

  const open = useCallback(async (id: string, quiet = false) => {
    abandon();
    const request = ++opened.current;
    setLoading(true);
    setFailure(null);
    try {
      const thread = await getAgentThread(client, id);
      if (opened.current !== request) return;
      setThreadId(thread.thread_id);
      setMessages(fromThread(thread));
      writePref(THREAD, thread.thread_id);
    } catch (error) {
      // A chat that no longer exists would be asked for again on every page load.
      if (quiet && error instanceof ApiRequestError && error.status === 404) writePref(THREAD, NEW_CHAT);
      if (opened.current === request && !quiet) setFailure({ kind: "open" });
    } finally {
      if (opened.current === request) setLoading(false);
    }
  }, [abandon, client]);

  const startNew = useCallback(() => {
    abandon();
    opened.current += 1;
    setLoading(false);
    setThreadId(null);
    setMessages([]);
    setFailure(null);
    writePref(THREAD, NEW_CHAT);
  }, [abandon]);

  useEffect(() => {
    const saved = readPref(THREAD, z.string());
    if (saved === NEW_CHAT) {
      setLoading(false);
      return;
    }
    if (saved) {
      void open(saved, true);
      return;
    }
    const request = opened.current;
    client.listCopilotThreads(1).then(([latest]) => {
      if (opened.current !== request) return;
      if (latest) void open(latest.thread_id, true);
      else setLoading(false);
    }, () => { if (opened.current === request) setLoading(false); });
  }, [client, open]);
  useEffect(() => () => running.current?.abort(), []);

  const ask = useCallback(async (text: string, { canvas, ...context }: AskContext) => {
    const message = text.trim();
    if (!message || running.current) return;
    const controller = new AbortController();
    running.current = controller;
    // A chat that is still loading must not replace the one this question starts.
    opened.current += 1;
    setLoading(false);
    setFailure(null);
    // The browser names the chat, so a stopped first turn can still be looked up.
    const thread = threadId ?? newId("thr");
    setThreadId(thread);
    setMessages((current) => [...current, { role: "user", id: newId("u"), text: message, about: context.selection?.label ?? null }]);
    setTurn({ question: message, steps: [], startedAt: Date.now() });
    try {
      const answer = await askAgent(client, { ...context, message, thread_id: thread, model: model || null }, (step) => {
        if (running.current !== controller) return;
        setTurn((current) => current && { ...current, steps: [...current.steps.filter((item) => item.step !== step.step), step] });
      }, controller.signal);
      if (running.current !== controller) return;
      // The server stores a chat with its first answer. Remembering it earlier made every page load
      // ask for a chat that a stopped first question had never created.
      writePref(THREAD, thread);
      setMessages((current) => [...current, {
        role: "assistant", id: answer.turn_id, text: answer.reply_text, question: message, by: answer.llm_used || answer.model_used ? { kind: "model", name: answer.model_used } : { kind: "rules" }, steps: answer.tool_calls,
        suggestions: answer.suggestions, surfaces: applyA2UIEnvelopes({}, answer.surfaces), orderDraft: answer.order_draft, extras: answer.extras,
        usable: null, canvas,
      }]);
    } catch (error) {
      if (running.current !== controller) return;
      const code = error instanceof ApiRequestError ? error.code : "";
      setFailure(code === "backend_timeout" ? { kind: "timeout" } : code === "answer_cut_off" || !(error instanceof ApiRequestError) ? { kind: "cut_off" }
        : { kind: "other", text: error.message });
    }
    running.current = null;
    setTurn(null);
  }, [client, model, threadId]);

  /** Frees the input at once. Then it asks the server whether the turn had already finished. */
  const stop = useCallback(() => {
    const controller = running.current;
    if (!controller || !turn || !threadId) return;
    running.current = null;
    controller.abort();
    setTurn(null);
    const id = newId("stop");
    const chat = opened.current;
    const { question } = turn;
    const answered = messages.filter((item, index) => item.role === "user" && item.text === question && messages[index + 1]?.role === "assistant").length;
    setMessages((current) => [...current, { role: "stopped", id, question, outcome: "checking" }]);
    const settle = (outcome: "nothing_done" | "unknown") =>
      setMessages((current) => current.map((item) => (item.id === id && item.role === "stopped" ? { ...item, outcome } : item)));
    window.setTimeout(() => {
      getAgentThread(client, threadId).then((thread) => {
        // The server saves a turn as a whole or not at all, so a stored question has its answer.
        const finished = thread.messages.filter(({ role, text }) => role === "user" && text === question).length > answered;
        if (!finished) settle("nothing_done");
        else if (opened.current === chat && !running.current) {
          writePref(THREAD, thread.thread_id);
          setMessages(fromThread(thread));
        }
      }, (error) => settle(error instanceof ApiRequestError && error.status === 404 ? "nothing_done" : "unknown"));
    }, SETTLE_MS);
  }, [client, messages, threadId, turn]);

  const dropSurface = useCallback((messageId: string, surfaceId: string, note: string | null) => {
    setMessages((current) => current.map((item) => {
      if (item.id !== messageId || item.role !== "assistant") return item;
      const { [surfaceId]: _done, ...surfaces } = item.surfaces;
      return { ...item, surfaces, text: note ? `${item.text}\n\n> ${note}` : item.text };
    }));
  }, []);
  const editSurface = useCallback((messageId: string, surface: A2UISurfaceState) => {
    setMessages((current) => current.map((item) => (item.id === messageId && item.role === "assistant"
      ? { ...item, surfaces: { ...item.surfaces, [surface.surfaceId]: surface } } : item)));
  }, []);

  return { threadId, messages, turn, failure, loading, ask, stop, open, startNew, dropSurface, editSurface };
}
export type AgentChat = ReturnType<typeof useAgentChat>;
