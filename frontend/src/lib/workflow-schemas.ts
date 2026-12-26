import { z } from "zod";

import {
  DecimalStringSchema,
  OutsideTradingSchema,
  OrderSideSchema,
  SymbolSchema,
} from "@/lib/schemas";

export const ExecutionPolicySchema = z.enum([
  "AUTO",
  "APPROVAL_REQUIRED",
  "DRY_RUN",
]);
export type ExecutionPolicy = z.infer<typeof ExecutionPolicySchema>;

export const NodeCategorySchema = z.enum([
  "data",
  "indicator",
  "signal",
  "sizing",
  "execution",
  "rebalance",
]);
export type NodeCategory = z.infer<typeof NodeCategorySchema>;

export const UIPositionSchema = z.object({
  x: z.number().int(),
  y: z.number().int(),
});
export type UIPosition = z.infer<typeof UIPositionSchema>;

export const WorkflowNodeSpecSchema = z.object({
  id: z.string().min(1).max(64),
  type: z.string().min(1).max(64),
  config: z.record(z.unknown()),
  ui_position: UIPositionSchema.default({ x: 0, y: 0 }),
});
export type WorkflowNodeSpec = z.infer<typeof WorkflowNodeSpecSchema>;

export const WorkflowEdgeSpecSchema = z.object({
  id: z.string().min(1).max(64),
  source: z.string().min(1).max(64),
  source_handle: z.string().min(1).max(64).default("out"),
  target: z.string().min(1).max(64),
  target_handle: z.string().min(1).max(64).default("in"),
});
export type WorkflowEdgeSpec = z.infer<typeof WorkflowEdgeSpecSchema>;

export const WorkflowGraphSchema = z.object({
  schema_version: z.literal(1).default(1),
  id: z.string().min(1).max(64),
  name: z.string().min(1).max(128),
  description: z.string().max(1000).default(""),
  execution_policy: ExecutionPolicySchema.default("AUTO"),
  nodes: z.array(WorkflowNodeSpecSchema).min(1).max(64),
  edges: z.array(WorkflowEdgeSpecSchema).default([]),
});
export type WorkflowGraph = z.infer<typeof WorkflowGraphSchema>;

export const WorkflowGraphListSchema = z.array(WorkflowGraphSchema);

export const NodeInputSchema = z.object({
  /** Config field that stores the upstream node id, such as `source_node_id`. */
  port: z.string().min(1),
  /** Node types whose output this input can read. */
  accepts: z.array(z.string()),
  required: z.boolean(),
  many: z.boolean(),
});
export type NodeInput = z.infer<typeof NodeInputSchema>;

export const NodeTypeDescriptorSchema = z.object({
  type: z.string(),
  title: z.string(),
  category: NodeCategorySchema,
  description: z.string(),
  config_schema: z.record(z.unknown()),
  // Absent on servers that predate the editor metadata.
  label_ko: z.string().nullish(),
  label_en: z.string().nullish(),
  inputs: z.array(NodeInputSchema).nullish(),
});
export type NodeTypeDescriptor = z.infer<typeof NodeTypeDescriptorSchema>;
export const NodeTypeDescriptorListSchema = z.array(NodeTypeDescriptorSchema);

/** Located defects in a 422 body. Older servers omit `errors`. */
export const WorkflowIssuesBodySchema = z.object({
  errors: z.array(z.object({
    node_id: z.string().nullable(),
    message_ko: z.string(),
    message_en: z.string(),
  })),
});
export type WorkflowServerIssue = z.infer<typeof WorkflowIssuesBodySchema>["errors"][number];

export const WorkflowDependenciesSchema = z.object({
  workflow_id: z.string(),
  exists: z.boolean(),
  revision: z.number().int().nonnegative().nullable(),
});
export type WorkflowDependencies = z.infer<typeof WorkflowDependenciesSchema>;

export const LlmModelsResponseSchema = z.object({
  configured: z.boolean(),
  default_model: z.string(),
  models: z.array(z.string()),
});
export type LlmModelsResponse = z.infer<typeof LlmModelsResponseSchema>;

export const SymbolSearchItemSchema = z.object({
  symbol: SymbolSchema,
  name_ko: z.string(),
  name_en: z.string(),
  sector_ko: z.string().default(""),
  sector_en: z.string().default(""),
  asset_type: z.enum(["stock", "etf"]).default("stock"),
  source: z.enum(["catalog", "ai"]).default("catalog"),
  reason: z.string().default(""),
});
export type SymbolSearchItem = z.infer<typeof SymbolSearchItemSchema>;

export const SymbolSearchResponseSchema = z.object({
  query: z.string(),
  items: z.array(SymbolSearchItemSchema),
  total: z.number().int().nonnegative().default(0),
  offset: z.number().int().nonnegative().default(0),
  has_more: z.boolean().default(false),
  ai_used: z.boolean().default(false),
});
export type SymbolSearchResponse = z.infer<typeof SymbolSearchResponseSchema>;

export const GuruProfileSchema = z.object({
  id: z.string(),
  name_ko: z.string(),
  name_en: z.string(),
  fund_ko: z.string(),
  fund_en: z.string(),
  style_ko: z.string(),
  style_en: z.string(),
  cik: z.string(),
});
export type GuruProfile = z.infer<typeof GuruProfileSchema>;
export const GuruProfileListSchema = z.array(GuruProfileSchema);

export const GuruActionSchema = z.enum(["NEW", "ADD", "TRIM", "EXIT", "HOLD"]);
export type GuruAction = z.infer<typeof GuruActionSchema>;

export const GuruHoldingChangeSchema = z.object({
  symbol: SymbolSchema.nullable().default(null),
  cusip: z.string(),
  issuer_name: z.string(),
  name_ko: z.string(),
  shares: z.number().int(),
  prev_shares: z.number().int(),
  share_delta: z.number().int(),
  change_pct: DecimalStringSchema.nullable().default(null),
  value_usd: DecimalStringSchema,
  weight_pct: DecimalStringSchema,
  action: GuruActionSchema,
  option_type: z.enum(["", "PUT", "CALL"]).default(""),
});
export type GuruHoldingChange = z.infer<typeof GuruHoldingChangeSchema>;

export const GuruPortfolioSnapshotSchema = z.object({
  guru: GuruProfileSchema,
  source: z.enum(["sec_edgar_live", "curated_snapshot"]),
  report_date: z.string(),
  prev_report_date: z.string().nullable().default(null),
  filing_date: z.string(),
  filing_url: z.string(),
  total_value_usd: DecimalStringSchema,
  holdings_count: z.number().int().nonnegative(),
  new_count: z.number().int().nonnegative(),
  add_count: z.number().int().nonnegative(),
  trim_count: z.number().int().nonnegative(),
  exit_count: z.number().int().nonnegative(),
  holdings: z.array(GuruHoldingChangeSchema),
  fetched_at_utc: z.string(),
});
export type GuruPortfolioSnapshot = z.infer<typeof GuruPortfolioSnapshotSchema>;

export const OHLCVBarSchema = z.object({
  symbol: SymbolSchema,
  timestamp_utc: z.string(),
  open: DecimalStringSchema,
  high: DecimalStringSchema,
  low: DecimalStringSchema,
  close: DecimalStringSchema,
  volume: z.number().int().nonnegative(),
});
export type OHLCVBar = z.infer<typeof OHLCVBarSchema>;

export const FeeModelSchema = z.object({
  commission_rate: DecimalStringSchema,
  sell_tax_rate: DecimalStringSchema,
  slippage_rate: DecimalStringSchema,
});
export type FeeModel = z.infer<typeof FeeModelSchema>;

export const BacktestFillTimingSchema = z.enum(["next_open", "same_close"]);
export type BacktestFillTiming = z.infer<typeof BacktestFillTimingSchema>;

export const BacktestConfigSchema = z.object({
  initial_cash_krw: DecimalStringSchema.default("10000000"),
  initial_cash_usd: DecimalStringSchema.default("10000"),
  fill_timing: BacktestFillTimingSchema.default("next_open"),
  kill_switch_active: z.boolean().default(false),
});
export type BacktestConfigInput = z.infer<typeof BacktestConfigSchema>;

export const SimulatedFillSchema = z.object({
  broker_order_id: z.string(),
  idempotency_key: z.string(),
  symbol: SymbolSchema,
  side: OrderSideSchema,
  quantity: DecimalStringSchema,
  fill_price: DecimalStringSchema,
  commission: DecimalStringSchema,
  tax: DecimalStringSchema,
  slippage_cost: DecimalStringSchema,
  realized_pnl: DecimalStringSchema.nullable(),
  filled_at_utc: z.string(),
});
export type SimulatedFill = z.infer<typeof SimulatedFillSchema>;

export const RejectedOrderRecordSchema = z.object({
  timestamp_utc: z.string(),
  symbol: SymbolSchema,
  side: OrderSideSchema,
  quantity: DecimalStringSchema,
  reason: z.string(),
});
export type RejectedOrderRecord = z.infer<typeof RejectedOrderRecordSchema>;

export const EquityPointSchema = z.object({
  timestamp_utc: z.string(),
  equity_krw: DecimalStringSchema,
  equity_usd: DecimalStringSchema,
  cash_krw: DecimalStringSchema,
  cash_usd: DecimalStringSchema,
  drawdown_krw_pct: DecimalStringSchema,
  drawdown_usd_pct: DecimalStringSchema,
});
export type EquityPoint = z.infer<typeof EquityPointSchema>;

export const BacktestMetricsSchema = z.object({
  total_return_krw_pct: DecimalStringSchema,
  total_return_usd_pct: DecimalStringSchema,
  max_drawdown_krw_pct: DecimalStringSchema,
  max_drawdown_usd_pct: DecimalStringSchema,
  total_fills: z.number().int().nonnegative(),
  closed_trades: z.number().int().nonnegative(),
  winning_trades: z.number().int().nonnegative(),
  losing_trades: z.number().int().nonnegative(),
  win_rate_pct: DecimalStringSchema,
  total_commission_krw: DecimalStringSchema,
  total_commission_usd: DecimalStringSchema,
  total_tax_krw: DecimalStringSchema,
  total_tax_usd: DecimalStringSchema,
  final_equity_krw: DecimalStringSchema,
  final_equity_usd: DecimalStringSchema,
});
export type BacktestMetrics = z.infer<typeof BacktestMetricsSchema>;

export const BacktestResultSchema = z.object({
  run_id: z.string(),
  workflow_id: z.string(),
  bar_count: z.number().int().nonnegative(),
  equity_curve: z.array(EquityPointSchema),
  fills: z.array(SimulatedFillSchema),
  rejected_orders: z.array(RejectedOrderRecordSchema),
  metrics: BacktestMetricsSchema,
});
export type BacktestResult = z.infer<typeof BacktestResultSchema>;

export const BacktestRunRequestSchema = z.object({
  workflow: WorkflowGraphSchema.optional(),
  workflow_id: z.string().min(1).max(64).optional(),
  bars: z.array(OHLCVBarSchema).min(1),
  config: BacktestConfigSchema.optional(),
  run_id: z.string().min(1).max(64).optional(),
});
export type BacktestRunRequest = z.infer<typeof BacktestRunRequestSchema>;

export const MarketBarsResponseSchema = z.object({
  symbol: SymbolSchema,
  bars: z.array(OHLCVBarSchema),
  source: z.enum(["broker", "cache"]),
  as_of_utc: z.string(),
  /** Absent on servers that only keep the last 365 bars and ignore a date range. */
  basis: z.enum(["split_adjusted", "split_and_dividend_adjusted"]).optional(),
  /** First trading day, once the broker has shown there is nothing older. */
  listed_since: z.string().nullish(),
});
export type MarketBarsResponse = z.infer<typeof MarketBarsResponseSchema>;

export const BackfillJobSchema = z.object({
  job_id: z.string(),
  state: z.enum(["queued", "running", "succeeded", "failed", "cancelled"]),
  /** Loading waits while a market is in its regular session. */
  paused: z.boolean(),
  done_requests: z.number().int().nonnegative(),
  total_requests: z.number().int().nonnegative(),
  eta_seconds: z.number().int().nonnegative().nullable(),
  symbols: z.array(z.object({ symbol: SymbolSchema, done: z.boolean(), error: z.string().nullish() })),
});
export type BackfillJob = z.infer<typeof BackfillJobSchema>;

/** One stock of a strategy: what it bought, and how much of that its stops can sell. */
export const ShareProtectionSchema = z.object({
  strategy_id: z.string(),
  symbol: z.string(),
  bought: DecimalStringSchema,
  guarded: DecimalStringSchema,
  /** `outside_sale`: shares were sold outside the app and may have been these. `account_changed`: the broker's list does not explain the account yet. */
  reason: z.enum(["outside_sale", "account_changed"]).nullable(),
  updated_at_utc: z.string(),
  /** What the strategy paid for a share. Its stops compare with this. */
  avg_cost: DecimalStringSchema.nullish(),
  /** What the owner looked at. It goes back with his word about these shares. */
  state: z.string().default(""),
});
export type ShareProtection = z.infer<typeof ShareProtectionSchema>;

export const StrategyScheduleSchema = z.object({
  schedule_id: z.string(),
  workflow_id: z.string(),
  name: z.string(),
  enabled: z.boolean(),
  interval_seconds: z.number().int(),
  market_hours_only: z.boolean(),
  execution_policy: ExecutionPolicySchema,
  /** What a run really may do. Null when the strategy is missing, absent on older servers. */
  effective_execution_policy: ExecutionPolicySchema.nullish(),
  last_run_at_utc: z.string().nullable(),
  last_status: z.string().nullable(),
  last_error: z.string().nullable(),
  /** `code:symbol` of what the last run could not protect or sell. Absent on older servers. */
  notices: z.array(z.string()).optional(),
  /** The three below are absent on older servers. */
  holdings: z.array(ShareProtectionSchema).optional(),
  outside_trading: z.array(OutsideTradingSchema).optional(),
  /** Stocks of which the strategy sells every share of the account, whoever bought them. */
  whole_positions: z.array(z.string()).optional(),
  created_at_utc: z.string(),
  updated_at_utc: z.string(),
});
export type StrategySchedule = z.infer<typeof StrategyScheduleSchema>;
export const StrategyScheduleListSchema = z.array(StrategyScheduleSchema);

export const ScheduleCreateRequestSchema = z.object({
  schedule_id: z.string().min(1).max(64),
  workflow_id: z.string().min(1).max(64),
  name: z.string().min(1).max(128),
  enabled: z.boolean().default(false),
  interval_seconds: z.number().int().min(10).max(86400).default(300),
  market_hours_only: z.boolean().default(true),
  execution_policy: ExecutionPolicySchema.default("DRY_RUN"),
  /** The owner read that a stock of this strategy is also traded outside the app. */
  confirm_outside_trading: z.literal(true).optional(),
});
export type ScheduleCreateRequest = z.infer<typeof ScheduleCreateRequestSchema>;

export const StrategyRunSummarySchema = z.object({
  run_id: z.string(),
  workflow_id: z.string(),
  schedule_id: z.string(),
  mode: z.enum(["backtest", "paper", "live"]),
  execution_policy: ExecutionPolicySchema,
  as_of_utc: z.string(),
  status: z.string(),
  intents_emitted: z.number().int().nonnegative(),
  orders_submitted: z.number().int().nonnegative(),
  orders_rejected: z.number().int().nonnegative(),
  halted_reason: z.string().nullable(),
  messages: z.array(z.string()),
});
export type StrategyRunSummary = z.infer<typeof StrategyRunSummarySchema>;
