/** Reads of the quant API that the rule editor needs. Contract: docs/subsystems/quant-analysis.md. */
import { z } from "zod";

import type { SignalLoomApiClient } from "@/lib/api";
import { DecimalStringSchema, OrderSideSchema, SymbolSchema } from "@/lib/schemas";
import type { WorkflowGraph } from "@/lib/workflow-schemas";

export const StrategyPreviewSchema = z.object({
  first_day: z.string(),
  last_day: z.string(),
  sessions: z.number().int().nonnegative(),
  conditions: z.array(z.object({
    node_id: z.string(),
    ready_days: z.number().int().nonnegative(),
    matched_days: z.number().int().nonnegative(),
    last_matched_day: z.string().nullable(),
  })),
  trades: z.array(z.object({
    day: z.string(),
    symbol: SymbolSchema,
    side: OrderSideSchema,
    quantity: DecimalStringSchema,
    price: DecimalStringSchema,
  })),
  rejections: z.array(z.object({ day: z.string(), symbol: SymbolSchema, side: OrderSideSchema, reason: z.string() })),
  warnings: z.array(z.string()),
});
export type StrategyPreview = z.infer<typeof StrategyPreviewSchema>;

export const FormulaCheckSchema = z.object({
  ok: z.boolean(),
  canonical: z.string().nullable(),
  warm_up: z.number().int().nullable(),
  error: z.object({ code: z.string(), position: z.number().int(), message: z.string() }).nullable(),
});
export type FormulaCheck = z.infer<typeof FormulaCheckSchema>;

export const RankPreviewSchema = z.object({
  period_start: z.string(),
  ranked_on: z.string().nullable(),
  symbols: z.array(z.object({
    symbol: SymbolSchema,
    rank: z.number().int().nullable(),
    score: DecimalStringSchema.nullable(),
    values: z.array(DecimalStringSchema),
    target_weight: DecimalStringSchema.nullable(),
    excluded: z.enum(["no_bars", "short_history", "negative_momentum"]).nullable(),
  })),
  warnings: z.array(z.string()),
});
export type RankPreview = z.infer<typeof RankPreviewSchema>;

const post = (body: unknown, signal?: AbortSignal): RequestInit => ({ method: "POST", body: JSON.stringify(body), signal });

export function previewStrategy(client: SignalLoomApiClient, workflow: WorkflowGraph, signal?: AbortSignal): Promise<StrategyPreview> {
  return client.request("/api/v1/quant/preview", StrategyPreviewSchema, post({ workflow }, signal));
}

export function checkFormula(client: SignalLoomApiClient, expression: string, signal?: AbortSignal): Promise<FormulaCheck> {
  return client.request("/api/v1/quant/formula/check", FormulaCheckSchema, post({ expression }, signal));
}

export function previewRank(client: SignalLoomApiClient, config: Record<string, unknown>, signal?: AbortSignal): Promise<RankPreview> {
  return client.request("/api/v1/quant/rank/preview", RankPreviewSchema, post({ config }, signal));
}
