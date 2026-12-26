import { describe, expect, it } from "vitest";

import { parseUnknownHighs, permissionInForce, paperScheduleId, stopCause, stopLevels } from "@/lib/schedule-state";
import type { AccountSnapshot } from "@/lib/schemas";
import { presetGraph, schedule } from "@/test/strategy-tabs";
import type { WorkflowGraph } from "@/lib/workflow-schemas";

const ko = (text: string) => text;
const base = presetGraph("krx-hyundai-aligned-averages");
const guarded: WorkflowGraph = {
  ...base,
  nodes: [...base.nodes, { id: "guard", type: "position_guard", config: { source_node_id: "gate", stop_loss_pct: "0.07", trailing_stop_pct: "0.10" }, ui_position: { x: 0, y: 0 } }],
  edges: [...base.edges, { id: "e-guard", source: "gate", source_handle: "out", target: "guard", target_handle: "in" }],
};
const holding = (patch: object): AccountSnapshot => ({ balances: {}, positions: [{ symbol: { exchange: "KRX", ticker: "005380" }, quantity: "3", avg_cost: "200000", last_price: "210000", currency: "KRW", ...patch }] });

describe("permissionInForce", () => {
  it("is the stricter of the two, whichever side it is on", () => {
    expect(permissionInForce("AUTO", "APPROVAL_REQUIRED")).toBe("APPROVAL_REQUIRED");
    expect(permissionInForce("DRY_RUN", "AUTO")).toBe("DRY_RUN");
  });
});

describe("paperScheduleId", () => {
  it("is stable, short enough and different for long names that begin alike", () => {
    const long = "a".repeat(62);
    expect(paperScheduleId("sma")).toBe("paper-sma");
    expect(paperScheduleId(`${long}xy`)).toBe(paperScheduleId(`${long}xy`));
    expect(paperScheduleId(`${long}xy`)).toHaveLength(64);
    expect(paperScheduleId(`${long}xy`)).not.toBe(paperScheduleId(`${long}xz`));
  });
});

describe("stopCause", () => {
  it("does not call a closed market or a normal run a problem", () => {
    expect(stopCause(schedule({ last_status: "skipped_market_closed" }), "KRW", ko, "ko")).toBeNull();
    expect(stopCause(schedule({ last_status: "completed" }), "KRW", ko, "ko")).toBeNull();
  });

  it("names the cause and the next step for each way of stopping", () => {
    const cause = (patch: object) => stopCause(schedule(patch), "KRW", ko, "ko");
    expect(cause({ last_status: "blocked_kill_switch", last_error: "kill_switch_active:점검" })).toMatchObject({ action: "none", cause: expect.stringContaining("전체 정지") });
    expect(cause({ last_error: "node_timeout:data" })).toMatchObject({ action: "retry", next: expect.stringContaining("저절로 다시 시도") });
    expect(cause({ last_error: "workflow_not_found:x" })).toMatchObject({ action: "rule" });
    expect(cause({ last_error: "Rejected KRX:005380: order_notional_exceeds_limit:1200000>1000000" })?.cause).toContain("1회 매수 한도를 넘어요 (주문 1,200,000원, 한도 1,000,000원)");
    expect(cause({ enabled: false })).toMatchObject({ action: "resume" });
  });
});

describe("stopLevels", () => {
  const levels = (account: AccountSnapshot | null) => stopLevels(guarded, account, undefined, schedule()).map(({ rule, level }) => [rule, level]);
  it("gives the exact price at which each stop sells", () => {
    expect(levels(holding({ high_watermark: "250000" }))).toEqual([
      ["stop_loss", { kind: "price", price: "186000.00", reached: false }],
      ["trailing_stop", { kind: "price", price: "225000.00", reached: true }],
    ]);
  });
  it("gives only the certain part of a trailing stop while the high is not reported", () => {
    expect(levels(holding({}))[1]).toEqual(["trailing_stop", { kind: "at_check", price: "180000.00", reached: false }]);
  });
  it("carries the reason when the last check could not prove the high", () => {
    const unknown = parseUnknownHighs("NASDAQ:AAPL=order_unconfirmed,KRX:005380=no_opening_order");
    expect(stopLevels(guarded, holding({}), unknown, schedule())[1]?.level).toEqual({ kind: "unknown_high", price: "180000.00", reached: false, reason: "no_opening_order" });
    expect(parseUnknownHighs(undefined).size).toBe(0);
  });
  it("compares with what the strategy paid, and watches only its own shares", () => {
    const share = { strategy_id: "w", symbol: "KRX:005380", bought: "3", guarded: "3", reason: null, updated_at_utc: "2026-12-02T00:00:00Z", avg_cost: "100000", state: "s" };
    const first = (patch: Parameters<typeof schedule>[0]) => stopLevels(guarded, holding({}), undefined, schedule(patch))[0]?.level;
    expect(first({ holdings: [share] })).toEqual({ kind: "price", price: "93000.00", reached: false });
    expect(first({ holdings: [{ ...share, guarded: "0", reason: "outside_sale" }] })).toMatchObject({ kind: "cannot_sell" });
    // The account holds the stock, and none of it is this strategy's.
    expect(first({ holdings: [] })).toEqual({ kind: "not_held" });
    expect(first({ holdings: [], whole_positions: ["KRX:005380"] })).toMatchObject({ kind: "price", price: "186000.00" });
    expect(stopLevels(guarded, holding({}))[0]?.level).toEqual({ kind: "not_held" });
  });
  it("never invents a price without a position, a cost or an account", () => {
    expect(levels(holding({ quantity: "0" }))[0]).toEqual(["stop_loss", { kind: "not_held" }]);
    expect(levels(holding({ avg_cost: "0" }))[0]).toEqual(["stop_loss", { kind: "unknown_cost" }]);
    expect(levels(null)[0]).toEqual(["stop_loss", { kind: "unknown_account" }]);
  });
});
