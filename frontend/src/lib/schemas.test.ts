import { describe, expect, it } from "vitest";

import { computePositionMetrics, formatAmount } from "@/lib/format";
import {
  OrderIntentRequestSchema,
  SystemStatusSchema,
} from "@/lib/schemas";

describe("Zod wire schemas (D.1)", () => {
  it("accepts valid SystemStatus payload and rejects invalid mode", () => {
    const ok = SystemStatusSchema.safeParse({
      trading_mode: "paper",
      broker: "kis",
      kill_switch: {
        active: false,
        reason: "",
        updated_at_utc: "2026-12-14T01:00:00+00:00",
      },
    });
    expect(ok.success).toBe(true);

    const bad = SystemStatusSchema.safeParse({
      trading_mode: "production",
      broker: "kis",
      kill_switch: {
        active: false,
        reason: "",
        updated_at_utc: "2026-12-14T01:00:00+00:00",
      },
    });
    expect(bad.success).toBe(false);
  });

  it("rejects non-positive limit prices and invalid decimal strings", () => {
    const zeroLimit = OrderIntentRequestSchema.safeParse({
      strategy_id: "s1",
      run_id: "r1",
      symbol: { exchange: "NASDAQ", ticker: "AAPL" },
      side: "buy",
      quantity: "1",
      spec: { kind: "limit", limit_price: "0.00" },
      reference_price: "200.00",
      rationale: "",
    });
    expect(zeroLimit.success).toBe(false);

    const badQty = OrderIntentRequestSchema.safeParse({
      strategy_id: "s1",
      run_id: "r1",
      symbol: { exchange: "NASDAQ", ticker: "AAPL" },
      side: "buy",
      quantity: "1e3",
      spec: { kind: "market" },
      reference_price: "200.00",
      rationale: "",
    });
    expect(badQty.success).toBe(false);
  });
});

describe("Exact decimal formatting without float drift (G.6)", () => {
  it("formats KRW and USD balances accurately", () => {
    expect(formatAmount("3700000", "KRW", "ko")).toBe("3,700,000원");
    expect(formatAmount("1920.5", "USD", "ko")).toBe("$1,920.50");
  });

  it("computes exact position market value and unrealized PnL via BigInt", () => {
    const metrics = computePositionMetrics({
      symbol: { exchange: "NASDAQ", ticker: "AAPL" },
      quantity: "3",
      avg_cost: "19.99",
      last_price: "20.09",
      currency: "USD",
    });
    expect(metrics.marketValue).toBe("$60.27");
    expect(metrics.unrealizedPnl).toBe("+$0.30");
    expect(metrics.isPositive).toBe(true);
    expect(metrics.isNegative).toBe(false);
  });
});
