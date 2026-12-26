"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import type { SignalLoomApiClient } from "@/lib/api";
import { describeFailure } from "@/lib/plain-error";
import type { KillSwitchState, SystemStatus, TradingMode } from "@/lib/schemas";

const STATUS_TTL_MS = 45_000;
const KILL_SWITCH_TIMEOUT_MS = 8_000;
/** A read that hangs must become "unknown" while the owner is still looking. */
const STATUS_TIMEOUT_MS = 10_000;

/** What may be said about the halt. Only `halted` and `running` are facts. */
export type HaltState =
  /** The first answer is still on its way. */
  | { kind: "checking" }
  | { kind: "halted"; state: KillSwitchState }
  | { kind: "running"; state: KillSwitchState }
  /** The newest read failed or expired. `last` is what the server said before that. */
  | { kind: "unknown"; last: KillSwitchState | null };

export interface TradingStatus {
  /** Last answers the server gave. Trust them for decisions only while `unverified` is false. */
  mode: TradingMode | null;
  broker: string | null;
  halt: HaltState;
  /** No status yet, an expired one, or a failed newer read. Unknown means blocked. */
  unverified: boolean;
  error: string | null;
  refreshing: boolean;
  /** True unless the server confirmed, recently, that trading is allowed. */
  blocked: boolean;
  paperReady: boolean;
  refresh: () => Promise<void>;
  /**
   * Halts or resumes, in every state: a status that cannot be read must block neither.
   * Resolves only after the server confirmed the new state.
   */
  toggle: (active: boolean, reason: string) => Promise<void>;
  /** Asks the server again and answers whether PAPER trading is allowed at this moment. */
  verifyPaper: () => Promise<boolean>;
}

export function useTradingStatus(client: SignalLoomApiClient, interval = 15_000): TradingStatus {
  const [system, setSystem] = useState<Pick<SystemStatus, "trading_mode" | "broker"> | null>(null);
  const [killSwitch, setKillSwitch] = useState<KillSwitchState | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const [unverified, setUnverified] = useState(true);
  const [answered, setAnswered] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const sequence = useRef(0);
  const abort = useRef<AbortController | null>(null);
  const mutating = useRef(false);
  const lastConfirmed = useRef(0);
  const lastVerifiedAt = useRef(0);

  const invalidate = useCallback(() => {
    sequence.current++;
    abort.current?.abort();
  }, []);

  const poll = useCallback(async (): Promise<SystemStatus | null> => {
    if (mutating.current) return null;
    invalidate();
    const mine = sequence.current;
    const controller = new AbortController();
    abort.current = controller;
    setRefreshing(true);
    const timeout = window.setTimeout(() => controller.abort(), STATUS_TIMEOUT_MS);
    try {
      const next = await client.getSystemStatus(controller.signal);
      if (mine !== sequence.current) return null;
      const timestamp = Date.parse(next.kill_switch.updated_at_utc);
      if (timestamp < lastConfirmed.current) {
        setUnverified(true);
        return null;
      }
      lastConfirmed.current = timestamp;
      lastVerifiedAt.current = Date.now();
      setSystem(next);
      setKillSwitch(next.kill_switch);
      setUnverified(false);
      setError(null);
      return next;
    } catch (failure) {
      if (mine !== sequence.current) return null;
      setUnverified(true);
      setError(describeFailure(failure));
      return null;
    } finally {
      window.clearTimeout(timeout);
      if (mine === sequence.current) {
        setRefreshing(false);
        setAnswered(true);
      }
    }
  }, [client, invalidate]);

  useEffect(() => {
    let active = true;
    let timer: number | undefined;
    // The next poll waits for the last one, so slow answers are never aborted in a loop.
    async function run() {
      await poll();
      if (active && interval > 0) timer = window.setTimeout(() => void run(), interval);
    }
    void run();
    const ttl = Math.max(STATUS_TTL_MS, interval * 3);
    const watchdog = interval > 0
      ? window.setInterval(() => {
          if (lastVerifiedAt.current > 0 && Date.now() - lastVerifiedAt.current > ttl) setUnverified(true);
        }, 5_000)
      : undefined;
    return () => {
      active = false;
      window.clearTimeout(timer);
      window.clearInterval(watchdog);
      invalidate();
    };
  }, [interval, invalidate, poll]);

  const toggle = useCallback(async (active: boolean, reason: string) => {
    mutating.current = true;
    invalidate();
    setRefreshing(false);
    setUnverified(true);
    const controller = new AbortController();
    const timeout = window.setTimeout(() => controller.abort(), KILL_SWITCH_TIMEOUT_MS);
    try {
      const confirmed = await client.setKillSwitch(active, reason, controller.signal);
      lastConfirmed.current = Date.parse(confirmed.updated_at_utc);
      lastVerifiedAt.current = Date.now();
      setKillSwitch(confirmed);
      setUnverified(false);
      setError(null);
    } finally {
      window.clearTimeout(timeout);
      setAnswered(true);
      mutating.current = false;
    }
  }, [client, invalidate]);

  const blocked = unverified || killSwitch?.active !== false;
  const halt = useMemo((): HaltState => {
    if (!unverified && killSwitch) return { kind: killSwitch.active ? "halted" : "running", state: killSwitch };
    return answered ? { kind: "unknown", last: killSwitch } : { kind: "checking" };
  }, [answered, killSwitch, unverified]);
  const paperReady = !blocked && system?.trading_mode === "paper";
  const verifyPaper = useCallback(async () => {
    if (!paperReady || mutating.current) return false;
    const fresh = await poll();
    return fresh?.trading_mode === "paper" && !fresh.kill_switch.active && !mutating.current;
  }, [paperReady, poll]);
  const refresh = useCallback(async () => { await poll(); }, [poll]);

  return {
    mode: system?.trading_mode ?? null,
    broker: system?.broker ?? null,
    halt,
    unverified,
    error,
    refreshing,
    blocked,
    paperReady,
    refresh,
    toggle,
    verifyPaper,
  };
}
