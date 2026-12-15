"use client";

import { Badge } from "@astryxdesign/core/Badge";
import { useI18n } from "@/design-system/i18n";
import type { TradingMode } from "@/lib/schemas";

export function TradingModeBadge({ mode }: { mode: TradingMode | null }) {
  const { messages } = useI18n();
  const variants = { live: "error", paper: "warning", backtest: "info", connecting: "neutral" } as const;
  const key = mode ?? "connecting";
  return (
    <span data-testid="trading-mode-badge">
      <Badge variant={variants[key]} label={messages.tradingMode[key]} />
    </span>
  );
}
