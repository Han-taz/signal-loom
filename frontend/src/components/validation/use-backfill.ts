"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { z } from "zod";

import type { SignalLoomApiClient } from "@/lib/api";
import type { SymbolId } from "@/lib/schemas";
import { readPref, writePref } from "@/lib/viewer-prefs";
import type { BackfillJob } from "@/lib/workflow-schemas";
import { describeFailure } from "@/lib/plain-error";

const POLL_MS = 2_000;
/** Ten years of one symbol: 27 requests at one per 2.5 seconds (docs/subsystems/market-history.md). */
export const SECONDS_PER_SYMBOL = 70;

/** The oldest start the server accepts, with a day of slack for time zones. */
export function tenYearsAgo(now = new Date()): string {
  const day = new Date(Date.UTC(now.getUTCFullYear() - 10, now.getUTCMonth(), now.getUTCDate() + 2));
  return day.toISOString().slice(0, 10);
}

export type BackfillView =
  | { kind: "idle" }
  | { kind: "active"; job: BackfillJob | null }
  | { kind: "failed"; message: string }
  | { kind: "done" };

/**
 * Loads ten years of prices in the background. `owner` keeps the job ID in this browser, so that
 * the screen finds the download again after it was left.
 */
export function useBackfill(client: SignalLoomApiClient, owner: string, onDone: () => void) {
  const pref = `backfill.${owner}`;
  const [view, setView] = useState<BackfillView>({ kind: "idle" });
  const controller = useRef<AbortController | null>(null);
  const done = useRef(onDone);
  done.current = onDone;

  const follow = useCallback(async (read: (signal: AbortSignal) => Promise<BackfillJob>) => {
    controller.current?.abort();
    const { signal } = controller.current = new AbortController();
    setView({ kind: "active", job: null });
    try {
      let job = await read(signal);
      writePref(pref, job.job_id);
      while (job.state === "queued" || job.state === "running") {
        if (signal.aborted) return;
        setView({ kind: "active", job });
        await new Promise((resolve) => window.setTimeout(resolve, POLL_MS));
        if (signal.aborted) return;
        job = await client.getHistoryBackfill(job.job_id, signal);
      }
      if (signal.aborted) return;
      writePref(pref, null);
      if (job.state === "succeeded") {
        setView({ kind: "done" });
        done.current();
      } else setView(job.state === "cancelled" ? { kind: "idle" } : { kind: "failed", message: job.symbols.find(({ error }) => error)?.error ?? job.state });
    } catch (error) {
      if (!signal.aborted) setView({ kind: "failed", message: describeFailure(error) });
    }
  }, [client, pref]);

  useEffect(() => {
    const known = readPref(pref, z.string());
    if (known) void follow((signal) => client.getHistoryBackfill(known, signal));
    return () => controller.current?.abort();
  }, [client, follow, pref]);

  const start = useCallback((symbols: readonly SymbolId[]) => follow((signal) => client.startHistoryBackfill(symbols, tenYearsAgo(), signal)), [client, follow]);
  const cancel = useCallback((jobId: string) => follow(() => client.cancelHistoryBackfill(jobId)), [client, follow]);
  return { view, start, cancel };
}
