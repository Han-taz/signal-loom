"use client";

import { Handle, Position, useUpdateNodeInternals, type NodeProps } from "@xyflow/react";
import { CircleAlert, Plus, TriangleAlert } from "lucide-react";
import { createContext, useContext, useEffect, useRef } from "react";

import { Badge } from "@/components/ui";
import { useI18n, type Messages } from "@/design-system/i18n";
import { percent } from "@/lib/format";
import { DecimalStringSchema } from "@/lib/schemas";
import { BUILTIN_BLOCKS, localized, type BlockCatalog } from "@/lib/workflow-blocks";
import type { StrategyFlowNode } from "@/lib/workflow-graph";
import type { Issue } from "@/lib/workflow-validate";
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

export interface CanvasContextValue {
  readonly catalog: BlockCatalog;
  readonly issues: readonly Issue[];
  /** Opens the palette with blocks that can follow this one. Null when none can. */
  readonly onAddAfter: ((nodeId: string) => void) | null;
  readonly canAddAfter: (nodeType: string) => boolean;
}

/** Shared by all cards, so nothing about the editor leaks into saved node data. */
export const CanvasContext = createContext<CanvasContextValue>({
  catalog: BUILTIN_BLOCKS, issues: [], onAddAfter: null, canAddAfter: () => false,
});

const fractionText = (value: unknown) => {
  const parsed = DecimalStringSchema.safeParse(value);
  return parsed.success ? percent(parsed.data) : "?";
};

export function summarizeConfig(config: Record<string, unknown>, messages: Messages): string {
  const { workspace, studio: { blocks } } = messages;
  if (Array.isArray(config.source_node_ids)) {
    return `${config.operator === "or" ? blocks.any : blocks.all} · ${config.source_node_ids.join(", ") || "—"}`;
  }
  const limits = ([["stop_loss_pct", blocks.stopLoss], ["take_profit_pct", blocks.takeProfit], ["trailing_stop_pct", blocks.trailing]] as const)
    .filter(([key]) => config[key] !== undefined && config[key] !== null)
    .map(([key, label]) => `${label} ${fractionText(config[key])}`);
  if (limits.length) return limits.join(" · ");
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
  if (config.sizing_mode === "tranche_of_equity") {
    return `${blocks.tranche} · ${fractionText(config.tranche_fraction)} → ${fractionText(config.max_equity_fraction)}`;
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
  const { locale, messages } = useI18n();
  const ko = locale === "ko";
  const { catalog, issues, onAddAfter, canAddAfter } = useContext(CanvasContext);
  const updateNodeInternals = useUpdateNodeInternals();
  const block = catalog.get(data.nodeType);
  const inputs = block?.inputs ?? [];
  // Handles can change once the server catalog arrives; the canvas caches their positions.
  const handles = inputs.map(({ port }) => port).join();
  const measured = useRef(handles);
  useEffect(() => {
    if (measured.current === handles) return;
    measured.current = handles;
    updateNodeInternals(id);
  }, [handles, id, updateNodeInternals]);

  const own = issues.filter(({ nodeId }) => nodeId === id);
  const main = own.find(({ severity }) => severity === "error") ?? own[0];
  const category = block?.category ?? data.category;
  const title = block ? localized(block.label, ko) : data.nodeType;
  const tone = main?.severity === "error" ? "border-danger-border"
    : main ? "border-warning-border" : "border-border-strong hover:border-accent";
  const handleClass = "!h-3.5 !w-3.5 !border-border-strong !bg-accent";

  return (
    <div
      data-testid={`node-${id}`}
      className={`relative w-[220px] rounded-lg border bg-surface px-3 py-2.5 shadow-sm transition-colors ${
        selected ? "border-ring ring-2 ring-ring" : tone
      }`}
    >
      {inputs.map(({ port }, index) => (
        <Handle key={port} id={port} type="target" position={Position.Left} className={handleClass}
          style={{ top: `${((index + 1) * 100) / (inputs.length + 1)}%` }}>
          {inputs.length > 1 && (
            <span className="pointer-events-none absolute top-1/2 right-4 -translate-y-1/2 text-[10px] whitespace-nowrap text-muted-foreground">
              {messages.studio.blocks.ports[port] ?? port}
            </span>
          )}
        </Handle>
      ))}
      {/* Lets a stray line into an input-less block stay visible, so it can be deleted. */}
      {!inputs.length && (
        <Handle id="in" type="target" position={Position.Left} isConnectable={false} className="!opacity-0" />
      )}

      <Badge tone={badgeToneForCategory(category)}>{messages.studio.categories[category]}</Badge>
      <p className="mt-1.5 text-sm font-semibold text-foreground">{title}</p>
      <p className="truncate font-mono text-[11px] text-muted-foreground">{id}</p>
      <p className="mt-0.5 truncate text-xs text-foreground" title={summarizeConfig(data.config, messages)}>
        {summarizeConfig(data.config, messages)}
      </p>
      {main && (
        <p data-testid={`node-issue-${id}`} data-severity={main.severity}
          className={`mt-1.5 flex items-start gap-1 text-xs ${main.severity === "error" ? "text-danger-text" : "text-warning-text"}`}>
          {main.severity === "error"
            ? <CircleAlert size={13} className="mt-0.5 shrink-0" aria-hidden />
            : <TriangleAlert size={13} className="mt-0.5 shrink-0" aria-hidden />}
          <span className="line-clamp-3">
            {localized(main.text, ko)}{own.length > 1 && ` (+${own.length - 1})`}
          </span>
        </p>
      )}

      <Handle id="out" type="source" position={Position.Right} className={handleClass} />
      {onAddAfter && canAddAfter(data.nodeType) && (
        <button type="button" data-testid={`add-after-${id}`}
          aria-label={`${messages.studio.blocks.addAfter}: ${id}`} title={messages.studio.blocks.addAfter}
          className="nodrag nopan absolute -right-9 top-1/2 grid size-6 -translate-y-1/2 place-items-center rounded-full border border-border-strong bg-surface text-foreground hover:border-accent hover:bg-surface-elevated focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none"
          onClick={(event) => {
            event.stopPropagation();
            onAddAfter(id);
          }}>
          <Plus size={14} aria-hidden />
        </button>
      )}
    </div>
  );
}
