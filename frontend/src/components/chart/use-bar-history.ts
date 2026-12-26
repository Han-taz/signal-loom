"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import { toChartBars, type ChartBar } from "@/components/chart/chart-data";
import { ApiRequestError, type SignalLoomApiClient } from "@/lib/api";
import { describeFailure, describeStoredError } from "@/lib/plain-error";
import type { SymbolId } from "@/lib/schemas";
import { symbolKey } from "@/lib/symbols";
import type { BackfillJob, MarketBarsResponse } from "@/lib/workflow-schemas";

/** Servers without date ranges keep this many bars and ignore `start`. */
const OLD_SERVER_BARS = 365;
const JOB_POLL_MS = 2_000;
/** What the server reads from the broker at once, for a chart that waits for a longer range. */
const RECENT_DAYS = 365;

export interface BarHistory {
  key: string;
  bars: ChartBar[];
  source: "broker" | "cache";
  asOf: string;
  basis: MarketBarsResponse["basis"] | null;
  listedSince: string | null;
  /** Oldest date an old server can give, or null when the server takes date ranges. */
  serverOldest: string | null;
}

export type HistoryStatus =
  | { kind: "idle" }
  | { kind: "loading" }
  | { kind: "error"; message: string }
  /** The range is long and not stored yet. The user decides whether to fetch it. */
  | { kind: "not_loaded" }
  | { kind: "fetching"; job: BackfillJob }
  | { kind: "fetch_failed"; message: string };

async function loadBars(client: SignalLoomApiClient, symbol: SymbolId, start: string, signal: AbortSignal): Promise<BarHistory> {
  let response = await client.getBarHistory(symbol, start, signal);
  const takesRanges = response.basis !== undefined;
  if (!takesRanges) response = await client.getMarketBars(symbol.exchange, symbol.ticker, OLD_SERVER_BARS, false, signal);
  const bars = toChartBars(symbol, response.bars);
  return {
    key: symbolKey(symbol),
    bars,
    source: response.source,
    asOf: response.as_of_utc,
    basis: response.basis ?? null,
    listedSince: response.listed_since ?? null,
    serverOldest: takesRanges ? null : (bars[0]?.date ?? null),
  };
}

/**
 * Daily bars of one symbol from `start`. The last good bars stay while a longer range loads, so
 * the chart never blanks.
 */
export function useBarHistory(client: SignalLoomApiClient, symbol: SymbolId | null, start: string) {
  const [history, setHistory] = useState<BarHistory | null>(null);
  const [status, setStatus] = useState<HistoryStatus>({ kind: "idle" });
  const request = useRef<AbortController | null>(null);
  const shown = useRef<string | null>(null);
  shown.current = history?.key ?? null;
  const wanted = useRef<string | null>(null);
  wanted.current = symbol ? symbolKey(symbol) : null;
  const exchange = symbol?.exchange;
  const ticker = symbol?.ticker;

  const load = useCallback(async () => {
    request.current?.abort();
    if (!exchange || !ticker) {
      setHistory(null);
      setStatus({ kind: "idle" });
      return;
    }
    const controller = new AbortController();
    request.current = controller;
    setStatus({ kind: "loading" });
    try {
      const next = await loadBars(client, { exchange, ticker }, start, controller.signal);
      if (controller.signal.aborted) return;
      setHistory(next);
      setStatus({ kind: "idle" });
    } catch (error) {
      if (controller.signal.aborted) return;
      if (!(error instanceof ApiRequestError && error.code === "history_not_loaded")) {
        setStatus({ kind: "error", message: describeFailure(error) });
        return;
      }
      setStatus({ kind: "not_loaded" });
      if (shown.current === symbolKey({ exchange, ticker })) return;
      const recent = new Date(Date.now() - RECENT_DAYS * 86_400_000).toISOString().slice(0, 10);
      const bars = await loadBars(client, { exchange, ticker }, recent, new AbortController().signal).catch(() => null);
      // It has its own signal, because the download aborts this request.
      if (bars && shown.current !== bars.key && wanted.current === bars.key) setHistory(bars);
    }
  }, [client, exchange, start, ticker]);

  useEffect(() => {
    void load();
    return () => request.current?.abort();
  }, [load]);

  /** Starts the server's download and follows it, then loads the range again. */
  const fetchHistory = useCallback(async () => {
    if (!exchange || !ticker) return;
    request.current?.abort();
    const controller = new AbortController();
    request.current = controller;
    const { signal } = controller;
    try {
      let job = await client.startHistoryBackfill([{ exchange, ticker }], start, signal);
      while (job.state === "queued" || job.state === "running") {
        if (signal.aborted) return;
        setStatus({ kind: "fetching", job });
        await new Promise((resolve) => window.setTimeout(resolve, JOB_POLL_MS));
        if (signal.aborted) return;
        job = await client.getHistoryBackfill(job.job_id, signal);
      }
      if (signal.aborted) return;
      if (job.state === "succeeded") await load();
      else setStatus(job.state === "cancelled" ? { kind: "not_loaded" }
        : { kind: "fetch_failed", message: describeStoredError(job.symbols.find(({ error }) => error)?.error) });
    } catch (error) {
      if (!signal.aborted) setStatus({ kind: "fetch_failed", message: describeFailure(error) });
    }
  }, [client, exchange, load, start, ticker]);

  const cancelFetch = useCallback(async (job: BackfillJob) => {
    try {
      await client.cancelHistoryBackfill(job.job_id);
      request.current?.abort();
      setStatus({ kind: "not_loaded" });
    } catch (error) {
      setStatus({ kind: "fetch_failed", message: describeFailure(error) });
    }
  }, [client]);

  const current = history && symbol && history.key === symbolKey(symbol) ? history : null;
  return { history: current, status, reload: load, fetchHistory, cancelFetch };
}
