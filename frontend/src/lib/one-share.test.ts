import { describe, expect, it } from "vitest";

import { oneShareProblem, oneShareSize, type RuleNode } from "@/lib/one-share";

const HYNIX = { exchange: "KRX", ticker: "000660" } as const;
const rule = (sizer: Record<string, unknown>): RuleNode[] => [
  { id: "market", type: "ohlcv_data", config: { symbol: { exchange: "KRX", ticker: "069500" } } },
  { id: "prices", type: "ohlcv_data", config: { symbol: HYNIX } },
  { id: "rsi", type: "indicator", config: { source_node_id: "prices" } },
  { id: "low", type: "condition_filter", config: { left_node_id: "rsi" } },
  { id: "all", type: "logic_gate", config: { source_node_ids: ["market_ok", "low"], primary_node_id: "low" } },
  { id: "guard", type: "position_guard", config: { source_node_id: "all" } },
  { id: "size", type: "position_sizer", config: { signal_node_id: "guard", ...sizer } },
];

describe("whether one purchase buys a share", () => {
  it("finds the traded stock and its size through the rule", () => {
    expect(oneShareSize(rule({ sizing_mode: "percent_of_equity", equity_fraction: "0.10" }))).toEqual({ symbol: HYNIX, fraction: "0.10" });
    expect(oneShareSize(rule({ sizing_mode: "tranche_of_equity", tranche_fraction: "0.05", max_equity_fraction: "0.3" }))?.fraction).toBe("0.05");
    expect(oneShareSize(rule({ sizing_mode: "fixed_qty", fixed_quantity: "3" }))?.fraction).toBeNull();
    expect(oneShareSize([])).toBeNull();
  });

  it("names the smaller of the rule's size and the order limit", () => {
    const size = { symbol: HYNIX, fraction: "0.10" };
    // The case of the report: one share costs 1,175,000 won and 10% of the account is 997,000.
    expect(oneShareProblem(size, "1175000", "9970000", "1000000")).toEqual({ price: "1175000", budget: "997000.00", by: "size" });
    expect(oneShareProblem(size, "1175000", "50000000", "1000000")).toEqual({ price: "1175000", budget: "1000000", by: "order_limit" });
    expect(oneShareProblem({ ...size, fraction: null }, "1175000", "50000000", "1000000")?.by).toBe("order_limit");
  });

  it("says nothing when a share fits or the limit is unknown", () => {
    const size = { symbol: HYNIX, fraction: "0.10" };
    expect(oneShareProblem(size, "997000", "9970000", "1000000")).toBeNull();
    expect(oneShareProblem({ ...size, fraction: null }, "1175000", "50000000", null)).toBeNull();
  });
});
