import { z } from "zod";

import {
  CurrencySchema,
  DecimalStringSchema,
  SymbolSchema,
} from "@/lib/schemas";
import {
  BacktestConfigSchema,
  ExecutionPolicySchema,
  OHLCVBarSchema,
  WorkflowGraphSchema,
} from "@/lib/workflow-schemas";

export const IndicatorKindSchema = z.enum([
  "sma",
  "ema",
  "rsi",
  "momentum_pct",
  "bollinger_upper",
  "bollinger_lower",
  "bollinger_pct_b",
  "macd_hist",
  "donchian_high",
  "donchian_low",
  "drawdown_pct",
  "disparity_pct",
  "atr_pct",
]);
export type IndicatorKind = z.infer<typeof IndicatorKindSchema>;

export const CompareOpSchema = z.enum([
  "gt",
  "gte",
  "lt",
  "lte",
  "crosses_above",
  "crosses_below",
]);
export type CompareOp = z.infer<typeof CompareOpSchema>;

export const IndicatorConditionSpecSchema = z.object({
  kind: z.enum(["indicator_threshold", "indicator_cross", "price_vs_indicator"]),
  indicator: IndicatorKindSchema,
  period: z.number().int().min(2).max(250),
  secondary_indicator: IndicatorKindSchema.nullable().optional(),
  secondary_period: z.number().int().min(2).max(250).nullable().optional(),
  operator: CompareOpSchema,
  threshold: DecimalStringSchema.nullable().optional(),
});
export type IndicatorConditionSpec = z.infer<typeof IndicatorConditionSpecSchema>;

export const EntryRuleSpecSchema = z.object({
  logic: z.enum(["all", "any"]).default("all"),
  conditions: z.array(IndicatorConditionSpecSchema).min(1).max(4),
});
export type EntryRuleSpec = z.infer<typeof EntryRuleSpecSchema>;

export const RegimeFilterSpecSchema = z.object({
  benchmark_symbol: SymbolSchema,
  indicator: z.enum(["sma", "ema"]).default("sma"),
  period: z.number().int().min(20).max(250).default(200),
  operator: z.enum(["gt", "gte"]).default("gt"),
  on_fail: z.enum(["pause_buys", "exit_all"]).default("pause_buys"),
});
export type RegimeFilterSpec = z.infer<typeof RegimeFilterSpecSchema>;

export const ExitRuleSpecSchema = z.object({
  signal_exit: IndicatorConditionSpecSchema.nullable().optional(),
  exit_on_entry_false: z.boolean().default(false),
});
export type ExitRuleSpec = z.infer<typeof ExitRuleSpecSchema>;

export const PositionGuardSpecSchema = z.object({
  stop_loss_pct: DecimalStringSchema.nullable().optional(),
  take_profit_pct: DecimalStringSchema.nullable().optional(),
  trailing_stop_pct: DecimalStringSchema.nullable().optional(),
  reentry_cooldown_bars: z.number().int().min(0).max(30).default(3),
});
export type PositionGuardSpec = z.infer<typeof PositionGuardSpecSchema>;

export const SizingSpecSchema = z.object({
  mode: z
    .enum(["percent_of_equity", "tranche_of_equity", "fixed_qty"])
    .default("percent_of_equity"),
  equity_fraction: DecimalStringSchema.nullable().optional(),
  tranche_fraction: DecimalStringSchema.nullable().optional(),
  max_equity_fraction: DecimalStringSchema.nullable().optional(),
  min_drop_between_tranches_pct: DecimalStringSchema.default("0.05"),
  fixed_quantity: DecimalStringSchema.nullable().optional(),
});
export type SizingSpec = z.infer<typeof SizingSpecSchema>;

export const AIGuardSpecSchema = z.object({
  enabled: z.boolean().default(false),
  model: z.string().max(128).default(""),
  prompt: z.string().min(1).max(400),
  min_confidence: DecimalStringSchema.default("0.65"),
  non_inverting: z.literal(true).default(true),
});
export type AIGuardSpec = z.infer<typeof AIGuardSpecSchema>;

export const StrategySpecSchema = z.object({
  schema_version: z.literal(1).default(1),
  id: z.string().regex(/^[a-z0-9][a-z0-9-]{1,62}$/),
  name: z.string().min(1).max(120),
  description: z.string().max(500).default(""),
  symbol: SymbolSchema,
  execution_policy: ExecutionPolicySchema.default("APPROVAL_REQUIRED"),
  order_kind: z.enum(["market", "limit"]).default("limit"),
  entry: EntryRuleSpecSchema,
  regime_filter: RegimeFilterSpecSchema.nullable().optional(),
  exit: ExitRuleSpecSchema.nullable().optional(),
  position_guard: PositionGuardSpecSchema.nullable().optional(),
  sizing: SizingSpecSchema,
  ai_guard: AIGuardSpecSchema.nullable().optional(),
});
export type StrategySpec = z.infer<typeof StrategySpecSchema>;

export const StrategyDnaDiffItemSchema = z.object({
  field: z.string(),
  label_ko: z.string(),
  before: z.string(),
  after: z.string(),
});
export type StrategyDnaDiffItem = z.infer<typeof StrategyDnaDiffItemSchema>;

export const StrategyDnaPresetSuggestionSchema = z.object({
  label_ko: z.string(),
  prompt: z.string(),
});
export type StrategyDnaPresetSuggestion = z.infer<
  typeof StrategyDnaPresetSuggestionSchema
>;

export const StrategyDnaCompileResponseSchema = z.object({
  status: z.enum(["compiled", "preset_suggestions"]),
  source: z.enum(["llm", "rule_fallback"]),
  spec: StrategySpecSchema.nullable().default(null),
  graph: WorkflowGraphSchema.nullable().default(null),
  summary_ko: z.string().default(""),
  warnings: z.array(z.string()).default([]),
  diff: z.array(StrategyDnaDiffItemSchema).default([]),
  required_warmup_bars: z.number().int().nonnegative().default(0),
  suggestions: z.array(StrategyDnaPresetSuggestionSchema).default([]),
});
export type StrategyDnaCompileResponse = z.infer<
  typeof StrategyDnaCompileResponseSchema
>;

export const RobustnessGradeSchema = z.enum([
  "robust",
  "caution",
  "overfit_risk",
]);
export type RobustnessGrade = z.infer<typeof RobustnessGradeSchema>;

export const PerturbationOutcomeSchema = z.object({
  label: z.string(),
  total_return_pct: DecimalStringSchema,
  max_drawdown_pct: DecimalStringSchema,
  total_fills: z.number().int().nonnegative(),
  passed: z.boolean(),
});
export type PerturbationOutcome = z.infer<typeof PerturbationOutcomeSchema>;

export const SuggestedRefinementSchema = z.object({
  label_ko: z.string(),
  instruction: z.string(),
  reason_ko: z.string(),
});
export type SuggestedRefinement = z.infer<typeof SuggestedRefinementSchema>;

export const RobustnessReportSchema = z.object({
  spec_id: z.string(),
  symbol: SymbolSchema,
  currency: CurrencySchema,
  data_source: z.enum(["broker", "cache", "sample"]),
  evaluated_bars: z.number().int().nonnegative(),
  warmup_bars: z.number().int().nonnegative(),
  grade: RobustnessGradeSchema,
  full_return_pct: DecimalStringSchema,
  full_max_drawdown_pct: DecimalStringSchema,
  full_total_fills: z.number().int().nonnegative(),
  full_closed_trades: z.number().int().nonnegative(),
  full_win_rate_pct: DecimalStringSchema,
  in_sample_return_pct: DecimalStringSchema,
  in_sample_max_drawdown_pct: DecimalStringSchema,
  in_sample_fills: z.number().int().nonnegative(),
  out_of_sample_return_pct: DecimalStringSchema,
  out_of_sample_max_drawdown_pct: DecimalStringSchema,
  out_of_sample_fills: z.number().int().nonnegative(),
  benchmark_return_pct: DecimalStringSchema,
  benchmark_max_drawdown_pct: DecimalStringSchema,
  excess_return_vs_benchmark_pct: DecimalStringSchema,
  perturbation_outcomes: z.array(PerturbationOutcomeSchema),
  perturbation_pass_ratio: DecimalStringSchema,
  diagnostics_ko: z.array(z.string()),
  suggested_refinements: z.array(SuggestedRefinementSchema),
  evaluated_at_utc: z.string(),
});
export type RobustnessReport = z.infer<typeof RobustnessReportSchema>;

export const StrategyDnaContextFillSchema = z.object({
  date: z.string().nullable().optional(),
  side: z.enum(["buy", "sell"]).nullable().optional(),
  price: DecimalStringSchema.nullable().optional(),
  realized_pnl: DecimalStringSchema.nullable().optional(),
});
export type StrategyDnaContextFill = z.infer<typeof StrategyDnaContextFillSchema>;

export const StrategyDnaCompileRequestSchema = z.object({
  prompt: z.string().min(1).max(1000),
  model: z.string().max(128).nullable().optional(),
});
export type StrategyDnaCompileRequest = z.infer<
  typeof StrategyDnaCompileRequestSchema
>;

export const StrategyDnaRefineRequestSchema = z.object({
  current_spec: StrategySpecSchema,
  instruction: z.string().min(1).max(500),
  context_fill: StrategyDnaContextFillSchema.nullable().optional(),
  model: z.string().max(128).nullable().optional(),
});
export type StrategyDnaRefineRequest = z.infer<
  typeof StrategyDnaRefineRequestSchema
>;

export const StrategyDnaVerifyRequestSchema = z.object({
  spec: StrategySpecSchema,
  bars: z.array(OHLCVBarSchema).nullable().optional(),
  config: BacktestConfigSchema.optional(),
  data_source: z.enum(["broker", "cache", "sample"]).nullable().optional(),
});
export type StrategyDnaVerifyRequest = z.infer<
  typeof StrategyDnaVerifyRequestSchema
>;
