import { z } from "zod";

import {
  CurrencySchema,
  DecimalStringSchema,
  OrderSideSchema,
  PositionSchema,
  SymbolSchema,
  TradingModeSchema,
} from "@/lib/schemas";
import { ExecutionPolicySchema, StrategyScheduleSchema } from "@/lib/workflow-schemas";

export const ShadowArenaStatusSchema = z.enum(["active", "paused", "archived"]);
export type ShadowArenaStatus = z.infer<typeof ShadowArenaStatusSchema>;

export const ShadowEntryStatusSchema = z.enum([
  "active",
  "graduated",
  "promoted",
  "withdrawn",
  "invalidated_edited",
]);
export type ShadowEntryStatus = z.infer<typeof ShadowEntryStatusSchema>;

export const GraduationGatePolicySchema = z.object({
  min_trading_days: z.number().int().min(1),
  max_drawdown_pct: DecimalStringSchema,
  min_closed_trades: z.number().int().min(0),
  min_net_return_pct: DecimalStringSchema,
  require_beat_benchmark: z.boolean(),
});
export type GraduationGatePolicy = z.infer<typeof GraduationGatePolicySchema>;

export const GateCheckResultSchema = z.object({
  gate_id: z.string().min(1),
  label_ko: z.string().min(1),
  required: z.boolean(),
  passed: z.boolean(),
  observed: DecimalStringSchema.nullable(),
  threshold: DecimalStringSchema.nullable(),
  detail: z.string(),
});
export type GateCheckResult = z.infer<typeof GateCheckResultSchema>;

export const GraduationEvaluationSchema = z.object({
  eligible: z.boolean(),
  required_passed_count: z.number().int().min(0),
  required_total_count: z.number().int().min(1),
  trading_days_observed: z.number().int().min(0),
  min_trading_days: z.number().int().min(1),
  checks: z.array(GateCheckResultSchema),
  blocking_reasons: z.array(z.string()),
  benchmark_alpha_pct: DecimalStringSchema.nullable(),
});
export type GraduationEvaluation = z.infer<typeof GraduationEvaluationSchema>;

export const ShadowArenaSchema = z.object({
  arena_id: z.string().min(1),
  name: z.string().min(1),
  description: z.string(),
  currency: CurrencySchema,
  initial_cash_krw: DecimalStringSchema,
  initial_cash_usd: DecimalStringSchema,
  benchmark_symbol: SymbolSchema.nullable(),
  tick_interval_seconds: z.number().int().min(10),
  policy: GraduationGatePolicySchema,
  status: ShadowArenaStatusSchema,
  last_tick_at_utc: z.string().datetime({ offset: true }).nullable(),
  last_tick_id: z.string().nullable(),
  created_at_utc: z.string().datetime({ offset: true }),
  updated_at_utc: z.string().datetime({ offset: true }),
});
export type ShadowArena = z.infer<typeof ShadowArenaSchema>;
export const ShadowArenaListSchema = z.array(ShadowArenaSchema);

export const ShadowFillRecordSchema = z.object({
  fill_id: z.string().min(1),
  entry_id: z.string().min(1),
  arena_id: z.string().min(1),
  tick_id: z.string().min(1),
  broker_order_id: z.string().min(1),
  idempotency_key: z.string().min(16),
  symbol: SymbolSchema,
  side: OrderSideSchema,
  quantity: DecimalStringSchema,
  fill_price: DecimalStringSchema,
  commission: DecimalStringSchema,
  tax: DecimalStringSchema,
  slippage_cost: DecimalStringSchema,
  realized_pnl: DecimalStringSchema.nullable(),
  filled_at_utc: z.string().datetime({ offset: true }),
});
export type ShadowFillRecord = z.infer<typeof ShadowFillRecordSchema>;

export const ShadowEquityPointSchema = z.object({
  tick_id: z.string().min(1),
  entry_id: z.string().min(1),
  trading_date: z.string().min(8),
  timestamp_utc: z.string().datetime({ offset: true }),
  equity_krw: DecimalStringSchema,
  equity_usd: DecimalStringSchema,
  cash_krw: DecimalStringSchema,
  cash_usd: DecimalStringSchema,
  drawdown_pct: DecimalStringSchema,
  net_return_pct: DecimalStringSchema,
});
export type ShadowEquityPoint = z.infer<typeof ShadowEquityPointSchema>;

export const ShadowEvidenceSnapshotSchema = z.object({
  tick_id: z.string().min(1),
  arena_id: z.string().min(1),
  evidence_hash: z.string().min(16),
  as_of_utc: z.string().datetime({ offset: true }),
  symbols: z.array(SymbolSchema),
  quotes: z.record(z.string(), DecimalStringSchema),
  bar_dates: z.record(z.string(), z.string()),
  created_at_utc: z.string().datetime({ offset: true }),
});
export type ShadowEvidenceSnapshot = z.infer<typeof ShadowEvidenceSnapshotSchema>;

export const ShadowEntryViewSchema = z.object({
  entry_id: z.string().min(1),
  arena_id: z.string().min(1),
  workflow_id: z.string().min(1),
  workflow_name: z.string().min(1),
  is_benchmark: z.boolean(),
  rank: z.number().int().min(1).nullable(),
  status: ShadowEntryStatusSchema,
  enrolled_graph_hash: z.string().min(8),
  live_graph_hash: z.string().nullable(),
  version_intact: z.boolean(),
  cash_krw: DecimalStringSchema,
  cash_usd: DecimalStringSchema,
  equity_krw: DecimalStringSchema,
  equity_usd: DecimalStringSchema,
  peak_equity_krw: DecimalStringSchema,
  peak_equity_usd: DecimalStringSchema,
  net_return_pct: DecimalStringSchema,
  benchmark_alpha_pct: DecimalStringSchema.nullable(),
  max_drawdown_pct: DecimalStringSchema,
  trading_days_observed: z.number().int().min(0),
  total_fills: z.number().int().min(0),
  closed_trades: z.number().int().min(0),
  winning_trades: z.number().int().min(0),
  win_rate_pct: DecimalStringSchema,
  halt_count: z.number().int().min(0),
  positions: z.array(PositionSchema),
  equity_curve: z.array(ShadowEquityPointSchema),
  graduation: GraduationEvaluationSchema,
  promoted_schedule_id: z.string().nullable(),
  enrolled_at_utc: z.string().datetime({ offset: true }),
  graduated_at_utc: z.string().datetime({ offset: true }).nullable(),
  promoted_at_utc: z.string().datetime({ offset: true }).nullable(),
  updated_at_utc: z.string().datetime({ offset: true }),
});
export type ShadowEntryView = z.infer<typeof ShadowEntryViewSchema>;

export const ShadowLeaderboardResponseSchema = z.object({
  arena: ShadowArenaSchema,
  entries: z.array(ShadowEntryViewSchema),
  benchmark: ShadowEntryViewSchema.nullable(),
  latest_evidence: ShadowEvidenceSnapshotSchema.nullable(),
  recent_fills: z.array(ShadowFillRecordSchema),
});
export type ShadowLeaderboardResponse = z.infer<typeof ShadowLeaderboardResponseSchema>;

export const TickShadowArenaResponseSchema = z.object({
  arena_id: z.string().min(1),
  tick_id: z.string().min(1),
  as_of_utc: z.string().datetime({ offset: true }),
  skipped_idempotent: z.boolean(),
  skipped_market_closed: z.boolean(),
  evidence_hash: z.string().nullable(),
  entries_processed: z.number().int().min(0),
  fills_recorded: z.number().int().min(0),
  newly_graduated_entry_ids: z.array(z.string()),
  invalidated_entry_ids: z.array(z.string()),
});
export type TickShadowArenaResponse = z.infer<typeof TickShadowArenaResponseSchema>;

export const PromoteShadowEntryRequestSchema = z.object({
  confirm: z.boolean(),
  target_policy: ExecutionPolicySchema.default("APPROVAL_REQUIRED"),
  schedule_name: z.string().min(1).max(128).optional(),
  interval_seconds: z.number().int().min(10).max(86400).optional(),
  market_hours_only: z.boolean().optional(),
  enable_schedule: z.boolean().optional(),
  confirm_outside_trading: z.boolean().optional(),
});
export type PromoteShadowEntryRequest = z.infer<typeof PromoteShadowEntryRequestSchema>;

export const PromoteShadowEntryResponseSchema = z.object({
  entry: ShadowEntryViewSchema,
  schedule: StrategyScheduleSchema,
  trading_mode: TradingModeSchema,
  message: z.string(),
});
export type PromoteShadowEntryResponse = z.infer<typeof PromoteShadowEntryResponseSchema>;
