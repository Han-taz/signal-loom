import { z } from "zod";

import {
  CurrencySchema,
  DecimalStringSchema,
  SymbolSchema,
} from "@/lib/schemas";

/**
 * Python writes small decimals in scientific notation, for example "0E-8" for an unchanged
 * price. Expand it exactly, because one rejected value discards the whole briefing.
 */
export const WireDecimalSchema = z
  .string()
  .transform((raw) => {
    const match = /^(-?)(\d+)(?:\.(\d+))?E([+-]?\d{1,2})$/i.exec(raw);
    if (!match) return raw;
    const [, sign, whole = "", fraction = "", exponent] = match;
    const point = whole.length + Number(exponent);
    const digits = `${whole}${fraction}`.padEnd(point, "0");
    const padded = point > 0 ? digits : digits.padStart(digits.length - point + 1, "0");
    const split = Math.max(point, 1);
    const tail = padded.slice(split);
    return `${sign}${padded.slice(0, split)}${tail ? `.${tail}` : ""}`;
  })
  .pipe(DecimalStringSchema);

export const RadarSignalKindSchema = z.enum([
  "rsi_oversold",
  "dip_pullback",
  "turtle_breakout",
  "bollinger_bounce",
  "disparity_oversold",
  "macd_turn",
  "us_kr_spillover",
]);
export type RadarSignalKind = z.infer<typeof RadarSignalKindSchema>;

export const RadarMarketFilterSchema = z.enum(["all", "kr", "us", "spillover"]);
export type RadarMarketFilter = z.infer<typeof RadarMarketFilterSchema>;

export const RadarScanScopeSchema = z.enum(["tier1", "kr", "us", "full"]);
export type RadarScanScope = z.infer<typeof RadarScanScopeSchema>;

export const RadarScanStatusSchema = z.enum([
  "idle",
  "running",
  "completed",
  "degraded_rate_limit",
  "degraded_error",
]);
export type RadarScanStatus = z.infer<typeof RadarScanStatusSchema>;

export const RadarDirectionSchema = z.enum(["bullish", "bearish", "watch"]);
export type RadarDirection = z.infer<typeof RadarDirectionSchema>;

export const BellwetherQuoteSchema = z.object({
  symbol: SymbolSchema,
  name_ko: z.string().min(1),
  name_en: z.string().min(1),
  latest_close: WireDecimalSchema,
  change_1d_pct: WireDecimalSchema,
  bar_timestamp_utc: z.string().datetime({ offset: true }),
  theme_ko: z.string().default(""),
});
export type BellwetherQuote = z.infer<typeof BellwetherQuoteSchema>;

export const RadarSignalSchema = z.object({
  evidence_hash: z.string().min(16).max(64),
  symbol: SymbolSchema,
  name_ko: z.string().min(1),
  name_en: z.string().min(1),
  sector_ko: z.string().default(""),
  market: z.enum(["kr", "us"]),
  signal_kind: RadarSignalKindSchema,
  direction: RadarDirectionSchema,
  score: WireDecimalSchema,
  latest_close: WireDecimalSchema,
  change_1d_pct: WireDecimalSchema,
  headline_ko: z.string().min(1),
  explanation_ko: z.string().min(1),
  recommended_technique: z.string().min(1),
  spillover_source_symbol: SymbolSchema.nullable().default(null),
  is_stale: z.boolean().default(false),
  latest_bar_date: z.string().default(""),
});
export type RadarSignal = z.infer<typeof RadarSignalSchema>;

export const RadarScanSummarySchema = z.object({
  scan_id: z.string().min(1),
  scope: RadarScanScopeSchema,
  status: RadarScanStatusSchema,
  started_at_utc: z.string().datetime({ offset: true }),
  completed_at_utc: z.string().datetime({ offset: true }).nullable().default(null),
  symbols_targeted: z.number().int().nonnegative(),
  symbols_scored: z.number().int().nonnegative(),
  symbols_skipped: z.number().int().nonnegative(),
  signals_found: z.number().int().nonnegative(),
  cache_hits: z.number().int().nonnegative(),
  broker_fetches: z.number().int().nonnegative(),
  rate_limited: z.boolean().default(false),
  error_message: z.string().default(""),
});
export type RadarScanSummary = z.infer<typeof RadarScanSummarySchema>;

export const RadarBriefingResponseSchema = z.object({
  generated_at_utc: z.string().datetime({ offset: true }),
  scan: RadarScanSummarySchema.nullable().default(null),
  is_scanning: z.boolean().default(false),
  progress: z.object({
    scope: RadarScanScopeSchema,
    done: z.number().int().nonnegative(),
    total: z.number().int().nonnegative(),
    /** Null until enough symbols were read to tell. */
    eta_seconds: z.number().int().nonnegative().nullable(),
  }).nullable().default(null),
  bellwethers: z.array(BellwetherQuoteSchema).default([]),
  signals: z.array(RadarSignalSchema).default([]),
  total_signals: z.number().int().nonnegative().default(0),
});
export type RadarBriefingResponse = z.infer<typeof RadarBriefingResponseSchema>;

export const RadarScanTriggerResponseSchema = z.object({
  accepted: z.boolean(),
  coalesced: z.boolean(),
  scope: RadarScanScopeSchema,
  message: z.string().default(""),
});
export type RadarScanTriggerResponse = z.infer<
  typeof RadarScanTriggerResponseSchema
>;

export const RadarBriefingDeliveryResultSchema = z.object({
  sent: z.boolean(),
  channel_count: z.number().int().nonnegative().default(0),
  signals_included: z.number().int().nonnegative().default(0),
  message: z.string().default(""),
});
export type RadarBriefingDeliveryResult = z.infer<
  typeof RadarBriefingDeliveryResultSchema
>;

export const IndicatorReadingSchema = z.object({
  node_id: z.string(),
  indicator: z.string(),
  period: z.number().int().positive(),
  value: WireDecimalSchema.nullable().default(null),
  previous_value: WireDecimalSchema.nullable().default(null),
});
export type IndicatorReading = z.infer<typeof IndicatorReadingSchema>;

export const ConditionEvaluationSchema = z.object({
  node_id: z.string(),
  left_label: z.string(),
  operator: z.enum([
    "gt",
    "gte",
    "lt",
    "lte",
    "crosses_above",
    "crosses_below",
  ]),
  right_label: z.string(),
  left_value: WireDecimalSchema.nullable().default(null),
  right_value: WireDecimalSchema.nullable().default(null),
  passed: z.boolean(),
  emitted_direction: z.enum(["bullish", "bearish", "neutral"]),
});
export type ConditionEvaluation = z.infer<typeof ConditionEvaluationSchema>;

export const AIEvaluationSchema = z.object({
  node_id: z.string(),
  model: z.string().default(""),
  upstream_direction: z.enum(["bullish", "bearish", "neutral"]),
  raw_direction: z.enum(["bullish", "bearish", "neutral"]).nullable().default(null),
  effective_direction: z.enum(["bullish", "bearish", "neutral"]),
  confidence: WireDecimalSchema,
  min_confidence: WireDecimalSchema,
  guard_outcome: z.enum([
    "confirmed",
    "vetoed_low_confidence",
    "vetoed_non_inverting",
    "vetoed_fail_closed",
    "skipped_upstream",
    "backtest_deterministic",
  ]),
  rationale: z.string().default(""),
});
export type AIEvaluation = z.infer<typeof AIEvaluationSchema>;

export const RiskCheckItemSchema = z.object({
  rule_code: z.string(),
  passed: z.boolean(),
  observed: WireDecimalSchema.nullable().default(null),
  limit: WireDecimalSchema.nullable().default(null),
  unit: z.enum(["ratio", "krw", "usd", "qty", "bool", "text"]),
  detail: z.string().default(""),
});
export type RiskCheckItem = z.infer<typeof RiskCheckItemSchema>;

export const PortfolioEvidenceSchema = z.object({
  currency: CurrencySchema,
  cash_available: WireDecimalSchema,
  total_equity: WireDecimalSchema,
  daily_pnl: WireDecimalSchema,
  peak_equity: WireDecimalSchema,
  drawdown_pct: WireDecimalSchema,
  held_qty: WireDecimalSchema.default("0"),
  held_market_value: WireDecimalSchema.default("0"),
  open_order_reserved_cash: WireDecimalSchema.default("0"),
  open_order_symbol_notional: WireDecimalSchema.default("0"),
});
export type PortfolioEvidence = z.infer<typeof PortfolioEvidenceSchema>;

export const EvidenceSnapshotSchema = z.object({
  schema_version: z.literal(1).default(1),
  evidence_hash: z.string().min(16).max(64),
  source_kind: z.enum([
    "workflow_run",
    "radar_scan",
    "shadow_tick",
    "manual_quote",
  ]),
  symbol: SymbolSchema.nullable().default(null),
  latest_close: WireDecimalSchema.nullable().default(null),
  bar_timestamp_utc: z.string().datetime({ offset: true }).nullable().default(null),
  latest_bar_date: z.string().default(""),
  is_stale: z.boolean().default(false),
  stale_reason: z.string().default(""),
  indicators: z.array(IndicatorReadingSchema).default([]),
  conditions: z.array(ConditionEvaluationSchema).default([]),
  ai_evaluation: AIEvaluationSchema.nullable().default(null),
  sizing_target_qty: WireDecimalSchema.nullable().default(null),
  sizing_delta_qty: WireDecimalSchema.nullable().default(null),
  portfolio_state: PortfolioEvidenceSchema.nullable().default(null),
  risk_checks: z.array(RiskCheckItemSchema).default([]),
  market_context: z.record(z.string(), z.string()).default({}),
});
export type EvidenceSnapshot = z.infer<typeof EvidenceSnapshotSchema>;
