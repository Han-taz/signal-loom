/** The quant API: validation jobs, trust tests and the strategy verdict. Contract: docs/subsystems/quant-analysis.md. */
import { z } from "zod";

import type { SignalLoomApiClient } from "@/lib/api";
import { CurrencySchema, DecimalStringSchema, SymbolSchema, type SymbolId } from "@/lib/schemas";
import type { WorkflowGraph } from "@/lib/workflow-schemas";

/** `value` is null exactly when `missing_reason` says why. */
const QuantStatSchema = z.object({
  value: DecimalStringSchema.nullable(),
  low: DecimalStringSchema.nullable(),
  high: DecimalStringSchema.nullable(),
  sample: z.number().int().nonnegative(),
  missing_reason: z.string().nullable(),
});
export type QuantStat = z.infer<typeof QuantStatSchema>;

/** The checks this version of the UI can explain. The server may add others. */
export const CHECK_NAMES = ["sample", "luck", "concentration", "holding", "unseen", "costs", "reshuffle", "sensitivity", "attempts"] as const;
export type CheckName = (typeof CHECK_NAMES)[number];
const CheckSchema = z.object({
  name: z.string(),
  status: z.enum(["pass", "weak", "fail", "not_applicable", "not_enough_data", "not_run", "running", "unknown"]).catch("unknown"),
  reasons: z.array(z.string()),
  numbers: z.record(z.string(), DecimalStringSchema),
});
export type QuantCheck = z.infer<typeof CheckSchema>;

/** An outcome from a newer server reads as `unknown`, which is never shown as good news. */
export const OverallSchema = z.enum(["paper_ready", "review", "not_enough_evidence", "holding_plan", "checking", "unknown"]).catch("unknown");
export type Overall = z.infer<typeof OverallSchema>;
const TestVerdictSchema = z.enum(["pass", "weak", "fail", "not_enough_data", "unknown"]).catch("unknown");
export type TestVerdict = z.infer<typeof TestVerdictSchema>;

const FillTimingSchema = z.enum(["next_open", "same_close"]);

const AssumptionsSchema = z.object({
  first_day: z.string(),
  last_day: z.string(),
  sessions: z.number().int(),
  currency: CurrencySchema,
  initial_cash: DecimalStringSchema,
  commission_rate: DecimalStringSchema,
  slippage_rate: DecimalStringSchema,
  sell_tax_rate: DecimalStringSchema.nullable(),
  fill_timing: FillTimingSchema,
  risk_free_annual: DecimalStringSchema,
  seed: z.number().int(),
  symbols: z.array(z.object({
    symbol: SymbolSchema,
    basis: z.enum(["split_adjusted", "split_and_dividend_adjusted"]),
    first_day: z.string(),
    last_day: z.string(),
    bar_count: z.number().int(),
    listed_since: z.string().nullable(),
    fetched_at_utc: z.string(),
  })),
});
export type Assumptions = z.infer<typeof AssumptionsSchema>;

const PeriodSchema = z.object({
  first_day: z.string(),
  last_day: z.string(),
  total_return: QuantStatSchema,
  cagr: QuantStatSchema,
  sharpe: QuantStatSchema,
  max_drawdown: QuantStatSchema,
  closed_trades: z.number().int().nonnegative(),
});
export type PeriodStats = z.infer<typeof PeriodSchema>;

const BenchmarkSchema = z.object({
  kind: z.enum(["buy_and_hold", "matched_exposure"]),
  exposure: DecimalStringSchema,
  total_return: QuantStatSchema,
  cagr: QuantStatSchema,
  sharpe: QuantStatSchema,
  max_drawdown: QuantStatSchema,
  excess_cagr: QuantStatSchema,
});

const HeadlineSchema = z.object({
  cagr: QuantStatSchema,
  excess_cagr: QuantStatSchema,
  max_drawdown: QuantStatSchema,
  closed_trades: z.number().int().nonnegative(),
  trade_unit: z.enum(["round_trip", "rebalance_sell"]),
  rejected_orders: z.number().int().nonnegative(),
});

const SummarySchema = z.object({
  headline: HeadlineSchema,
  seen: PeriodSchema,
  unseen: PeriodSchema,
  benchmarks: z.array(BenchmarkSchema),
  checks: z.array(CheckSchema),
  expected_cagr: QuantStatSchema,
  expected_max_drawdown: QuantStatSchema,
  assumptions: AssumptionsSchema,
  warnings: z.array(z.string()),
  /** Only for a strategy that keeps fixed weights and nothing else. */
  holding_plan: z.object({
    rebalances: z.number().int().nonnegative(),
    costs_paid: DecimalStringSchema,
    yearly_cost_rate: QuantStatSchema,
    volatility: QuantStatSchema,
    worst_12_months: QuantStatSchema,
    max_drawdown: QuantStatSchema,
    longest_underwater_sessions: z.number().int().nonnegative(),
  }).nullish(),
  tunable: z.boolean(),
});
export type HoldingPlan = NonNullable<z.infer<typeof SummarySchema>["holding_plan"]>;
export type ValidationSummary = z.infer<typeof SummarySchema>;

const BinSchema = z.object({ low: DecimalStringSchema, high: DecimalStringSchema, count: z.number().int().nonnegative() });
export type HistogramBin = z.infer<typeof BinSchema>;

const testFields = { verdict: TestVerdictSchema, reasons: z.array(z.string()) };
const RandomSchema = z.object({
  ...testFields,
  p_value: QuantStatSchema,
  strategy_return: QuantStatSchema,
  random_median: QuantStatSchema,
  random_low: QuantStatSchema,
  random_high: QuantStatSchema,
  distribution: z.array(BinSchema),
  draws: z.number().int(),
});

const ClosedTradeSchema = z.object({
  symbol: z.string(),
  opened: z.string(),
  closed: z.string(),
  bought_amount: DecimalStringSchema,
  sold_amount: DecimalStringSchema,
  costs: DecimalStringSchema,
  pnl: DecimalStringSchema,
  return_rate: DecimalStringSchema.nullable(),
});
export type ClosedTrade = z.infer<typeof ClosedTradeSchema>;

const ValidationResultSchema = z.object({
  kind: z.literal("validation"),
  summary: SummarySchema,
  performance: z.object({
    volatility: QuantStatSchema,
    sharpe: QuantStatSchema,
    sortino: QuantStatSchema,
    calmar: QuantStatSchema,
    beta: QuantStatSchema,
    alpha: QuantStatSchema,
    exposure: QuantStatSchema,
    turnover: QuantStatSchema,
    skewness: QuantStatSchema,
    kurtosis: QuantStatSchema,
  }),
  monthly: z.array(z.object({ year: z.number().int(), month: z.number().int(), value: DecimalStringSchema.nullable(), missing_reason: z.string().nullable() })),
  trades: z.object({
    trades: z.array(ClosedTradeSchema),
    open_trades: z.number().int(),
    win_rate: QuantStatSchema,
    average_win: QuantStatSchema,
    average_loss: QuantStatSchema,
    profit_factor: QuantStatSchema,
    percentile_5: QuantStatSchema,
    median_return: QuantStatSchema,
    percentile_95: QuantStatSchema,
    average_holding_days: QuantStatSchema,
  }),
  rejections: z.array(z.object({ reason: z.string(), count: z.number().int() })),
  curve: z.object({
    days: z.array(z.string()),
    strategy: z.array(DecimalStringSchema),
    buy_and_hold: z.array(DecimalStringSchema),
    matched_exposure: z.array(DecimalStringSchema),
  }),
  /** One traded symbol: the same holding periods on random dates. */
  random_entry: RandomSchema.nullable(),
  /** A ranked universe: as many symbols picked at random on the same dates. */
  random_picks: RandomSchema.extend({ modelled_return: QuantStatSchema.optional(), members: z.number().int(), members_ahead: z.number().int() }).nullish(),
  /** Missing for a fixed mix, and in results of an older server. */
  concentration: z.object({
    ...testFields,
    trades: z.number().int(),
    net_profit: DecimalStringSchema,
    best_trade: z.object({ symbol: z.string(), opened: z.string(), closed: z.string().nullable(), pnl: DecimalStringSchema }).nullable(),
    best_trade_share: QuantStatSchema,
    return_without_best_trade: QuantStatSchema,
    best_days: z.number().int(),
    return_without_best_days: QuantStatSchema,
  }).nullish(),
  bootstrap: z.object({
    ...testFields,
    cagr: QuantStatSchema,
    max_drawdown: QuantStatSchema,
    losing_share: QuantStatSchema,
    distribution: z.array(BinSchema),
    block: z.number().int(),
    draws: z.number().int(),
  }),
  cost_stress: z.object({
    ...testFields,
    multiples: z.array(DecimalStringSchema),
    returns: z.array(QuantStatSchema),
    break_even_multiple: QuantStatSchema,
  }),
});
export type ValidationResult = z.infer<typeof ValidationResultSchema>;

const AxisSchema = z.object({ node_id: z.string(), field: z.string(), values: z.array(DecimalStringSchema) });
export type ParameterAxis = z.infer<typeof AxisSchema>;

const ParameterPlaneSchema = z.object({
  kind: z.literal("parameter_plane"),
  axes: z.array(AxisSchema),
  chosen: z.tuple([z.number().int(), z.number().int()]),
  cells: z.array(z.object({
    row: z.number().int(),
    column: z.number().int(),
    sharpe: QuantStatSchema,
    cagr: QuantStatSchema,
    max_drawdown: QuantStatSchema,
    closed_trades: z.number().int(),
  })),
  test: z.object({ ...testFields, chosen_sharpe: QuantStatSchema, neighbour_median: QuantStatSchema, neighbour_ratio: QuantStatSchema, chosen_on_edge: z.boolean() }),
  assumptions: AssumptionsSchema,
});
export type ParameterPlane = z.infer<typeof ParameterPlaneSchema>;

const WalkForwardSchema = z.object({
  kind: z.literal("walk_forward"),
  axes: z.array(AxisSchema),
  test: z.object({
    ...testFields,
    choices: z.array(z.object({
      fold: z.object({ train_start: z.string(), test_start: z.string(), test_end: z.string() }),
      cell_id: z.string().nullable(),
      train_sharpe: QuantStatSchema,
    })),
    test_curve: z.array(z.object({ day: z.string(), value: DecimalStringSchema.nullable() })),
    train_sharpe: QuantStatSchema,
    test_sharpe: QuantStatSchema,
    efficiency: QuantStatSchema,
  }),
  assumptions: AssumptionsSchema,
});
export type WalkForward = z.infer<typeof WalkForwardSchema>;

const JobKindSchema = z.enum(["validation", "parameter_plane", "walk_forward"]);
export type JobKind = z.infer<typeof JobKindSchema>;
const JobStateSchema = z.enum(["queued", "running", "succeeded", "failed", "cancelled", "interrupted"]);

const QuantJobSchema = z.object({
  job_id: z.string(),
  kind: JobKindSchema,
  /** Not run with the default settings, so it can never be the verdict. */
  what_if: z.boolean().default(false),
  state: JobStateSchema,
  workflow_id: z.string(),
  revision: z.number().int().nullable(),
  done: z.number().int().nonnegative(),
  total: z.number().int().nonnegative(),
  eta_seconds: z.number().int().nonnegative().nullable(),
  result: z.discriminatedUnion("kind", [ValidationResultSchema, ParameterPlaneSchema, WalkForwardSchema]).nullable(),
  error: z.string().nullable(),
});
export type QuantJob = z.infer<typeof QuantJobSchema>;

const VerdictSchema = z.object({
  revision: z.number().int(),
  job_id: z.string(),
  tested_at_utc: z.string(),
  overall: OverallSchema,
  checks: z.array(CheckSchema),
  summary: SummarySchema,
  unseen_period: z.enum(["fresh", "used"]),
  /** Other versions whose return, and others whose signals only, had shown the unseen period. */
  earlier_versions: z.number().int().nonnegative(),
  previewed_versions: z.number().int().nonnegative().default(0),
});
export type StrategyVerdict = z.infer<typeof VerdictSchema>;

const VerdictViewSchema = z.object({
  workflow_id: z.string(),
  revision: z.number().int(),
  status: z.enum(["never_tested", "current", "stale"]),
  overall: OverallSchema.nullable(),
  verdict: VerdictSchema.nullable(),
  /** The newest job of each kind for the saved rule, whatever became of it. */
  recent_jobs: z.array(z.object({ job_id: z.string(), kind: JobKindSchema, state: JobStateSchema })),
});
export type VerdictView = z.infer<typeof VerdictViewSchema>;

const VerdictRowSchema = z.object({
  workflow_id: z.string(),
  status: z.enum(["never_tested", "current", "stale"]),
  overall: OverallSchema.nullable(),
});
export type VerdictRow = z.infer<typeof VerdictRowSchema>;

const TunableSchema = z.object({ node_id: z.string(), field: z.string(), value: DecimalStringSchema, suggested: z.array(DecimalStringSchema) });
export type TunableParameter = z.infer<typeof TunableSchema>;

const PortfolioSchema = z.object({
  sample: z.number().int(),
  correlations: z.array(z.object({ first: z.string(), second: z.string(), correlation: QuantStatSchema })),
  cagr: QuantStatSchema,
  sharpe: QuantStatSchema,
  max_drawdown: QuantStatSchema,
});
export type PortfolioReport = z.infer<typeof PortfolioSchema>;

/** Every omitted value is the product default. Zero cost has to be sent as "0". */
export interface RunSettings {
  start?: string | null;
  end?: string | null;
  initial_cash?: string | null;
  commission_rate?: string | null;
  slippage_rate?: string | null;
  sell_tax_rate?: string | null;
  fill_timing?: "next_open" | "same_close";
  risk_free_annual?: string;
  seed?: number;
}

export interface AxisRequest { node_id: string; field: string; values: string[] }
export type QuantTask = { workflow_id: string; settings: RunSettings } & (
  | { kind: "validation" }
  | { kind: "parameter_plane"; axes: AxisRequest[] }
  | { kind: "walk_forward"; axes: AxisRequest[]; train_years: number; test_years: number }
);

const post = (body: unknown, signal?: AbortSignal): RequestInit => ({ method: "POST", body: JSON.stringify(body), signal });
const read = (signal?: AbortSignal): RequestInit => ({ method: "GET", signal });

/** The same task always answers with the same job, finished or not. */
export const startQuantJob = (client: SignalLoomApiClient, task: QuantTask): Promise<QuantJob> =>
  client.request("/api/v1/quant/jobs", QuantJobSchema, post({ task }));

export const getQuantJob = (client: SignalLoomApiClient, jobId: string, signal?: AbortSignal): Promise<QuantJob> =>
  client.request(`/api/v1/quant/jobs/${encodeURIComponent(jobId)}`, QuantJobSchema, read(signal));

export const cancelQuantJob = (client: SignalLoomApiClient, jobId: string): Promise<QuantJob> =>
  client.request(`/api/v1/quant/jobs/${encodeURIComponent(jobId)}/cancel`, QuantJobSchema, post({}));

export const getVerdict = (client: SignalLoomApiClient, workflowId: string, signal?: AbortSignal): Promise<VerdictView> =>
  client.request(`/api/v1/quant/verdicts/${encodeURIComponent(workflowId)}`, VerdictViewSchema, read(signal));

export const listVerdictRows = (client: SignalLoomApiClient, signal?: AbortSignal): Promise<VerdictRow[]> =>
  client.request("/api/v1/quant/verdicts", z.array(VerdictRowSchema), read(signal));

export const listTunable = (client: SignalLoomApiClient, workflow: WorkflowGraph, signal?: AbortSignal): Promise<TunableParameter[]> =>
  client.request("/api/v1/quant/parameters", z.array(TunableSchema), post({ workflow }, signal));

export type PortfolioMember = { job_id: string; weight: string } | { symbol: SymbolId; weight: string };
export const analyzePortfolio = (client: SignalLoomApiClient, members: readonly PortfolioMember[], signal?: AbortSignal): Promise<PortfolioReport> =>
  client.request("/api/v1/quant/portfolio", PortfolioSchema, post({ members }, signal));
