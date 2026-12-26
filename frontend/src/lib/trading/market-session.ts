export type MarketRegion = "kr" | "us";

const SESSIONS = {
  kr: { timeZone: "Asia/Seoul", open: 9 * 60, close: 15 * 60 + 30 },
  us: { timeZone: "America/New_York", open: 9 * 60 + 30, close: 16 * 60 },
} as const;

function localFormat(region: MarketRegion): Intl.DateTimeFormat {
  return new Intl.DateTimeFormat("en-US", {
    timeZone: SESSIONS[region].timeZone,
    weekday: "short", hour: "2-digit", minute: "2-digit", hourCycle: "h23",
    year: "numeric", month: "2-digit", day: "2-digit",
  });
}

// Building a formatter costs far more than using one, and a chart formats thousands of dates.
const FORMATS = { kr: localFormat("kr"), us: localFormat("us") };

function localParts(region: MarketRegion, at: Date): Record<string, string> {
  return Object.fromEntries(FORMATS[region].formatToParts(at).map(({ type, value }) => [type, value]));
}

/**
 * Whether the clock is inside regular hours. Same rule as `engine/market_hours.py`: weekdays only,
 * public holidays not known. Callers must not call this "open".
 */
export function inRegularHours(region: MarketRegion, at: Date): boolean {
  const parts = localParts(region, at);
  if (parts.weekday === "Sat" || parts.weekday === "Sun") return false;
  const minutes = Number(parts.hour) * 60 + Number(parts.minute);
  return minutes >= SESSIONS[region].open && minutes < SESSIONS[region].close;
}

/** The exchange's own calendar date (YYYY-MM-DD) for an instant. */
export function tradingDate(region: MarketRegion, at: Date): string {
  const { year, month, day } = localParts(region, at);
  return `${year}-${month}-${day}`;
}
