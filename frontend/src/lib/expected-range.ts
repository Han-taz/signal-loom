import { z } from "zod";

import { decimalSign } from "@/lib/format";
import { requestJson } from "@/lib/http";
import { WireDecimalSchema } from "@/lib/radar-schemas";

const VerdictSchema = z.object({
  status: z.enum(["never_tested", "current", "stale"]),
  verdict: z.object({
    summary: z.object({ expected_cagr: z.object({ low: WireDecimalSchema.nullish(), high: WireDecimalSchema.nullish() }) }),
  }).nullable(),
});

/** Yearly return the test expects, as fractions from the 5th to the 95th percentile. */
export type ExpectedRange = { kind: "untested" | "stale" | "missing" | "unread" } | { kind: "range"; low: string; high: string };

async function getExpectedRange(workflowId: string, signal: AbortSignal): Promise<ExpectedRange> {
  const { status, verdict } = await requestJson(`/quant/verdicts/${encodeURIComponent(workflowId)}`, VerdictSchema, { signal });
  if (status !== "current") return { kind: status === "stale" ? "stale" : "untested" };
  const { low, high } = verdict?.summary.expected_cagr ?? {};
  // A test without trades has a range of zero to zero, which says nothing.
  return low && high && (decimalSign(low) !== 0 || decimalSign(high) !== 0) ? { kind: "range", low, high } : { kind: "missing" };
}

/** One entry per strategy. One that could not be read says so and leaves the others alone. */
export async function getExpectedRanges(workflowIds: readonly string[], signal: AbortSignal): Promise<Map<string, ExpectedRange>> {
  return new Map(await Promise.all(workflowIds.map(async (id) =>
    [id, await getExpectedRange(id, signal).catch((): ExpectedRange => ({ kind: "unread" }))] as const)));
}
