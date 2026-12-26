import { readFileSync } from "node:fs";
import path from "node:path";

import { describe, expect, it } from "vitest";
import { z } from "zod";

import { bollinger, ema, macd, macdPeriods, rsi, settlingBars, sma, type Series } from "@/lib/indicators";

/** Set INDICATOR_GOLDEN to a file made from real bars to run the same check on them. */
const file = process.env.INDICATOR_GOLDEN ?? path.resolve(__dirname, "fixtures/indicator-golden.json");
const golden = z
  .record(z.string(), z.object({ closes: z.array(z.string()), series: z.record(z.string(), z.array(z.string())) }))
  .parse(JSON.parse(readFileSync(file, "utf8")));

const COMPUTE: Record<string, (closes: number[]) => Series> = {
  sma_20: (closes) => sma(closes, 20),
  ema_20: (closes) => ema(closes, 20),
  rsi_14: (closes) => rsi(closes, 14),
  bollinger_upper_20: (closes) => bollinger(closes, 20).upper,
  bollinger_lower_20: (closes) => bollinger(closes, 20).lower,
  macd_hist_12: (closes) => macd(closes, 12).histogram,
  macd_hist_6: (closes) => macd(closes, 6).histogram,
};

describe("chart indicators equal the backend's strategy indicators", () => {
  const cases = Object.entries(golden).flatMap(([name, { closes, series }]) =>
    Object.entries(series).map(([indicator, expected]) => ({ name, indicator, closes: closes.map(Number), expected })));

  it.each(cases)("$indicator on $name", ({ indicator, closes, expected }) => {
    const actual = COMPUTE[indicator]!(closes);
    expect(actual).toHaveLength(closes.length);
    // Same warm-up: the first value sits on the same bar.
    expect(actual.filter((value) => value !== null)).toHaveLength(expected.length);
    const offset = closes.length - expected.length;
    expected.forEach((value, index) => {
      // The backend rounds to 8 decimals, and rounds each MACD step.
      expect(Math.abs(actual[index + offset]! - Number(value))).toBeLessThan(5e-8);
    });
  });

  it("scales MACD periods like the backend", () => {
    expect(macdPeriods(12)).toEqual({ slow: 26, signal: 9 });
    expect(macdPeriods(6)).toEqual({ slow: 13, signal: 5 });
  });

  it("loads as many bars before the first visible one as a strategy and the chat do", () => {
    // test_indicator_agreement.py checks the same numbers.
    expect(settlingBars("rsi", 14)).toBe(155);
    expect(settlingBars("macd", 12)).toBe(220);
    let price = 70_000;
    const closes = Array.from({ length: 900 }, (_, day) => (price += ((day * 7919) % 5051) - 2500));
    expect(rsi(closes.slice(-155), 14).at(-1)).toBeCloseTo(rsi(closes, 14).at(-1)!, 2);
    expect(Math.abs(rsi(closes.slice(-60), 14).at(-1)! - rsi(closes, 14).at(-1)!)).toBeGreaterThan(0.01);
  });

  it("draws nothing before there are enough bars", () => {
    expect(rsi([1, 2, 3], 14)).toEqual([null, null, null]);
    expect(macd([1, 2, 3]).histogram).toEqual([null, null, null]);
  });
});
