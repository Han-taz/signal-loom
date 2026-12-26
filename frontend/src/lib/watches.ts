import { z } from "zod";

import { NothingSchema, requestJson, sendJson } from "@/lib/http";
import { DecimalStringSchema, SymbolSchema } from "@/lib/schemas";

const InstantSchema = z.string().datetime({ offset: true });

export const WatchConditionSchema = z.discriminatedUnion("kind", [
  z.object({ kind: z.literal("price"), symbol: SymbolSchema, operator: z.enum(["gte", "lte"]), price: DecimalStringSchema }),
  z.object({ kind: z.literal("time"), at: z.string(), timezone: z.enum(["Asia/Seoul", "America/New_York"]), repeat: z.enum(["once", "daily"]) }),
]);
export type WatchCondition = z.infer<typeof WatchConditionSchema>;

export const WatchSchema = z.object({
  watch_id: z.string(),
  condition: WatchConditionSchema,
  note: z.string(),
  status: z.enum(["active", "triggered", "expired"]),
  created_by: z.enum(["user", "agent"]),
  expires_at_utc: InstantSchema,
  last_error: z.string().nullable(),
  last_triggered_at_utc: InstantSchema.nullable(),
  last_price: DecimalStringSchema.nullable(),
  /** `handed_over`: the notifier took it. Nobody knows whether it arrived. */
  notice: z.enum(["none", "pending", "handed_over", "no_channel"]),
});
export type Watch = z.infer<typeof WatchSchema>;

const WatchListSchema = z.object({ watches: z.array(WatchSchema), active_count: z.number().int(), active_limit: z.number().int() });
export type WatchList = z.infer<typeof WatchListSchema>;

export const listWatches = (signal?: AbortSignal): Promise<WatchList> => requestJson("/watches", WatchListSchema, { signal });
export const createWatch = (body: { condition: WatchCondition; note: string; expires_in_days: number }): Promise<Watch> =>
  requestJson("/watches", WatchSchema, sendJson("POST", body));
export const deleteWatch = (id: string): Promise<void> =>
  requestJson(`/watches/${encodeURIComponent(id)}`, NothingSchema, sendJson("DELETE"));
