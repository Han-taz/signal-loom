import { describe, expect, it } from "vitest";

import { expectedReturn, standing } from "@/lib/tracking";

describe("expectedReturn", () => {
  it("takes the 5th to 95th percentile of equally long stretches", () => {
    // One-day changes: eighty-eight of +1%, six of -5%, six of +10%.
    const changes = Array.from({ length: 100 }, (_, day) => day < 6 ? 0.95 : day < 94 ? 1.01 : 1.1);
    const curve = changes.reduce<number[]>((all, change) => [...all, all.at(-1)! * change], [100]).map((value) => value.toFixed(10));
    const range = expectedReturn(curve, 1);
    expect(range).toMatchObject({ sample: 100 });
    expect([range?.low, range?.middle, range?.high].map((raw) => Number(raw).toFixed(4))).toEqual(["-0.0500", "0.0100", "0.1000"]);
  });
  it("refuses a range when the test is too short for that many days", () => {
    expect(expectedReturn(Array.from({ length: 60 }, () => "100"), 20)).toBeNull();
    expect(expectedReturn(["1", "2"], 0)).toBeNull();
  });
});

describe("standing", () => {
  const range = { low: "-0.02", middle: "0.01", high: "0.05", sample: 500 };
  it("judges only after twenty sessions", () => {
    expect(standing("-0.30", range, 19)).toBe("too_early");
    expect(standing("-0.30", range, 20)).toBe("below");
    expect(standing("0.02", range, 20)).toBe("within");
    expect(standing("0.06", range, 20)).toBe("above");
  });
});
