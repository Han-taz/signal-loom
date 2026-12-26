import { z } from "zod";

import type { SignalLoomApiClient } from "@/lib/api";
import { inRegularHours, tradingDate, type MarketRegion } from "@/lib/trading/market-session";
import { resourceData, type Resource } from "@/lib/trading/resource";

export const MarketCalendarSchema = z.object({
  markets: z.array(z.object({
    market: z.enum(["kr", "us"]),
    local_date: z.string(),
    holiday_name: z.string().nullable(),
    /** The running session, or the next one. */
    session_opens_at_utc: z.string().datetime({ offset: true }),
    session_closes_at_utc: z.string().datetime({ offset: true }),
  })),
  calendar_status: z.enum(["ok", "expiring_soon", "out_of_range"]),
  valid_until: z.string(),
});
export type MarketCalendar = z.infer<typeof MarketCalendarSchema>;

export const getMarketCalendar = (client: SignalLoomApiClient, signal?: AbortSignal) =>
  client.request("/api/v1/market/calendar", MarketCalendarSchema, { signal });

export type MarketState =
  | { kind: "open"; closesAt: string }
  | { kind: "closed"; holiday: string | null; opensAt: string }
  /** No calendar. The clock alone cannot tell a holiday, so nothing may be called open. */
  | { kind: "clock_only"; regularHours: boolean };

/** Compares the session with the clock, so the state changes on time between two reads. */
export function marketState(calendar: Resource<MarketCalendar>, region: MarketRegion, now: Date): MarketState {
  const market = resourceData(calendar)?.markets.find((item) => item.market === region);
  const opens = market ? Date.parse(market.session_opens_at_utc) : 0;
  const closes = market ? Date.parse(market.session_closes_at_utc) : 0;
  // A session that already ended says nothing about today, and only a new read can.
  if (!market || now.getTime() >= closes && tradingDate(region, now) !== tradingDate(region, new Date(closes))) {
    return { kind: "clock_only", regularHours: inRegularHours(region, now) };
  }
  if (now.getTime() >= opens && now.getTime() < closes) return { kind: "open", closesAt: market.session_closes_at_utc };
  return { kind: "closed", holiday: market.local_date === tradingDate(region, now) ? market.holiday_name : null, opensAt: market.session_opens_at_utc };
}

/** Short state for a badge, and the time of the next change for its tooltip. */
export function describeMarket(state: MarketState, locale: "ko" | "en"): { open: boolean; text: string; detail: string } {
  const ko = locale === "ko";
  const when = (iso: string) => new Date(iso).toLocaleString(locale, { month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
  switch (state.kind) {
    case "open":
      return { open: true, text: ko ? "개장" : "open", detail: ko ? `${when(state.closesAt)}에 닫습니다.` : `Closes ${when(state.closesAt)}.` };
    case "closed":
      return {
        open: false, text: state.holiday !== null ? (ko ? "휴장" : "holiday") : ko ? "폐장" : "closed",
        detail: [state.holiday && `${state.holiday}.`, ko ? `${when(state.opensAt)}에 엽니다.` : `Opens ${when(state.opensAt)}.`].filter(Boolean).join(" "),
      };
    case "clock_only":
      return { open: state.regularHours, text: state.regularHours ? (ko ? "정규장 시간" : "regular hours") : ko ? "장외 시간" : "off hours", detail: "" };
    default: {
      const _exhaustive: never = state;
      return _exhaustive;
    }
  }
}
