import { describe, expect, it } from "vitest";

import { WireDecimalSchema } from "@/lib/radar-schemas";

describe("decimals as Python writes them", () => {
  it.each([["0E-8", "0.00000000"], ["1E+2", "100"], ["-1.5E-3", "-0.0015"], ["12.5E1", "125"], ["3.14", "3.14"]])("reads %s as %s", (raw, text) => {
    expect(WireDecimalSchema.parse(raw)).toBe(text);
  });
  it("still rejects a value that is not a decimal", () => {
    expect(WireDecimalSchema.safeParse("NaN").success).toBe(false);
  });
});
