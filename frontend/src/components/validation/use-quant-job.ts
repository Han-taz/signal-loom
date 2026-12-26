"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import type { SignalLoomApiClient } from "@/lib/api";
import { cancelQuantJob, getQuantJob, startQuantJob, type QuantJob, type QuantTask } from "@/lib/quant";
import { describeFailure } from "@/lib/plain-error";

const POLL_MS = 1_000;

export type JobView =
  | { kind: "idle" }
  | { kind: "starting" }
  /** `lost` holds the reason while progress cannot be read. The job itself goes on. */
  | { kind: "active"; job: QuantJob; lost: string | null }
  | { kind: "done"; job: QuantJob }
  /** Failed, cancelled or interrupted by a server restart. */
  | { kind: "ended"; job: QuantJob };

const isActive = ({ state }: QuantJob): boolean => state === "queued" || state === "running";
const viewOf = (job: QuantJob): JobView =>
  isActive(job) ? { kind: "active", job, lost: null } : job.state === "succeeded" ? { kind: "done", job } : { kind: "ended", job };

/**
 * Follows one server job. The job belongs to the server, so leaving the screen changes nothing:
 * the next visit passes the job's ID as `attachTo` and picks it up again. `onDone` runs once when a
 * job that was active here ends, whatever its result.
 */
export function useQuantJob(client: SignalLoomApiClient, attachTo: string | null, onDone?: () => void) {
  const [view, setView] = useState<JobView>({ kind: "idle" });
  const following = useRef<AbortController | null>(null);
  const finished = useRef(onDone);
  finished.current = onDone;

  const follow = useCallback(async (jobId: string, first?: QuantJob) => {
    following.current?.abort();
    const controller = new AbortController();
    following.current = controller;
    const { signal } = controller;
    let job = first;
    // A job that was already finished when this screen found it is not news.
    let watched = false;
    if (job) setView(viewOf(job));
    while (!signal.aborted && (!job || isActive(job))) {
      if (job) {
        watched = true;
        await new Promise((resolve) => window.setTimeout(resolve, POLL_MS));
      }
      if (signal.aborted) return;
      try {
        job = await getQuantJob(client, jobId, signal);
        if (signal.aborted) return;
        setView(viewOf(job));
        if (watched && !isActive(job)) finished.current?.();
      } catch (error) {
        if (signal.aborted) return;
        // Without a first answer there is nothing to follow, for example after old jobs were deleted.
        if (!job) return setView({ kind: "idle" });
        const known = job;
        setView({ kind: "active", job: known, lost: describeFailure(error) });
      }
    }
  }, [client]);

  useEffect(() => {
    if (attachTo) void follow(attachTo);
  }, [attachTo, follow]);
  useEffect(() => () => following.current?.abort(), []);

  /** Rejects when the server refuses the task. The view then shows what it showed before. */
  const start = useCallback(async (task: QuantTask) => {
    const before = view;
    setView({ kind: "starting" });
    try {
      const job = await startQuantJob(client, task);
      void follow(job.job_id, job);
    } catch (error) {
      setView(before);
      throw error;
    }
  }, [client, follow, view]);

  const cancel = useCallback(async (jobId: string) => {
    const job = await cancelQuantJob(client, jobId);
    await follow(jobId, job);
  }, [client, follow]);

  return { view, start, cancel };
}
