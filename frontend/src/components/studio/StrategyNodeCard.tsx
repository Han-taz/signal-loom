"use client";

import { Handle, Position, type NodeProps } from "@xyflow/react";

import { Badge } from "@/components/ui";
import { useI18n, type Messages } from "@/design-system/i18n";
import type { StrategyFlowNode } from "@/lib/workflow-graph";
import type { NodeCategory } from "@/lib/workflow-schemas";

function badgeToneForCategory(
  category: NodeCategory,
): "paper" | "backtest" | "success" | "danger" | "neutral" | "profit" {
  switch (category) {
    case "data":
      return "backtest";
    case "indicator":
      return "neutral";
    case "signal":
      return "paper";
    case "sizing":
      return "success";
    case "execution":
      return "profit";
    case "rebalance":
      return "success";
  }
}

export function summarizeConfig(config: Record<string, unknown>, messages: Messages): string {
  const { workspace } = messages;
  if (typeof config.indicator === "string" && config.period !== undefined) {
    const labels: Record<string, string> = {
      momentum_pct: workspace.momentum,
      bollinger_pct_b: "BB %B",
      bollinger_upper: "BB Upper",
      bollinger_lower: "BB Lower",
      macd_hist: "MACD Hist",
      donchian_high: "Donchian H",
      donchian_low: "Donchian L",
      drawdown_pct: "Drawdown%",
      disparity_pct: "Disparity%",
      atr_pct: "ATR%",
    };
    const name = labels[config.indicator] ?? config.indicator.toUpperCase();
    return `${name} (${String(config.period)})`;
  }
  if (
    typeof config.symbol === "object" &&
    config.symbol !== null &&
    "exchange" in config.symbol &&
    "ticker" in config.symbol
  ) {
    const sym = config.symbol as { exchange?: unknown; ticker?: unknown };
    return `${String(sym.exchange ?? "")}:${String(sym.ticker ?? "")}`;
  }
  if (typeof config.operator === "string") {
    const rhs =
      typeof config.right_node_id === "string"
        ? config.right_node_id
        : String(config.threshold ?? "");
    const operators: Record<string, string> = { gt: ">", gte: "≥", lt: "<", lte: "≤", crosses_above: workspace.above, crosses_below: workspace.below };
    return `${String(config.left_node_id ?? "")} ${operators[config.operator] ?? config.operator} ${rhs}`;
  }
  if (typeof config.prompt === "string") {
    const conf = String(config.min_confidence ?? "0.60");
    const model = typeof config.model === "string" && config.model.trim() ? ` · ${config.model.trim()}` : "";
    return `AI ≥ ${conf}${model}`;
  }
  if (typeof config.sizing_mode === "string") {
    return config.sizing_mode === "fixed_qty"
      ? `${workspace.fixed} · ${String(config.fixed_quantity ?? "")}`
      : `${workspace.fraction} · ${String(config.equity_fraction ?? "")}`;
  }
  if (typeof config.order_kind === "string" && !("target_weights" in config)) {
    return config.order_kind === "limit" ? messages.orderKind.limit : messages.orderKind.market;
  }
  if (
    typeof config.target_weights === "object" &&
    config.target_weights !== null
  ) {
    const entries = Object.entries(
      config.target_weights as Record<string, unknown>,
    );
    return entries.map(([k, v]) => `${k.split(":")[1] ?? k}:${String(v)}`).join(" ");
  }
  return "—";
}

export function StrategyNodeCard({
  id,
  data,
  selected,
}: NodeProps<StrategyFlowNode>) {
  const { messages } = useI18n();
  const categoryLabel = messages.studio.categories[data.category];

  return (
    <div
      className={`w-[210px] rounded-lg border bg-surface px-3 py-2.5 shadow-sm transition-colors ${
        selected
          ? "border-ring ring-2 ring-ring"
          : "border-border-strong hover:border-accent"
      }`}
    >
      <Handle
        id="in"
        type="target"
        position={Position.Left}
        className="!h-2.5 !w-2.5 !border-border-strong !bg-accent"
      />

      <div className="flex items-center justify-between gap-2">
        <Badge tone={badgeToneForCategory(data.category)}>
          {categoryLabel}
        </Badge>
        <span className="font-mono text-[11px] text-muted-foreground">
          {data.nodeType}
        </span>
      </div>

      <p className="mt-1.5 font-mono text-sm font-semibold text-foreground">
        {id}
      </p>
      <p className="mt-0.5 truncate font-mono text-xs text-muted-foreground">
        {summarizeConfig(data.config, messages)}
      </p>

      <Handle
        id="out"
        type="source"
        position={Position.Right}
        className="!h-2.5 !w-2.5 !border-border-strong !bg-accent"
      />
    </div>
  );
}
