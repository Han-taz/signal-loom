import { z } from "zod";

import {
  CurrencySchema,
  DecimalStringSchema,
  OrderSideSchema,
  SymbolSchema,
  TradingModeSchema,
} from "@/lib/schemas";
import { ExecutionPolicySchema } from "@/lib/workflow-schemas";

export const ExecutionChannelSchema = z.enum([
  "scheduler",
  "manual_ui",
  "approval_flow",
  "shadow_arena",
  "radar",
  "backtest",
]);
export type ExecutionChannel = z.infer<typeof ExecutionChannelSchema>;

export const DecisionOutcomeSchema = z.enum([
  "order_submitted",
  "order_filled",
  "order_cancelled",
  "awaiting_approval",
  "approval_declined",
  "approval_expired",
  "dry_run_signal",
  "hold_no_signal",
  "hold_position_unchanged",
  "ai_vetoed",
  "risk_rejected",
  "sleep_mode_capped",
  "sleep_mode_blocked",
  "macro_blackout_blocked",
  "broker_rejected",
  "skipped_market_closed",
  "blocked_kill_switch",
  "halted_error",
]);
export type DecisionOutcome = z.infer<typeof DecisionOutcomeSchema>;

export const ReasonCodeSchema = z.enum([
  "CONDITION_MET",
  "MANUAL_ORDER",
  "CONDITION_NOT_MET",
  "INSUFFICIENT_BARS",
  "ALREADY_AT_TARGET",
  "NO_POSITION_TO_SELL",
  "ZERO_TARGET_QTY",
  "DRIFT_WITHIN_BAND",
  "POSITION_GUARD_STOP_LOSS",
  "POSITION_GUARD_TAKE_PROFIT",
  "POSITION_GUARD_TRAILING_STOP",
  "POSITION_GUARD_COOLDOWN",
  "AI_CONFIRMED",
  "AI_VETO_LOW_CONFIDENCE",
  "AI_VETO_NON_INVERTING",
  "AI_VETO_FAIL_CLOSED",
  "AI_SKIPPED_UPSTREAM",
  "RISK_KILL_SWITCH",
  "RISK_SYMBOL_BLOCKED",
  "RISK_SYMBOL_NOT_WHITELISTED",
  "RISK_MARKET_CLOSED",
  "RISK_ORDER_NOTIONAL",
  "RISK_DAILY_LOSS",
  "RISK_MAX_DRAWDOWN",
  "RISK_INSUFFICIENT_CASH",
  "RISK_SYMBOL_WEIGHT",
  "RISK_OPEN_ORDER_EXPOSURE",
  "RISK_INSUFFICIENT_POSITION",
  "RISK_MISSING_BALANCE",
  "RISK_NON_POSITIVE_EQUITY",
  "SLEEP_MODE_CAPPED",
  "SLEEP_MODE_BLOCKED",
  "MACRO_BLACKOUT_BLOCKED",
  "BROKER_REJECTED",
  "BROKER_UNAVAILABLE",
  "MARKET_CLOSED",
  "KILL_SWITCH_ACTIVE",
  "APPROVAL_QUEUED",
  "APPROVAL_APPROVED",
  "APPROVAL_DECLINED",
  "APPROVAL_EXPIRED",
  "MANUAL_CANCELLED",
  "NODE_TIMEOUT",
  "NODE_ERROR",
]);
export type ReasonCode = z.infer<typeof ReasonCodeSchema>;

export const IndicatorReadingSchema = z.object({
  node_id: z.string(),
  indicator: z.string(),
  period: z.number().int().min(1),
  value: DecimalStringSchema.nullable(),
  previous_value: DecimalStringSchema.nullable(),
});
export type IndicatorReading = z.infer<typeof IndicatorReadingSchema>;

export const ConditionEvaluationSchema = z.object({
  node_id: z.string(),
  left_label: z.string(),
  operator: z.enum(["gt", "gte", "lt", "lte", "crosses_above", "crosses_below"]),
  right_label: z.string(),
  left_value: DecimalStringSchema.nullable(),
  right_value: DecimalStringSchema.nullable(),
  passed: z.boolean(),
  emitted_direction: z.enum(["bullish", "bearish", "neutral"]),
});
export type ConditionEvaluation = z.infer<typeof ConditionEvaluationSchema>;

export const AIEvaluationSchema = z.object({
  node_id: z.string(),
  model: z.string(),
  upstream_direction: z.enum(["bullish", "bearish", "neutral"]),
  raw_direction: z.enum(["bullish", "bearish", "neutral"]).nullable(),
  effective_direction: z.enum(["bullish", "bearish", "neutral"]),
  confidence: DecimalStringSchema,
  min_confidence: DecimalStringSchema,
  guard_outcome: z.enum([
    "confirmed",
    "vetoed_low_confidence",
    "vetoed_non_inverting",
    "vetoed_fail_closed",
    "skipped_upstream",
    "backtest_deterministic",
  ]),
  rationale: z.string(),
});
export type AIEvaluation = z.infer<typeof AIEvaluationSchema>;

export const RiskCheckItemSchema = z.object({
  rule_code: ReasonCodeSchema,
  passed: z.boolean(),
  observed: DecimalStringSchema.nullable(),
  limit: DecimalStringSchema.nullable(),
  unit: z.enum(["ratio", "krw", "usd", "qty", "bool", "text"]),
  detail: z.string(),
});
export type RiskCheckItem = z.infer<typeof RiskCheckItemSchema>;

export const PortfolioEvidenceSchema = z.object({
  currency: CurrencySchema,
  cash_available: DecimalStringSchema,
  total_equity: DecimalStringSchema,
  daily_pnl: DecimalStringSchema,
  peak_equity: DecimalStringSchema,
  drawdown_pct: DecimalStringSchema,
  held_qty: DecimalStringSchema,
  held_market_value: DecimalStringSchema,
  open_order_reserved_cash: DecimalStringSchema,
  open_order_symbol_notional: DecimalStringSchema,
});
export type PortfolioEvidence = z.infer<typeof PortfolioEvidenceSchema>;

export const EvidenceSnapshotSchema = z.object({
  schema_version: z.literal(1),
  evidence_hash: z.string().min(16).max(64),
  source_kind: z.enum(["workflow_run", "radar_scan", "shadow_tick", "manual_quote"]),
  symbol: SymbolSchema.nullable(),
  latest_close: DecimalStringSchema.nullable(),
  bar_timestamp_utc: z.string().datetime({ offset: true }).nullable(),
  latest_bar_date: z.string(),
  is_stale: z.boolean(),
  stale_reason: z.string(),
  indicators: z.array(IndicatorReadingSchema),
  conditions: z.array(ConditionEvaluationSchema),
  ai_evaluation: AIEvaluationSchema.nullable(),
  sizing_target_qty: DecimalStringSchema.nullable(),
  sizing_delta_qty: DecimalStringSchema.nullable(),
  portfolio_state: PortfolioEvidenceSchema.nullable(),
  risk_checks: z.array(RiskCheckItemSchema),
  market_context: z.record(z.string(), z.string()),
});
export type EvidenceSnapshot = z.infer<typeof EvidenceSnapshotSchema>;

export const DecisionReceiptSchema = z.object({
  schema_version: z.literal(1),
  receipt_id: z.string().min(16).max(64),
  run_id: z.string().nullable(),
  schedule_id: z.string().nullable(),
  workflow_id: z.string().nullable(),
  order_idempotency_key: z.string().nullable(),
  approval_id: z.string().nullable(),
  mode: TradingModeSchema,
  channel: ExecutionChannelSchema,
  execution_policy: ExecutionPolicySchema.nullable(),
  symbol: SymbolSchema.nullable(),
  side: OrderSideSchema.nullable(),
  quantity: DecimalStringSchema.nullable(),
  reference_price: DecimalStringSchema.nullable(),
  outcome: DecisionOutcomeSchema,
  primary_reason_code: ReasonCodeSchema,
  reason_params: z.record(z.string(), z.string()),
  evidence_hash: z.string().nullable(),
  repeat_count: z.number().int().min(1),
  decided_at_utc: z.string().datetime({ offset: true }),
  last_observed_at_utc: z.string().datetime({ offset: true }),
  tags: z.array(z.string()),
});
export type DecisionReceipt = z.infer<typeof DecisionReceiptSchema>;

export const DecisionReceiptViewSchema = z.object({
  receipt: DecisionReceiptSchema,
  evidence: EvidenceSnapshotSchema.nullable(),
});
export type DecisionReceiptView = z.infer<typeof DecisionReceiptViewSchema>;
export const DecisionReceiptViewListSchema = z.array(DecisionReceiptViewSchema);

export const DecisionReceiptDetailSchema = z.object({
  receipt: DecisionReceiptSchema,
  evidence: EvidenceSnapshotSchema.nullable(),
});
export type DecisionReceiptDetail = z.infer<typeof DecisionReceiptDetailSchema>;

export const OutcomeGroupSchema = z.enum(["all", "non_trade", "trade", "intervention"]);
export type OutcomeGroup = z.infer<typeof OutcomeGroupSchema>;

export const CounterfactualScenarioSchema = z.enum(["pure_strategy", "approve_all_only"]);
export type CounterfactualScenario = z.infer<typeof CounterfactualScenarioSchema>;

export const CounterfactualPointSchema = z.object({
  timestamp_utc: z.string().datetime({ offset: true }),
  equity: DecimalStringSchema,
  cash: DecimalStringSchema,
  drawdown_pct: DecimalStringSchema,
});
export type CounterfactualPoint = z.infer<typeof CounterfactualPointSchema>;

export const CounterfactualMetricsSchema = z.object({
  final_equity: DecimalStringSchema,
  return_pct: DecimalStringSchema,
  max_drawdown_pct: DecimalStringSchema,
  total_fills: z.number().int().nonnegative(),
  total_fees: DecimalStringSchema,
});
export type CounterfactualMetrics = z.infer<typeof CounterfactualMetricsSchema>;

export const DivergenceKindSchema = z.enum([
  "approval_declined",
  "approval_expired",
  "schedule_paused",
  "kill_switch_on",
  "manual_order",
  "manual_cancel",
  "missed_strategy_fill",
  "extra_actual_fill",
]);
export type DivergenceKind = z.infer<typeof DivergenceKindSchema>;

export const CounterfactualDivergenceSchema = z.object({
  timestamp_utc: z.string().datetime({ offset: true }),
  symbol: SymbolSchema,
  divergence_kind: DivergenceKindSchema,
  linked_receipt_id: z.string().nullable(),
  description_ko: z.string(),
  description_en: z.string(),
  estimated_pnl_impact: DecimalStringSchema,
});
export type CounterfactualDivergence = z.infer<typeof CounterfactualDivergenceSchema>;

export const CounterfactualReportSchema = z.object({
  schedule_id: z.string(),
  workflow_id: z.string(),
  scenario: CounterfactualScenarioSchema,
  window_start_utc: z.string().datetime({ offset: true }),
  window_end_utc: z.string().datetime({ offset: true }),
  bar_count: z.number().int().nonnegative(),
  currency: CurrencySchema,
  capital_basis: z.enum([
    "recorded_account_equity",
    "recorded_hwm_equity",
    "normalized_default",
  ]),
  ai_replay_fidelity: z.enum([
    "no_ai_nodes",
    "recorded_verdicts",
    "partial_recorded",
    "deterministic_passthrough",
  ]),
  insufficient_data: z.boolean(),
  actual_curve: z.array(CounterfactualPointSchema),
  counterfactual_curve: z.array(CounterfactualPointSchema),
  actual_metrics: CounterfactualMetricsSchema,
  counterfactual_metrics: CounterfactualMetricsSchema,
  equity_delta: DecimalStringSchema,
  return_delta_pct: DecimalStringSchema,
  divergences: z.array(CounterfactualDivergenceSchema),
  intervention_counts: z.record(z.string(), z.number().int().nonnegative()),
});
export type CounterfactualReport = z.infer<typeof CounterfactualReportSchema>;
