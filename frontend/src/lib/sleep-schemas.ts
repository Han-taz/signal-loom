import { z } from "zod";

import {
  CurrencySchema,
  DecimalStringSchema,
  OrderSideSchema,
  SymbolSchema,
} from "@/lib/schemas";

export const SleepScheduleModeSchema = z.enum(["us_market_auto", "custom_kst"]);
export type SleepScheduleMode = z.infer<typeof SleepScheduleModeSchema>;

export const SleepActionPolicySchema = z.enum(["cap_size", "block_all"]);
export type SleepActionPolicy = z.infer<typeof SleepActionPolicySchema>;

export const SleepTargetMarketsSchema = z.enum(["us_only", "all_markets"]);
export type SleepTargetMarkets = z.infer<typeof SleepTargetMarketsSchema>;

export const SleepEffectiveStateSchema = z.enum([
  "off",
  "armed",
  "active_sleep",
  "active_blackout",
]);
export type SleepEffectiveState = z.infer<typeof SleepEffectiveStateSchema>;

export const MacroEventKindSchema = z.enum(["FOMC", "CPI", "NFP", "CUSTOM"]);
export type MacroEventKind = z.infer<typeof MacroEventKindSchema>;

export const MacroEventSourceSchema = z.enum(["builtin", "custom"]);
export type MacroEventSource = z.infer<typeof MacroEventSourceSchema>;

export const CalendarHealthSchema = z.enum([
  "ok",
  "expiring_soon",
  "stale_or_empty",
]);
export type CalendarHealth = z.infer<typeof CalendarHealthSchema>;

const HHMM_REGEX = /^(?:[01]\d|2[0-3]):[0-5]\d$/;

export const MacroEventSchema = z.object({
  event_id: z.string().min(1).max(64),
  kind: MacroEventKindSchema,
  title: z.string().min(1).max(160),
  scheduled_at_utc: z.string().datetime({ offset: true }),
  pre_minutes: z.number().int().min(0).max(240),
  post_minutes: z.number().int().min(0).max(240),
  enabled: z.boolean(),
  source: MacroEventSourceSchema,
});
export type MacroEvent = z.infer<typeof MacroEventSchema>;

export const SleepModeConfigSchema = z
  .object({
    enabled: z.boolean(),
    schedule_mode: SleepScheduleModeSchema,
    start_kst: z.string().regex(HHMM_REGEX, "HH:MM 형식이어야 합니다"),
    end_kst: z.string().regex(HHMM_REGEX, "HH:MM 형식이어야 합니다"),
    target_markets: SleepTargetMarketsSchema,
    action_policy: SleepActionPolicySchema,
    buy_size_multiplier: DecimalStringSchema,
    macro_blackout_enabled: z.boolean(),
    digest_hour_kst: z.number().int().min(0).max(23),
    digest_minute_kst: z.number().int().min(0).max(59),
    updated_at_utc: z.string().datetime({ offset: true }),
  })
  .refine((cfg) => cfg.start_kst !== cfg.end_kst, {
    message: "시작 시각과 종료 시각은 달라야 합니다",
    path: ["end_kst"],
  });
export type SleepModeConfig = z.infer<typeof SleepModeConfigSchema>;

export const SleepModeConfigUpdateSchema = z
  .object({
    enabled: z.boolean(),
    schedule_mode: SleepScheduleModeSchema,
    start_kst: z.string().regex(HHMM_REGEX, "HH:MM 형식이어야 합니다"),
    end_kst: z.string().regex(HHMM_REGEX, "HH:MM 형식이어야 합니다"),
    target_markets: SleepTargetMarketsSchema,
    action_policy: SleepActionPolicySchema,
    buy_size_multiplier: DecimalStringSchema,
    macro_blackout_enabled: z.boolean(),
    digest_hour_kst: z.number().int().min(0).max(23),
    digest_minute_kst: z.number().int().min(0).max(59),
  })
  .refine((cfg) => cfg.start_kst !== cfg.end_kst, {
    message: "시작 시각과 종료 시각은 달라야 합니다",
    path: ["end_kst"],
  });
export type SleepModeConfigUpdate = z.infer<typeof SleepModeConfigUpdateSchema>;

export const SleepModeRuntimeStatusSchema = z.object({
  now_utc: z.string().datetime({ offset: true }),
  now_kst_iso: z.string().datetime({ offset: true }),
  now_ny_iso: z.string().datetime({ offset: true }),
  is_sleep_window_active: z.boolean(),
  window_reason: z.string(),
  active_blackout_event: MacroEventSchema.nullable(),
  effective_state: SleepEffectiveStateSchema,
  calendar_health: CalendarHealthSchema,
  calendar_version: z.string().min(1),
  calendar_coverage_end_utc: z.string().datetime({ offset: true }).nullable(),
  next_macro_events: z.array(MacroEventSchema),
});
export type SleepModeRuntimeStatus = z.infer<typeof SleepModeRuntimeStatusSchema>;

export const SleepModeStatusResponseSchema = z.object({
  config: SleepModeConfigSchema,
  status: SleepModeRuntimeStatusSchema,
  events: z.array(MacroEventSchema),
});
export type SleepModeStatusResponse = z.infer<typeof SleepModeStatusResponseSchema>;

export const MacroEventCreateRequestSchema = z.object({
  event_id: z.string().min(1).max(64).optional(),
  kind: MacroEventKindSchema.default("CUSTOM"),
  title: z.string().min(1).max(160),
  scheduled_at_utc: z.string().datetime({ offset: true }),
  pre_minutes: z.number().int().min(0).max(240).default(30),
  post_minutes: z.number().int().min(0).max(240).default(60),
  enabled: z.boolean().default(true),
});
export type MacroEventCreateRequest = z.infer<typeof MacroEventCreateRequestSchema>;

export const MacroEventToggleRequestSchema = z.object({
  event_id: z.string().min(1).max(64),
  enabled: z.boolean(),
});
export type MacroEventToggleRequest = z.infer<typeof MacroEventToggleRequestSchema>;

export const SleepDigestReceiptRowSchema = z.object({
  receipt_id: z.string().min(1),
  symbol: SymbolSchema,
  side: OrderSideSchema,
  outcome: z.string().min(1),
  primary_reason_code: z.string().min(1),
  original_quantity: DecimalStringSchema,
  executed_quantity: DecimalStringSchema,
  protected_quantity: DecimalStringSchema,
  reference_price: DecimalStringSchema.nullable(),
  morning_price: DecimalStringSchema.nullable(),
  estimated_delta: DecimalStringSchema.nullable(),
  currency: CurrencySchema,
  decided_at_utc: z.string().datetime({ offset: true }),
  valuation_status: z.enum(["valued", "pending_quote"]),
});
export type SleepDigestReceiptRow = z.infer<typeof SleepDigestReceiptRowSchema>;

export const SleepMorningDigestSchema = z.object({
  digest_id: z.string().min(8),
  kst_date: z.string().regex(/^\d{4}-\d{2}-\d{2}$/),
  window_start_utc: z.string().datetime({ offset: true }),
  window_end_utc: z.string().datetime({ offset: true }),
  blocked_buy_count: z.number().int().nonnegative(),
  capped_buy_count: z.number().int().nonnegative(),
  macro_blackout_block_count: z.number().int().nonnegative(),
  protective_sell_count: z.number().int().nonnegative(),
  valuation_status: z.enum(["valued", "partial", "pending_quote", "no_activity"]),
  estimated_delta_usd: DecimalStringSchema.nullable(),
  estimated_delta_krw: DecimalStringSchema.nullable(),
  calendar_health: CalendarHealthSchema,
  rows: z.array(SleepDigestReceiptRowSchema),
  generated_at_utc: z.string().datetime({ offset: true }),
  notified: z.boolean(),
});
export type SleepMorningDigest = z.infer<typeof SleepMorningDigestSchema>;

export const NullableSleepMorningDigestSchema = SleepMorningDigestSchema.nullable();
