import { z } from "zod";

import {
  CurrencySchema,
  DecimalStringSchema,
  SymbolSchema,
} from "@/lib/schemas";
import {
  EquityPointSchema,
  OHLCVBarSchema,
  SimulatedFillSchema,
} from "@/lib/workflow-schemas";

export const DisclosureSourceSchema = z.enum([
  "sec_13f",
  "sec_form4",
  "opendart_major",
  "opendart_insider",
]);
export type DisclosureSource = z.infer<typeof DisclosureSourceSchema>;

export const SmartMoneyDataOriginSchema = z.enum([
  "live_api",
  "sqlite_cache",
  "curated_snapshot",
  "unconfigured",
]);
export type SmartMoneyDataOrigin = z.infer<typeof SmartMoneyDataOriginSchema>;

export const SmartMoneyActionCodeSchema = z.enum([
  "P",
  "MAJOR_ADD",
  "INSIDER_BUY",
  "13F_NEW",
  "13F_ADD",
]);
export type SmartMoneyActionCode = z.infer<typeof SmartMoneyActionCodeSchema>;

export const SmartMoneyEventSchema = z.object({
  event_id: z.string().min(1),
  source: DisclosureSourceSchema,
  data_origin: SmartMoneyDataOriginSchema,
  symbol: SymbolSchema,
  name_ko: z.string().min(1),
  name_en: z.string().min(1),
  actor_name: z.string().min(1),
  actor_role: z.string().default(""),
  action_code: SmartMoneyActionCodeSchema,
  currency: CurrencySchema,
  shares: DecimalStringSchema,
  price: DecimalStringSchema.nullable().default(null),
  amount: DecimalStringSchema.nullable().default(null),
  ownership_delta_pct: DecimalStringSchema.nullable().default(null),
  post_transaction_shares: DecimalStringSchema.nullable().default(null),
  trade_date: z.string().regex(/^\d{4}-\d{2}-\d{2}$/),
  filed_at_utc: z.string().datetime({ offset: true }),
  disclosure_lag_days: z.number().int().nonnegative(),
  cluster_count: z.number().int().min(1).default(1),
  accession_no: z.string().min(1),
  filing_url: z.string().min(1),
  note: z.string().default(""),
});
export type SmartMoneyEvent = z.infer<typeof SmartMoneyEventSchema>;

export const SmartMoneyFeedResponseSchema = z.object({
  source: z.enum(["sec_form4", "opendart"]),
  configured: z.boolean().default(true),
  data_origin: SmartMoneyDataOriginSchema,
  items: z.array(SmartMoneyEventSchema),
  total: z.number().int().nonnegative(),
  fetched_at_utc: z.string().datetime({ offset: true }),
  notice: z.string().default(""),
});
export type SmartMoneyFeedResponse = z.infer<typeof SmartMoneyFeedResponseSchema>;

export const DisclosureTradeAuditStatusSchema = z.enum([
  "filled",
  "skipped_no_bars",
  "skipped_insufficient_cash",
  "rejected",
]);
export type DisclosureTradeAuditStatus = z.infer<
  typeof DisclosureTradeAuditStatusSchema
>;

export const DisclosureTradeAuditSchema = z.object({
  event_id: z.string().min(1),
  source: DisclosureSourceSchema,
  symbol: SymbolSchema,
  name_ko: z.string().min(1),
  actor_name: z.string().min(1),
  trade_date: z.string().regex(/^\d{4}-\d{2}-\d{2}$/),
  filed_at_utc: z.string().datetime({ offset: true }),
  disclosure_lag_days: z.number().int().nonnegative(),
  status: DisclosureTradeAuditStatusSchema,
  entry_date: z.string().nullable().default(null),
  entry_filled_at_utc: z.string().datetime({ offset: true }).nullable().default(null),
  entry_price: DecimalStringSchema.nullable().default(null),
  exit_date: z.string().nullable().default(null),
  exit_filled_at_utc: z.string().datetime({ offset: true }).nullable().default(null),
  exit_price: DecimalStringSchema.nullable().default(null),
  quantity: DecimalStringSchema.default("0"),
  pre_filing_drift_pct: DecimalStringSchema.nullable().default(null),
  trade_return_pct: DecimalStringSchema.nullable().default(null),
  benchmark_return_pct: DecimalStringSchema.nullable().default(null),
  reason: z.string().default(""),
});
export type DisclosureTradeAudit = z.infer<typeof DisclosureTradeAuditSchema>;

export const DisclosureTimeMachineRequestSchema = z.object({
  events: z.array(SmartMoneyEventSchema).min(1).max(25),
  horizon_days: z.number().int().min(5).max(730).default(90),
  bars: z.array(OHLCVBarSchema).optional(),
  benchmark_bars: z.array(OHLCVBarSchema).optional(),
  initial_cash_krw: DecimalStringSchema.optional(),
  initial_cash_usd: DecimalStringSchema.optional(),
  run_id: z.string().min(1).max(64).optional(),
});
export type DisclosureTimeMachineRequest = z.infer<
  typeof DisclosureTimeMachineRequestSchema
>;

export const DisclosureTimeMachineResultSchema = z.object({
  run_id: z.string().min(1),
  currency: CurrencySchema,
  benchmark_symbol: SymbolSchema,
  horizon_days: z.number().int().min(5).max(730),
  total_events: z.number().int().nonnegative(),
  executed_events: z.number().int().nonnegative(),
  skipped_events: z.number().int().nonnegative(),
  pre_filing_drift_pct: DecimalStringSchema.nullable().default(null),
  strategy_return_pct: DecimalStringSchema,
  benchmark_return_pct: DecimalStringSchema.nullable().default(null),
  alpha_pct: DecimalStringSchema.nullable().default(null),
  max_drawdown_pct: DecimalStringSchema,
  lag_erased_alpha: z.boolean(),
  equity_curve: z.array(EquityPointSchema),
  fills: z.array(SimulatedFillSchema),
  audits: z.array(DisclosureTradeAuditSchema),
  computed_at_utc: z.string().datetime({ offset: true }),
});
export type DisclosureTimeMachineResult = z.infer<
  typeof DisclosureTimeMachineResultSchema
>;
