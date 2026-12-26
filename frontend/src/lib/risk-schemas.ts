import { z } from "zod";

import {
  CurrencySchema,
  DecimalStringSchema,
  OrderSideSchema,
  SymbolSchema,
  TradingModeSchema,
} from "@/lib/schemas";

export const RiskHealthStatusSchema = z.enum(["safe", "caution", "danger"]);
export type RiskHealthStatus = z.infer<typeof RiskHealthStatusSchema>;

export const ThemeIdSchema = z.enum([
  "semiconductors_ai",
  "big_tech_cloud",
  "ev_battery_auto",
  "bio_healthcare",
  "finance_dividend",
  "defense_shipbuilding",
  "power_nuclear",
  "crypto_high_beta",
  "broad_index_us",
  "broad_index_kr",
  "safe_haven_gold_bond",
  "consumer_media",
  "unclassified",
]);
export type ThemeId = z.infer<typeof ThemeIdSchema>;

export const PositionStressImpactSchema = z.object({
  symbol: SymbolSchema,
  name_ko: z.string(),
  name_en: z.string(),
  theme_id: ThemeIdSchema,
  leverage_factor: DecimalStringSchema,
  underlying_currency: CurrencySchema,
  current_value_krw: DecimalStringSchema,
  equity_shock_pct: DecimalStringSchema,
  fx_shock_pct: DecimalStringSchema,
  equity_shock_krw: DecimalStringSchema,
  fx_shock_krw: DecimalStringSchema,
  total_pnl_krw: DecimalStringSchema,
  total_pnl_pct: DecimalStringSchema,
});
export type PositionStressImpact = z.infer<typeof PositionStressImpactSchema>;

export const StressScenarioResultSchema = z.object({
  scenario_id: z.string().min(1),
  title_ko: z.string(),
  title_en: z.string(),
  subtitle_ko: z.string(),
  subtitle_en: z.string(),
  historical_ref: z.string(),
  fx_shock_pct: DecimalStringSchema,
  total_equity_before_krw: DecimalStringSchema,
  total_equity_after_krw: DecimalStringSchema,
  equity_shock_krw: DecimalStringSchema,
  fx_shock_krw: DecimalStringSchema,
  total_pnl_krw: DecimalStringSchema,
  total_pnl_pct: DecimalStringSchema,
  cash_buffer_krw: DecimalStringSchema,
  cash_buffer_pct: DecimalStringSchema,
  position_impacts: z.array(PositionStressImpactSchema),
  top_vulnerable: z.array(PositionStressImpactSchema),
});
export type StressScenarioResult = z.infer<typeof StressScenarioResultSchema>;

export const ThemeExposureSchema = z.object({
  theme_id: ThemeIdSchema,
  label_ko: z.string(),
  label_en: z.string(),
  value_krw: DecimalStringSchema,
  weight_pct: DecimalStringSchema,
  symbols: z.array(z.string()),
  is_concentrated: z.boolean(),
});
export type ThemeExposure = z.infer<typeof ThemeExposureSchema>;

export const CorrelatedPairSchema = z.object({
  symbol_a: z.string(),
  name_a_ko: z.string(),
  symbol_b: z.string(),
  name_b_ko: z.string(),
  correlation: DecimalStringSchema,
  overlap_days: z.number().int().positive(),
  cross_border: z.boolean(),
  combined_weight_pct: DecimalStringSchema,
  warning_ko: z.string(),
  warning_en: z.string(),
});
export type CorrelatedPair = z.infer<typeof CorrelatedPairSchema>;

export const RiskXRayReportSchema = z.object({
  as_of_utc: z.string().datetime({ offset: true }),
  mode: TradingModeSchema,
  health_status: RiskHealthStatusSchema,
  health_summary_ko: z.string(),
  health_summary_en: z.string(),
  fx_rate_usdkrw: DecimalStringSchema,
  fx_rate_source: z.enum(["cached", "default_fallback"]),
  total_equity_krw: DecimalStringSchema,
  total_cash_krw: DecimalStringSchema,
  cash_ratio_pct: DecimalStringSchema,
  unhedged_usd_exposure_krw: DecimalStringSchema,
  unhedged_usd_ratio_pct: DecimalStringSchema,
  leveraged_exposure_krw: DecimalStringSchema,
  leveraged_ratio_pct: DecimalStringSchema,
  worst_scenario_id: z.string(),
  worst_scenario_pnl_krw: DecimalStringSchema,
  worst_scenario_pnl_pct: DecimalStringSchema,
  scenarios: z.array(StressScenarioResultSchema),
  theme_exposures: z.array(ThemeExposureSchema),
  correlated_pairs: z.array(CorrelatedPairSchema),
  correlation_window_days: z.number().int().positive(),
  correlation_min_overlap_days: z.number().int().positive(),
  warnings_ko: z.array(z.string()),
  warnings_en: z.array(z.string()),
  /** Paper dollars that no holding uses, left out of every number. Absent on older servers. */
  idle_paper_usd: DecimalStringSchema.nullish(),
});
export type RiskXRayReport = z.infer<typeof RiskXRayReportSchema>;

export const RiskCheckItemSchema = z.object({
  rule_code: z.string(),
  passed: z.boolean(),
  observed: DecimalStringSchema.nullable(),
  limit: DecimalStringSchema.nullable(),
  unit: z.enum(["ratio", "krw", "usd", "qty", "bool", "text"]),
  detail: z.string(),
});
export type RiskCheckItem = z.infer<typeof RiskCheckItemSchema>;

export const RiskXRayPreviewRequestSchema = z.object({
  symbol: SymbolSchema,
  side: OrderSideSchema,
  quantity: DecimalStringSchema,
  reference_price: DecimalStringSchema,
  order_kind: z.enum(["market", "limit"]).default("market"),
  limit_price: DecimalStringSchema.nullable().optional(),
});
export type RiskXRayPreviewRequest = z.infer<typeof RiskXRayPreviewRequestSchema>;

export const RiskXRayPreviewResponseSchema = z.object({
  approved: z.boolean(),
  rejection_reasons: z.array(z.string()),
  risk_checks: z.array(RiskCheckItemSchema),
  severity: RiskHealthStatusSchema,
  theme_id: ThemeIdSchema,
  theme_label_ko: z.string(),
  theme_label_en: z.string(),
  theme_weight_before: DecimalStringSchema,
  theme_weight_after: DecimalStringSchema,
  worst_scenario_id: z.string(),
  worst_stress_pnl_before_krw: DecimalStringSchema,
  worst_stress_pnl_after_krw: DecimalStringSchema,
  worst_stress_delta_krw: DecimalStringSchema,
  unhedged_usd_ratio_before: DecimalStringSchema,
  unhedged_usd_ratio_after: DecimalStringSchema,
  warnings_ko: z.array(z.string()),
  warnings_en: z.array(z.string()),
});
export type RiskXRayPreviewResponse = z.infer<typeof RiskXRayPreviewResponseSchema>;

export const LossBudgetBindingConstraintSchema = z.enum([
  "loss_budget",
  "order_notional_cap",
  "symbol_weight_cap",
  "available_cash",
  "insufficient_equity",
]);
export type LossBudgetBindingConstraint = z.infer<typeof LossBudgetBindingConstraintSchema>;

export const LossBudgetRequestSchema = z.object({
  symbol: SymbolSchema,
  entry_price: DecimalStringSchema,
  max_loss_amount: DecimalStringSchema,
  stop_loss_pct: DecimalStringSchema,
});
export type LossBudgetRequest = z.infer<typeof LossBudgetRequestSchema>;

export const LossBudgetRecommendationSchema = z.object({
  symbol: SymbolSchema,
  currency: CurrencySchema,
  entry_price: DecimalStringSchema,
  stop_loss_price: DecimalStringSchema,
  stop_loss_pct: DecimalStringSchema,
  max_loss_amount: DecimalStringSchema,
  per_share_risk: DecimalStringSchema,
  recommended_qty: DecimalStringSchema,
  estimated_notional: DecimalStringSchema,
  estimated_max_loss: DecimalStringSchema,
  budget_qty: DecimalStringSchema,
  notional_cap_qty: DecimalStringSchema,
  weight_cap_qty: DecimalStringSchema,
  cash_cap_qty: DecimalStringSchema,
  binding_constraint: LossBudgetBindingConstraintSchema,
  explanation_ko: z.string(),
  explanation_en: z.string(),
});
export type LossBudgetRecommendation = z.infer<typeof LossBudgetRecommendationSchema>;

export const RiskConfigSchema = z.object({
  max_order_notional_krw: DecimalStringSchema,
  max_order_notional_usd: DecimalStringSchema,
  max_symbol_weight: DecimalStringSchema,
  max_daily_loss_pct: DecimalStringSchema,
  max_drawdown_pct: DecimalStringSchema,
  enforce_market_hours: z.boolean(),
  allowed_symbols: z.array(z.string()).default([]),
  blocked_symbols: z.array(z.string()).default([]),
});
export type RiskConfig = z.infer<typeof RiskConfigSchema>;

export const RiskLimitHardBoundsSchema = z.object({
  mode: TradingModeSchema,
  max_order_notional_krw_ceiling: DecimalStringSchema,
  max_order_notional_usd_ceiling: DecimalStringSchema,
  max_symbol_weight_ceiling: DecimalStringSchema,
  max_daily_loss_pct_ceiling: DecimalStringSchema,
  max_drawdown_pct_ceiling: DecimalStringSchema,
  market_hours_locked_true: z.boolean(),
});
export type RiskLimitHardBounds = z.infer<typeof RiskLimitHardBoundsSchema>;

export const RiskLimitsAuditEntrySchema = z.object({
  audit_id: z.string(),
  mode: TradingModeSchema,
  changed_at_utc: z.string().datetime({ offset: true }),
  action: z.enum(["update", "reset"]),
  loosened: z.boolean(),
  reason: z.string(),
  before_config: RiskConfigSchema,
  after_config: RiskConfigSchema,
  changed_fields: z.array(z.string()),
});
export type RiskLimitsAuditEntry = z.infer<typeof RiskLimitsAuditEntrySchema>;

export const RiskLimitsUpdateRequestSchema = z.object({
  max_order_notional_krw: DecimalStringSchema.optional(),
  max_order_notional_usd: DecimalStringSchema.optional(),
  max_symbol_weight: DecimalStringSchema.optional(),
  max_daily_loss_pct: DecimalStringSchema.optional(),
  max_drawdown_pct: DecimalStringSchema.optional(),
  enforce_market_hours: z.boolean().optional(),
  reason: z.string().max(256).default(""),
});
export type RiskLimitsUpdateRequest = z.infer<typeof RiskLimitsUpdateRequestSchema>;

export const RiskLimitsResponseSchema = z.object({
  mode: TradingModeSchema,
  active: RiskConfigSchema,
  defaults: RiskConfigSchema,
  hard_bounds: RiskLimitHardBoundsSchema,
  has_override: z.boolean(),
  updated_at_utc: z.string().datetime({ offset: true }).nullable(),
  audit_history: z.array(RiskLimitsAuditEntrySchema),
});
export type RiskLimitsResponse = z.infer<typeof RiskLimitsResponseSchema>;
