"use client";

import { Badge } from "@/components/ui";
import type { TradingMode } from "@/lib/schemas";

interface TradingModeBadgeProps {
  mode: TradingMode | null;
}

export function TradingModeBadge({ mode }: TradingModeBadgeProps) {
  if (mode === null) {
    return (
      <Badge tone="neutral" data-testid="trading-mode-badge">
        CONNECTING
      </Badge>
    );
  }

  if (mode === "live") {
    return (
      <Badge tone="live" data-testid="trading-mode-badge">
        <span className="sl-live-dot h-2 w-2 rounded-full bg-live" />
        LIVE TRADING
      </Badge>
    );
  }

  if (mode === "backtest") {
    return (
      <Badge tone="backtest" data-testid="trading-mode-badge">
        BACKTEST
      </Badge>
    );
  }

  return (
    <Badge tone="paper" data-testid="trading-mode-badge">
      <span className="h-2 w-2 rounded-full bg-paper" />
      PAPER MODE
    </Badge>
  );
}
