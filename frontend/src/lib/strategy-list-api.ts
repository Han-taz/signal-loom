/** What the strategy list reads and writes beyond the workflow routes in `api.ts`. */
import { z } from "zod";

import type { SignalLoomApiClient } from "@/lib/api";
import { OverallSchema, type Overall } from "@/lib/quant";
import { DecimalStringSchema } from "@/lib/schemas";
import { StrategyScheduleListSchema, WorkflowGraphListSchema, type StrategySchedule, type WorkflowGraph } from "@/lib/workflow-schemas";

/** The server's largest page. A shorter one would hide strategies without saying so. */
const EVERY = 500;

/** `value` is null exactly when `missing_reason` says why. */
const StatSchema = z.object({ value: DecimalStringSchema.nullable(), missing_reason: z.string().nullable() });
export type ListStat = z.infer<typeof StatSchema>;

export type ListOverall = Overall;

const VerdictRowSchema = z.object({
  workflow_id: z.string(),
  revision: z.number().int(),
  status: z.enum(["never_tested", "current", "stale"]),
  overall: OverallSchema.nullable(),
  headline: z.object({
    cagr: StatSchema,
    excess_cagr: StatSchema,
    max_drawdown: StatSchema,
    closed_trades: z.number().int().nonnegative(),
    trade_unit: z.enum(["round_trip", "rebalance_sell"]),
  }).nullable(),
  tested_revision: z.number().int().nullable(),
  tested_at_utc: z.string().nullable(),
});
export type VerdictRow = z.infer<typeof VerdictRowSchema>;

/** Only what the list shows beyond the row: the fair benchmark and, for a stale row, what it said. */
const VerdictDetailSchema = z.object({
  verdict: z.object({
    overall: OverallSchema,
    summary: z.object({
      benchmarks: z.array(z.object({ kind: z.string(), excess_cagr: StatSchema })),
    }),
  }).nullable(),
});
export type VerdictDetail = z.infer<typeof VerdictDetailSchema>["verdict"];

const EditTimeSchema = z.object({ workflow_id: z.string(), updated_at_utc: z.string() });

export const listAllWorkflows = (client: SignalLoomApiClient, signal?: AbortSignal): Promise<WorkflowGraph[]> =>
  client.request(`/api/v1/workflows?limit=${EVERY}`, WorkflowGraphListSchema, { method: "GET", signal });

export const listEditTimes = async (client: SignalLoomApiClient, signal?: AbortSignal): Promise<Map<string, string>> => {
  const rows = await client.request(`/api/v1/workflow-edit-times?limit=${EVERY}`, z.array(EditTimeSchema), { method: "GET", signal });
  return new Map(rows.map((row) => [row.workflow_id, row.updated_at_utc]));
};

export const listAllSchedules = (client: SignalLoomApiClient, signal?: AbortSignal): Promise<StrategySchedule[]> =>
  client.request(`/api/v1/schedules?limit=${EVERY}`, StrategyScheduleListSchema, { method: "GET", signal });

export const listVerdicts = (client: SignalLoomApiClient, signal?: AbortSignal): Promise<VerdictRow[]> =>
  client.request("/api/v1/quant/verdicts", z.array(VerdictRowSchema), { method: "GET", signal });

export const getVerdictDetail = async (client: SignalLoomApiClient, workflowId: string, signal?: AbortSignal): Promise<VerdictDetail> =>
  (await client.request(`/api/v1/quant/verdicts/${encodeURIComponent(workflowId)}`, VerdictDetailSchema, { method: "GET", signal })).verdict;

const DependenciesSchema = z.object({
  schedules: z.array(z.object({ schedule_id: z.string(), name: z.string(), enabled: z.boolean() })),
});
export type ScheduleDependency = z.infer<typeof DependenciesSchema>["schedules"][number];

/** The schedules that run this strategy, as the server sees them now. */
export const listScheduleDependencies = async (client: SignalLoomApiClient, workflowId: string, signal?: AbortSignal): Promise<ScheduleDependency[]> =>
  (await client.request(`/api/v1/workflows/${encodeURIComponent(workflowId)}/dependencies`, DependenciesSchema, { method: "GET", signal })).schedules;

/** A free name that says the rule, or null when the rule is too complex for a short one. `graph` is JSON. */
export async function suggestStrategyName(client: SignalLoomApiClient, graph: string, signal?: AbortSignal): Promise<string | null> {
  const { name } = await client.request("/api/v1/workflows/name", z.object({ name: z.string().nullable() }), { method: "POST", body: graph, signal });
  return name;
}
