"use client";

import { useEffect, useMemo, useRef, useState } from "react";

import { useTrading } from "@/components/frame/trading";
import { ApiRequestError } from "@/lib/api";
import { describeFailure } from "@/lib/plain-error";
import { previewStrategy, type StrategyPreview } from "@/lib/quant-preview";
import type { SymbolId } from "@/lib/schemas";
import { parseSymbolKey } from "@/lib/symbols";
import type { WorkflowGraph } from "@/lib/workflow-schemas";

/** Long enough that typing a number asks once. */
const PAUSE_MS = 450;
const JOB_POLL_MS = 2_000;
/** Two years to trade and the longest warm-up before them. */
const HISTORY_YEARS = 4;

export type RulePreviewState =
  /** The rule cannot run yet, so there is nothing to count. */
  | { readonly kind: "blocked" }
  | { readonly kind: "loading"; readonly last: StrategyPreview | null }
  | { readonly kind: "ready"; readonly data: StrategyPreview }
  /** Past prices are being stored first. */
  | { readonly kind: "fetching"; readonly done: number; readonly total: number }
  | { readonly kind: "no_history"; readonly missing: readonly SymbolId[] }
  | { readonly kind: "unavailable"; readonly reason: "no_endpoint" | "too_many" | "failed"; readonly message: string };

function reasonOf(error: unknown): RulePreviewState {
  const message = describeFailure(error);
  if (!(error instanceof ApiRequestError)) return { kind: "unavailable", reason: "failed", message };
  if (error.code === "history_not_loaded") {
    return { kind: "no_history", missing: (Array.isArray(error.detail) ? error.detail : []).flatMap((item) => parseSymbolKey(item) ?? []) };
  }
  const reason = error.status === 404 || error.status === 405 ? "no_endpoint" : error.code === "too_many_symbols" ? "too_many" : "failed";
  return { kind: "unavailable", reason, message };
}

/** Where the rule on screen would have traded, asked again after each edit that changes it. */
export function useRulePreview(graph: WorkflowGraph | null, enabled: boolean) {
  const { client } = useTrading();
  const [state, setState] = useState<{ key: string; value: RulePreviewState }>({ key: "", value: { kind: "blocked" } });
  const [attempt, setAttempt] = useState(0);
  // Names, permission and block positions do not change what the rule does.
  const key = useMemo(() => graph && enabled ? JSON.stringify([graph.nodes.map(({ id, type, config }) => [id, type, config]), graph.edges.map(({ source, target }) => [source, target])]) : "", [enabled, graph]);

  useEffect(() => {
    if (!key || !graph) return;
    const controller = new AbortController();
    const timer = window.setTimeout(() => {
      previewStrategy(client, { ...graph, execution_policy: "DRY_RUN" }, controller.signal).then(
        (data) => { if (!controller.signal.aborted) setState({ key, value: { kind: "ready", data } }); },
        (error: unknown) => { if (!controller.signal.aborted) setState({ key, value: reasonOf(error) }); },
      );
    }, PAUSE_MS);
    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
    // `key` stands for everything in `graph` that matters here, so `graph` itself is not a dependency.
  }, [attempt, client, key]);

  const value: RulePreviewState = !key ? { kind: "blocked" }
    : state.key === key ? state.value
      : { kind: "loading", last: state.value.kind === "ready" ? state.value.data : null };
  const job = useRef<AbortController | null>(null);
  useEffect(() => () => job.current?.abort(), []);
  /** Stores the missing prices, then counts again. */
  async function fetchPrices(symbols: readonly SymbolId[]) {
    job.current?.abort();
    const controller = new AbortController();
    job.current = controller;
    const { signal } = controller;
    const start = new Date();
    start.setUTCFullYear(start.getUTCFullYear() - HISTORY_YEARS);
    try {
      let status = await client.startHistoryBackfill(symbols, start.toISOString().slice(0, 10), signal);
      while (status.state === "queued" || status.state === "running") {
        setState({ key, value: { kind: "fetching", done: status.done_requests, total: status.total_requests } });
        await new Promise((resolve) => window.setTimeout(resolve, JOB_POLL_MS));
        if (signal.aborted) return;
        status = await client.getHistoryBackfill(status.job_id, signal);
      }
      if (signal.aborted) return;
      if (status.state !== "succeeded") throw new Error(status.symbols.find(({ error }) => error)?.error ?? status.state);
      retry();
    } catch (error) {
      if (!signal.aborted) setState({ key, value: { kind: "unavailable", reason: "failed", message: describeFailure(error) } });
    }
  }
  function retry() {
    setState({ key: "", value: { kind: "blocked" } });
    setAttempt((count) => count + 1);
  }
  return { state: value, retry, fetchPrices };
}
