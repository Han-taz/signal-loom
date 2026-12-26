import { describe, expect, it } from "vitest";

import { marketState, type MarketCalendar } from "@/lib/trading/market-calendar";
import type { Resource } from "@/lib/trading/resource";

const calendar = (patch: Partial<MarketCalendar["markets"][number]>): Resource<MarketCalendar> => ({ kind: "ready", loadedAt: 0, data: {
  calendar_status: "ok", valid_until: "2027-12-31",
  markets: [{ market: "kr", local_date: "2026-12-25", holiday_name: null, session_opens_at_utc: "2026-12-28T00:00:00Z", session_closes_at_utc: "2026-12-28T06:30:00Z", ...patch }],
} });

describe("market state", () => {
  it("says closed on a holiday, although the clock is inside regular hours", () => {
    expect(marketState(calendar({ holiday_name: "성탄절" }), "kr", new Date("2026-12-25T02:00:00Z")))
      .toEqual({ kind: "closed", holiday: "성탄절", opensAt: "2026-12-28T00:00:00Z" });
  });

  it("opens and closes on time between two reads", () => {
    const session = calendar({ local_date: "2026-12-28" });
    expect(marketState(session, "kr", new Date("2026-12-27T23:59:59Z")).kind).toBe("closed");
    expect(marketState(session, "kr", new Date("2026-12-28T00:00:00Z")).kind).toBe("open");
    expect(marketState(session, "kr", new Date("2026-12-28T06:30:00Z")).kind).toBe("closed");
  });

  it("falls back to the clock without a calendar, and when the last session it knows is over", () => {
    const monday = new Date("2026-12-28T02:00:00Z");
    expect(marketState({ kind: "error", error: "down" }, "kr", monday)).toEqual({ kind: "clock_only", regularHours: true });
    expect(marketState(calendar({}), "kr", new Date("2026-12-29T02:00:00Z"))).toEqual({ kind: "clock_only", regularHours: true });
    expect(marketState(calendar({}), "us", monday)).toEqual({ kind: "clock_only", regularHours: false });
  });
});
