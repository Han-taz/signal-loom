"use client";

import { useState } from "react";

import type { KillSwitchState } from "@/lib/schemas";

interface KillSwitchControlProps {
  state: KillSwitchState | null;
  onToggle: (nextActive: boolean, reason: string) => Promise<void>;
}

/**
 * Global emergency Kill Switch control.
 * F.2: Never optimistically flips `active`; requires confirmation and waits for backend truth.
 */
export function KillSwitchControl({ state, onToggle }: KillSwitchControlProps) {
  const [confirming, setConfirming] = useState(false);
  const [reason, setReason] = useState("");
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const isActive = state?.active ?? true;
  const targetActive = !isActive;

  async function handleConfirm() {
    setPending(true);
    setError(null);
    try {
      await onToggle(targetActive, reason.trim() || (targetActive ? "operator-halt" : "operator-resume"));
      setConfirming(false);
      setReason("");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to update Kill Switch");
    } finally {
      setPending(false);
    }
  }

  return (
    <section
      aria-label="Global Kill Switch"
      className={`rounded-xl border p-4 transition-colors ${
        isActive
          ? "border-rose-500/60 bg-rose-950/35"
          : "border-emerald-500/40 bg-emerald-950/20"
      }`}
    >
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <p className="text-xs font-semibold tracking-wider text-slate-400 uppercase">
            Global Kill Switch
          </p>
          <p
            data-testid="kill-switch-status"
            className={`mt-1 text-base font-bold ${
              isActive ? "text-rose-300" : "text-emerald-300"
            }`}
          >
            {state === null
              ? "UNKNOWN (FAIL-CLOSED)"
              : isActive
                ? "ACTIVE — ALL NEW ORDERS BLOCKED"
                : "DISARMED — RISK ENGINE ARMED"}
          </p>
          {state?.reason ? (
            <p className="mt-0.5 text-xs text-slate-300">Reason: {state.reason}</p>
          ) : null}
        </div>

        {!confirming ? (
          <button
            type="button"
            disabled={state === null || pending}
            onClick={() => {
              setError(null);
              setConfirming(true);
            }}
            className={`rounded-lg px-4 py-2 text-sm font-semibold transition-colors disabled:cursor-not-allowed disabled:opacity-50 ${
              isActive
                ? "bg-slate-700 text-slate-100 hover:bg-slate-600"
                : "bg-rose-600 text-white hover:bg-rose-500"
            }`}
          >
            {isActive ? "Resume Trading..." : "Activate Kill Switch..."}
          </button>
        ) : null}
      </div>

      {confirming ? (
        <div
          role="dialog"
          aria-label="Confirm Kill Switch change"
          className="mt-4 rounded-lg border border-slate-700 bg-slate-900/90 p-3"
        >
          <p className="text-sm font-medium text-slate-200">
            {targetActive
              ? "Confirm blocking all new order submissions across all strategies?"
              : "Confirm disarming Kill Switch and re-enabling risk-gated order submission?"}
          </p>
          <label className="mt-2 block text-xs text-slate-400">
            Audit reason
            <input
              type="text"
              value={reason}
              onChange={(e) => setReason(e.target.value)}
              placeholder={targetActive ? "e.g. unexpected volatility" : "e.g. verified healthy"}
              className="mt-1 w-full rounded-md border border-slate-700 bg-slate-950 px-3 py-1.5 text-sm text-slate-100 focus:border-sky-500 focus:outline-none"
            />
          </label>
          <div className="mt-3 flex items-center gap-2">
            <button
              type="button"
              disabled={pending}
              onClick={handleConfirm}
              className={`rounded-md px-3 py-1.5 text-sm font-semibold text-white disabled:opacity-50 ${
                targetActive ? "bg-rose-600 hover:bg-rose-500" : "bg-emerald-600 hover:bg-emerald-500"
              }`}
            >
              {pending
                ? "Submitting..."
                : targetActive
                  ? "Confirm Activate Kill Switch"
                  : "Confirm Resume Trading"}
            </button>
            <button
              type="button"
              disabled={pending}
              onClick={() => {
                setConfirming(false);
                setError(null);
              }}
              className="rounded-md border border-slate-700 px-3 py-1.5 text-sm text-slate-300 hover:bg-slate-800 disabled:opacity-50"
            >
              Cancel
            </button>
          </div>
        </div>
      ) : null}

      {error ? (
        <p role="alert" className="mt-3 text-sm font-medium text-rose-300">
          {error}
        </p>
      ) : null}
    </section>
  );
}
