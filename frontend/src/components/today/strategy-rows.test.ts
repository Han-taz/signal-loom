import { describe, expect, it } from "vitest";

import { decisionsToday, joinDecisions, nextRun } from "@/components/today/strategy-rows";
import { MarketCalendarSchema } from "@/lib/market-calendar";
import { DecisionReceiptViewSchema } from "@/lib/receipt-schemas";
import { orderFor } from "@/test/fake-server";
import { CALENDAR, schedule } from "@/test/screens";

const calendar = MarketCalendarSchema.parse(CALENDAR);
const samsung = [{ exchange: "KRX", ticker: "005930" }] as const;
const apple = [{ exchange: "NASDAQ", ticker: "AAPL" }] as const;

describe("next run", () => {
  const now = new Date("2026-12-24T15:00:00Z");
  it("waits for the interval, and for the session when asked to", () => {
    const ran = { last_run_at_utc: "2026-12-24T14:58:00Z" };
    expect(nextRun(schedule(ran), apple, calendar, now)).toEqual({ kind: "at", at: new Date("2026-12-24T15:03:00Z") });
    expect(nextRun(schedule(ran), samsung, calendar, now)).toEqual({ kind: "at", at: new Date("2026-12-28T00:00:00Z") });
    expect(nextRun(schedule({ ...ran, market_hours_only: false }), samsung, calendar, now)).toEqual({ kind: "at", at: new Date("2026-12-24T15:03:00Z") });
  });
  it("does not guess past the known session or without a calendar", () => {
    expect(nextRun(schedule({ last_run_at_utc: "2026-12-24T14:58:00Z", interval_seconds: 86400 }), apple, calendar, now)).toEqual({ kind: "next_session" });
    expect(nextRun(schedule(), apple, null, now)).toEqual({ kind: "unknown" });
    expect(nextRun(schedule({ enabled: false }), apple, calendar, now)).toEqual({ kind: "paused" });
  });
});

const AT = "2026-12-24T14:00:00Z";
let id = 0;
const receipt = (patch: object) => DecisionReceiptViewSchema.parse({ evidence: null, receipt: {
  schema_version: 1, receipt_id: `receipt-${String(++id).padStart(16, "0")}`, run_id: "run-1", schedule_id: "s1", workflow_id: "w1", order_idempotency_key: null, approval_id: null,
  mode: "paper", channel: "scheduler", execution_policy: "AUTO", symbol: samsung[0], side: "buy", quantity: "1", reference_price: "1", outcome: "hold_no_signal",
  primary_reason_code: "CONDITION_NOT_MET", reason_params: {}, evidence_hash: null, repeat_count: 1, decided_at_utc: AT, last_observed_at_utc: AT, tags: [], ...patch,
} });
const order = (patch: object) => orderFor({ strategy_id: "w1", run_id: "run-1", symbol: samsung[0], side: "buy", quantity: "1", spec: { kind: "market" }, reference_price: "1", rationale: "" },
  { idempotency_key: "order-key-0000001", created_at_utc: AT, ...patch });

describe("decisions", () => {
  const scheduler = receipt({ outcome: "order_submitted", primary_reason_code: "CONDITION_MET" });
  const own = (outcome: string) => receipt({ outcome, primary_reason_code: "RISK_ORDER_NOTIONAL", schedule_id: null, order_idempotency_key: "order-key-0000001" });

  it("reads one order as one decision with its real outcome, under its strategy", () => {
    const joined = joinDecisions([own("risk_rejected"), scheduler], [order({ status: "rejected" })]);
    expect(joined).toHaveLength(1);
    expect(joined[0]).toMatchObject({ scheduleId: "s1", mismatch: null, view: { receipt: { outcome: "risk_rejected" } } });
    const summary = decisionsToday(joined, [order({ status: "rejected" })], new Date(AT));
    expect(summary.bought).toBe(0);
    expect(summary.reasons).toEqual([{ outcome: "risk_rejected", reason: "RISK_ORDER_NOTIONAL", strategies: 1 }]);
  });

  it("counts an unconfirmed order neither as bought nor as a reason", () => {
    const orders = [order({ status: "unknown_submit" })];
    const joined = joinDecisions([own("halted_error"), scheduler], orders);
    expect(joined).toMatchObject([{ mismatch: "unconfirmed" }]);
    expect(decisionsToday(joined, orders, new Date(AT))).toMatchObject({ bought: 0, reasons: [] });
  });

  it("does not repeat a claimed order that has no record, unless the orders are unknown", () => {
    expect(joinDecisions([scheduler], [])).toMatchObject([{ mismatch: "not_sent" }]);
    expect(joinDecisions([scheduler], null)).toMatchObject([{ mismatch: null }]);
    expect(joinDecisions([scheduler], [order({ status: "filled" })])).toMatchObject([{ mismatch: null }]);
  });

  it("counts strategies by their latest answer, and only today's", () => {
    const joined = joinDecisions([
      receipt({ run_id: "b" }), receipt({ run_id: "a", outcome: "ai_vetoed" }), receipt({ run_id: "c", schedule_id: "s2" }),
      receipt({ run_id: "old", schedule_id: "s3", last_observed_at_utc: "2026-12-20T14:00:00Z" }),
    ], []);
    const summary = decisionsToday(joined, null, new Date(AT));
    expect(summary.reasons).toEqual([{ outcome: "hold_no_signal", reason: "CONDITION_NOT_MET", strategies: 2 }]);
    expect(summary.decisions).toHaveLength(3);
    expect(summary.bought).toBeNull();
  });
});
