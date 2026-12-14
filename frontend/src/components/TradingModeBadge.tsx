"use client";

import type { TradingMode } from "@/lib/schemas";

interface TradingModeBadgeProps {
  mode: TradingMode | null;
}

export function TradingModeBadge({ mode }: TradingModeBadgeProps) {
  if (mode === null) {
    return (
      <span
        data-testid="trading-mode-badge"
        className="inline-flex items-center gap-2 rounded-full border border-slate-700 bg-slate-800 px-3 py-1 text-xs font-semibold tracking-wider text-slate-300 uppercase"
      >
        CONNECTING
      </span>
    );
  }

  if (mode === "live") {
    return (
      <span
        data-testid="trading-mode-badge"
        className="inline-flex items-center gap-2 rounded-full border border-rose-500/60 bg-rose-950/80 px-3 py-1 text-xs font-bold tracking-wider text-rose-200 uppercase"
      >
        <span className="sl-live-dot h-2 w-2 rounded-full bg-rose-400" />
        LIVE TRADING
      </span>
    );
  }

  if (mode === "backtest") {
    return (
      <span
        data-testid="trading-mode-badge"
        className="inline-flex items-center gap-2 rounded-full border border-sky-500/50 bg-sky-950/80 px-3 py-1 text-xs font-semibold tracking-wider text-sky-200 uppercase"
      >
        BACKTEST
      </span>
    );
  }

  return (
    <span
      data-testid="trading-mode-badge"
      className="inline-flex items-center gap-2 rounded-full border border-amber-500/50 bg-amber-950/70 px-3 py-1 text-xs font-semibold tracking-wider text-amber-200 uppercase"
    >
      <span className="h-2 w-2 rounded-full bg-amber-400" />
      PAPER MODE
    </span>
  );
}
