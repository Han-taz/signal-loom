import { describe, expect, it } from "vitest";

import { fillMarkers, loadStart, rangeAvailability, rangeStart, roundToTick, toChartBars } from "@/components/chart/chart-data";
import { dateToLogical } from "@/components/chart/drawings-primitive";
import type { OrderRecord } from "@/lib/schemas";
import { orderFor } from "@/test/fake-server";

const KR = { exchange: "KRX", ticker: "005930" } as const;
const US = { exchange: "NASDAQ", ticker: "AAPL" } as const;
const TODAY = new Date("2026-12-25T08:00:00Z");

function bar(symbol: typeof KR | typeof US, timestamp_utc: string, close = "100") {
  return { symbol, timestamp_utc, open: close, high: close, low: close, close, volume: 1 };
}

describe("dates", () => {
  it("uses the exchange's own date, not the browser's or UTC's", () => {
    expect(toChartBars(KR, [bar(KR, "2026-12-23T23:30:00Z")])[0]?.date).toBe("2026-12-24");
    expect(toChartBars(US, [bar(US, "2026-12-24T02:00:00Z")])[0]?.date).toBe("2026-12-23");
  });

  it("keeps one bar per date, oldest first, and the exact price text", () => {
    const bars = toChartBars(KR, [bar(KR, "2026-12-24T06:30:00Z", "183900"), bar(KR, "2026-12-23T06:30:00Z", "1.10"), bar(KR, "2026-12-24T06:30:00Z", "184000")]);
    expect(bars.map(({ date, close }) => [date, close])).toEqual([["2026-12-23", "1.10"], ["2026-12-24", "184000"]]);
  });
});

describe("ranges", () => {
  it("loads extra days so an average exists at the left edge, within ten years", () => {
    expect(rangeStart("1y", TODAY)).toBe("2025-12-25");
    expect(loadStart("1y", TODAY, 120) < "2025-07-01").toBe(true);
    expect(loadStart("10y", TODAY, 240)).toBe("2016-12-25");
  });

  it("disables a range that cannot show more than a shorter one, with the reason", () => {
    const listed = { listedSince: "2025-06-01", serverOldest: null };
    expect(rangeAvailability("3y", TODAY, listed)).toEqual({ available: true });
    expect(rangeAvailability("5y", TODAY, listed)).toEqual({ available: false, reason: "listed_later", since: "2025-06-01" });
    expect(rangeAvailability("5y", TODAY, { listedSince: null, serverOldest: "2025-07-01" })).toMatchObject({ available: false, reason: "server_limit" });
    expect(rangeAvailability("10y", TODAY, { listedSince: null, serverOldest: null })).toEqual({ available: true });
  });
});

describe("fill markers", () => {
  const bars = toChartBars(KR, [bar(KR, "2026-12-23T06:30:00Z"), bar(KR, "2026-12-24T06:30:00Z")]);
  const fill = (key: string, patch: Partial<OrderRecord>) => ({
    ...orderFor({ strategy_id: "s", run_id: key, symbol: KR, side: "buy", quantity: "5", spec: { kind: "market" }, reference_price: "1", rationale: "" }),
    idempotency_key: key, updated_at_utc: "2026-12-24T01:00:00Z", filled_qty: "5", ...patch,
  });

  it("adds up fills of one day and side, and points at the newest order", () => {
    const markers = fillMarkers(KR, [fill("a", {}), fill("b", { filled_qty: "2", updated_at_utc: "2026-12-24T05:00:00Z" }), fill("c", { side: "sell", filled_qty: "1" })], bars);
    expect(markers).toEqual([
      { id: "fill:2026-12-24:buy", date: "2026-12-24", side: "buy", quantity: "7", orderKey: "b" },
      { id: "fill:2026-12-24:sell", date: "2026-12-24", side: "sell", quantity: "1", orderKey: "c" },
    ]);
  });

  it("leaves out unfilled orders, other symbols and days without a bar", () => {
    expect(fillMarkers(KR, [fill("a", { filled_qty: "0" }), fill("b", { symbol: US }), fill("c", { updated_at_utc: "2026-12-20T01:00:00Z" })], bars)).toEqual([]);
  });
});

describe("prices an order can have", () => {
  it.each([[1_234.4, "1234"], [4_321, "4320"], [18_763, "18760"], [47_123, "47100"], [183_949, "183900"], [401_260, "401500"], [1_175_400, "1175000"]])(
    "rounds %d won to %s", (price, expected) => expect(roundToTick(price, KR)).toBe(expected));
  it("rounds dollars to a cent and never to zero", () => {
    expect(roundToTick(345.678, US)).toBe("345.68");
    expect(roundToTick(0.001, US)).toBe("0.01");
    expect(roundToTick(-5, KR)).toBe("1");
  });
});

describe("line positions", () => {
  const dates = ["2026-12-21", "2026-12-22", "2026-12-24"];
  it("finds bars, falls between them, and places dates outside the loaded range", () => {
    expect(dateToLogical(dates, "2026-12-22")).toBe(1);
    expect(dateToLogical(dates, "2026-12-23")).toBe(2);
    expect(dateToLogical(dates, "2026-12-14")).toBe(-5);
    expect(dateToLogical(dates, "2026-12-31")).toBe(7);
    expect(dateToLogical([], "2026-12-31")).toBeNull();
  });
});
