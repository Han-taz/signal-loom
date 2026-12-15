"use client";

import { Badge } from "@/components/ui";
import { useI18n } from "@/design-system/i18n";
import type { TradingMode } from "@/lib/schemas";

interface TradingModeBadgeProps {
  mode: TradingMode | null;
}

export function TradingModeBadge({ mode }: TradingModeBadgeProps) {
  const { messages } = useI18n();

  if (mode === null) {
    return (
      <Badge tone="neutral" data-testid="trading-mode-badge">
        {messages.tradingMode.connecting}
      </Badge>
    );
  }

  if (mode === "live") {
    return (
      <Badge tone="live" data-testid="trading-mode-badge">
        <span className="sl-live-dot h-2 w-2 rounded-full bg-live" />
        {messages.tradingMode.live}
      </Badge>
    );
  }

  if (mode === "backtest") {
    return (
      <Badge tone="backtest" data-testid="trading-mode-badge">
        {messages.tradingMode.backtest}
      </Badge>
    );
  }

  return (
    <Badge tone="paper" data-testid="trading-mode-badge">
      <span className="h-2 w-2 rounded-full bg-paper" />
      {messages.tradingMode.paper}
    </Badge>
  );
}
