import { z } from "zod";

import { requestJson } from "@/lib/http";

const InstantSchema = z.string().datetime({ offset: true });

export const MarketStateSchema = z.object({
  market: z.enum(["kr", "us"]),
  is_open: z.boolean(),
  holiday_name: z.string().nullable(),
  /** The running session, or the next one. */
  session_opens_at_utc: InstantSchema,
  session_closes_at_utc: InstantSchema,
});
export type MarketState = z.infer<typeof MarketStateSchema>;

export const MarketCalendarSchema = z.object({
  markets: z.array(MarketStateSchema),
  calendar_status: z.enum(["ok", "expiring_soon", "out_of_range"]),
  valid_until: z.string(),
});
export type MarketCalendar = z.infer<typeof MarketCalendarSchema>;

export function getMarketCalendar(signal?: AbortSignal): Promise<MarketCalendar> {
  return requestJson("/market/calendar", MarketCalendarSchema, { signal });
}
