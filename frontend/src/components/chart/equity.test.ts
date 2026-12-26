import { describe, expect, it } from "vitest";

import { drawdowns } from "@/components/chart/equity";

describe("drawdowns", () => {
  it("measures each value from the highest one before it", () => {
    const values = ["100", "120", "90", "110", "130"];
    expect(drawdowns(values.map((value, index) => ({ date: `2026-01-0${index + 1}`, value }))).map(({ value }) => Number(value)))
      .toEqual([0, 0, -0.25, -0.08333333, 0]);
  });
  it("has nothing to say about nothing", () => expect(drawdowns([])).toEqual([]));
});
