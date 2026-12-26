import { z } from "zod";

import type { SignalLoomApiClient } from "@/lib/api";
import type { MarketRegion } from "@/lib/trading/market-session";

const CalendarSchema = z.object({
  markets: z.array(z.object({
    market: z.enum(["kr", "us"]),
    is_open: z.boolean(),
    holiday_name: z.string().nullable(),
    /** Of the running session, or the next one. */
    session_opens_at_utc: z.string(),
  })),
  calendar_status: z.enum(["ok", "expiring_soon", "out_of_range"]),
});
export type MarketCalendar = z.infer<typeof CalendarSchema>;

export const readMarketCalendar = (client: SignalLoomApiClient, signal?: AbortSignal): Promise<MarketCalendar> =>
  client.request("/api/v1/market/calendar", CalendarSchema, { method: "GET", signal });

export interface SessionState { open: boolean; holiday: string | null; opensAt: string }

/** Open when any market of the strategy is open. Otherwise the one that opens first. */
export function sessionState(calendar: MarketCalendar, regions: readonly MarketRegion[]): SessionState | null {
  const markets = calendar.markets.filter(({ market }) => regions.includes(market))
    .sort((a, b) => Number(b.is_open) - Number(a.is_open) || a.session_opens_at_utc.localeCompare(b.session_opens_at_utc));
  const [first] = markets;
  return first ? { open: first.is_open, holiday: first.holiday_name, opensAt: first.session_opens_at_utc } : null;
}
