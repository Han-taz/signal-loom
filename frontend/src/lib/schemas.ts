import { z } from "zod";

export const DecimalStringSchema = z
  .string()
  .regex(/^-?\d+(\.\d+)?$/, "Expected a valid decimal string");

export const ExchangeSchema = z.enum(["KRX", "NXT", "NASDAQ", "NYSE", "AMEX"]);
export type Exchange = z.infer<typeof ExchangeSchema>;

export const CurrencySchema = z.enum(["KRW", "USD"]);
export type Currency = z.infer<typeof CurrencySchema>;

export const TradingModeSchema = z.enum(["backtest", "paper", "live"]);
export type TradingMode = z.infer<typeof TradingModeSchema>;

export const OrderSideSchema = z.enum(["buy", "sell"]);
export type OrderSide = z.infer<typeof OrderSideSchema>;

export const OrderStatusSchema = z.enum([
  "pending_submit",
  "submitted",
  "partially_filled",
  "filled",
  "cancelled",
  "rejected",
  "unknown_submit",
]);
export type OrderStatus = z.infer<typeof OrderStatusSchema>;

export const SymbolSchema = z.object({
  exchange: ExchangeSchema,
  ticker: z.string().min(1).max(16),
});
export type SymbolId = z.infer<typeof SymbolSchema>;

export const KillSwitchStateSchema = z.object({
  active: z.boolean(),
  reason: z.string(),
  updated_at_utc: z.string().datetime({ offset: true }),
});
export type KillSwitchState = z.infer<typeof KillSwitchStateSchema>;

export const SystemStatusSchema = z.object({
  trading_mode: TradingModeSchema,
  broker: z.string().min(1),
  kill_switch: KillSwitchStateSchema,
});
export type SystemStatus = z.infer<typeof SystemStatusSchema>;

export const BalanceSchema = z.object({
  currency: CurrencySchema,
  cash_available: DecimalStringSchema,
  total_equity: DecimalStringSchema,
  daily_pnl: DecimalStringSchema,
  peak_equity: DecimalStringSchema,
  as_of_utc: z.string().datetime({ offset: true }),
});
export type Balance = z.infer<typeof BalanceSchema>;

export const PositionSchema = z.object({
  symbol: SymbolSchema,
  quantity: DecimalStringSchema,
  avg_cost: DecimalStringSchema,
  last_price: DecimalStringSchema,
  currency: CurrencySchema,
  /** Highest price since the purchase. Brokers that do not report it leave it out. */
  high_watermark: DecimalStringSchema.nullish(),
});
export type Position = z.infer<typeof PositionSchema>;

export const AccountSnapshotSchema = z.object({
  balances: z.object({
    KRW: BalanceSchema.optional(),
    USD: BalanceSchema.optional(),
  }),
  positions: z.array(PositionSchema),
});
export type AccountSnapshot = z.infer<typeof AccountSnapshotSchema>;

export const QuoteSchema = z.object({
  symbol: SymbolSchema,
  last_price: DecimalStringSchema,
  currency: CurrencySchema,
  volume: z.number().int().nonnegative(),
  as_of_utc: z.string().datetime({ offset: true }),
});
export type Quote = z.infer<typeof QuoteSchema>;

export const OrderRecordSchema = z.object({
  idempotency_key: z.string().min(16),
  strategy_id: z.string().min(1),
  run_id: z.string().min(1),
  symbol: SymbolSchema,
  side: OrderSideSchema,
  quantity: DecimalStringSchema,
  order_kind: z.enum(["market", "limit"]),
  limit_price: DecimalStringSchema.nullable(),
  status: OrderStatusSchema,
  broker_order_id: z.string().nullable(),
  filled_qty: DecimalStringSchema.default("0"),
  avg_fill_price: DecimalStringSchema.nullable().default(null),
  rejection_reason: z.string().nullable(),
  rationale: z.string(),
  created_at_utc: z.string().datetime({ offset: true }),
  updated_at_utc: z.string().datetime({ offset: true }),
  /** Who cancelled it. Null when it was cancelled elsewhere, and absent on older servers. */
  cancel_requested_by: z.enum(["engine", "user"]).nullish(),
  cancelled_at_utc: z.string().datetime({ offset: true }).nullish(),
});
export type OrderRecord = z.infer<typeof OrderRecordSchema>;

export const OrderListSchema = z.array(OrderRecordSchema);

export const ReconciliationSummarySchema = z.object({
  checked: z.number().int().nonnegative(),
  updated: z.number().int().nonnegative(),
  filled: z.number().int().nonnegative(),
  partially_filled: z.number().int().nonnegative(),
  cancelled: z.number().int().nonnegative(),
  rejected: z.number().int().nonnegative(),
  unchanged: z.number().int().nonnegative(),
  as_of_utc: z.string().datetime({ offset: true }),
});
export type ReconciliationSummary = z.infer<typeof ReconciliationSummarySchema>;

export const ApprovalStatusSchema = z.enum([
  "pending",
  "approved",
  "rejected",
  "expired",
]);
export type ApprovalStatus = z.infer<typeof ApprovalStatusSchema>;

export const PendingApprovalSchema = z.object({
  approval_id: z.string().min(8),
  schedule_id: z.string().min(1),
  schedule_name: z.string().min(1),
  workflow_id: z.string().min(1),
  intent: z.object({
    strategy_id: z.string(),
    run_id: z.string(),
    symbol: SymbolSchema,
    side: OrderSideSchema,
    quantity: DecimalStringSchema,
    spec: z.discriminatedUnion("kind", [
      z.object({ kind: z.literal("market") }),
      z.object({ kind: z.literal("limit"), limit_price: DecimalStringSchema }),
    ]),
    reference_price: DecimalStringSchema,
    rationale: z.string(),
    created_at_utc: z.string().datetime({ offset: true }),
  }),
  status: ApprovalStatusSchema,
  decision_reason: z.string(),
  order_idempotency_key: z.string().nullable(),
  created_at_utc: z.string().datetime({ offset: true }),
  expires_at_utc: z.string().datetime({ offset: true }),
  decided_at_utc: z.string().datetime({ offset: true }).nullable(),
});
export type PendingApproval = z.infer<typeof PendingApprovalSchema>;
export const PendingApprovalListSchema = z.array(PendingApprovalSchema);

export const ApprovalExecuteResponseSchema = z.object({
  approval: PendingApprovalSchema,
  order: OrderRecordSchema,
});
export type ApprovalExecuteResponse = z.infer<typeof ApprovalExecuteResponseSchema>;

export const OrderSpecSchema = z.discriminatedUnion("kind", [
  z.object({ kind: z.literal("market") }),
  z.object({
    kind: z.literal("limit"),
    limit_price: DecimalStringSchema.refine(
      (v) => !v.startsWith("-") && /[1-9]/.test(v),
      "Limit price must be strictly positive",
    ),
  }),
]);

export const OrderIntentRequestSchema = z.object({
  strategy_id: z.string().min(1).max(64),
  run_id: z.string().min(1).max(64),
  symbol: SymbolSchema,
  side: OrderSideSchema,
  quantity: DecimalStringSchema.refine(
    (v) => !v.startsWith("-") && /[1-9]/.test(v),
    "Quantity must be strictly positive",
  ),
  spec: OrderSpecSchema,
  reference_price: DecimalStringSchema.refine(
    (v) => !v.startsWith("-") && /[1-9]/.test(v),
    "Reference price must be strictly positive",
  ),
  rationale: z.string().max(1000).default(""),
});
export type OrderIntentRequest = z.infer<typeof OrderIntentRequestSchema>;

/** Orders of the last 30 days on one stock that this app did not send. */
export const OutsideTradingSchema = z.object({ symbol: z.string(), orders: z.number().int(), last_order_at_utc: z.string() });
export type OutsideTrading = z.infer<typeof OutsideTradingSchema>;

const TextDetailSchema = z.union([z.array(z.string()), z.string()]);
/** `detail` holds texts, or the stocks that are traded outside the app (`outside_trading_unconfirmed`). */
export const ApiErrorBodySchema = z.object({ code: z.string(), message: z.string(), detail: z.unknown() }).transform(({ code, message, detail }) => ({
  code, message, detail: TextDetailSchema.safeParse(detail).data ?? null, outsideStocks: z.array(OutsideTradingSchema).safeParse(detail).data ?? [],
}));
