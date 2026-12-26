"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { describeFailure } from "@/lib/plain-error";

/** Server data with its own failure state, so one region failing never blanks another. */
export type Resource<T> =
  | { kind: "loading" }
  | { kind: "ready"; data: T; loadedAt: number }
  /** The newest read failed. `data` is the last good answer and must be shown as old. */
  | { kind: "stale"; data: T; loadedAt: number; error: string }
  | { kind: "error"; error: string };

export function resourceData<T>(resource: Resource<T>): T | null {
  return resource.kind === "ready" || resource.kind === "stale" ? resource.data : null;
}

interface PolledResource<T> {
  resource: Resource<T>;
  refreshing: boolean;
  refresh: () => Promise<void>;
}

/**
 * Loads now and then every `intervalMs` after the previous answer. A newer read aborts and
 * outranks an older one. `load` must be referentially stable.
 */
export function usePolledResource<T>(
  load: (signal: AbortSignal) => Promise<T>,
  intervalMs: number,
): PolledResource<T> {
  const [resource, setResource] = useState<Resource<T>>({ kind: "loading" });
  const [refreshing, setRefreshing] = useState(false);
  const current = useRef<AbortController | null>(null);
  const timer = useRef<number | undefined>(undefined);

  const refresh = useCallback(async () => {
    window.clearTimeout(timer.current);
    current.current?.abort();
    const controller = new AbortController();
    current.current = controller;
    setRefreshing(true);
    try {
      const data = await load(controller.signal);
      if (controller.signal.aborted) return;
      setResource({ kind: "ready", data, loadedAt: Date.now() });
    } catch (failure) {
      if (controller.signal.aborted) return;
      const error = describeFailure(failure);
      setResource((previous) =>
        previous.kind === "ready" || previous.kind === "stale"
          ? { kind: "stale", data: previous.data, loadedAt: previous.loadedAt, error }
          : { kind: "error", error },
      );
    }
    setRefreshing(false);
    if (intervalMs > 0) timer.current = window.setTimeout(() => void refresh(), intervalMs);
  }, [intervalMs, load]);

  useEffect(() => {
    void refresh();
    return () => {
      window.clearTimeout(timer.current);
      current.current?.abort();
    };
  }, [refresh]);

  return { resource, refreshing, refresh };
}
