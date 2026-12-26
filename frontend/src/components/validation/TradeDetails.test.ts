import { describe, expect, it } from "vitest";

import { tradeBins } from "@/components/validation/TradeDetails";

describe("tradeBins", () => {
  it.each([
    ["losses and gains", ["-0.0639", "0.0697", "1.9144", "-0.0042", "0"], "-0.0639", "1.9144"],
    ["gains only", ["0.02", "0.05", "0.031"], "0.02", "0.05"],
    ["losses only", ["-0.05", "-0.02"], "-0.05", "-0.02"],
    ["one trade", ["0.01"], "0.01", "0.01"],
  ])("ends at the real worst and best trade and counts each once: %s", (_, rates, worst, best) => {
    const bins = tradeBins(rates);
    expect([bins[0]?.low, bins.at(-1)?.high]).toEqual([worst, best]);
    expect(bins.reduce((sum, { count }) => sum + count, 0)).toBe(rates.length);
    for (const { low, high } of bins) expect(Number(low) < 0 && Number(high) > 0).toBe(false);
  });

  it("has no bars without trades", () => expect(tradeBins([])).toEqual([]));
});
