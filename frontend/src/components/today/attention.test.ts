import { describe, expect, it } from "vitest";

import { buildAttention, dailyLoss, drawdown, limitsNearBreach, type AttentionInput } from "@/components/today/attention";
import { AccountSnapshotSchema, type OrderRecord } from "@/lib/schemas";
import type { OwnerNotice } from "@/lib/ownership";
import type { Resource } from "@/lib/trading/resource";
import { ACCOUNT, NOW, orderFor } from "@/test/fake-server";
import { LIMITS, schedule } from "@/test/screens";

const ready = <T,>(data: T): Resource<T> => ({ kind: "ready", data, loadedAt: 0 });
const calm = AccountSnapshotSchema.parse({ balances: { KRW: { ...ACCOUNT.balances.KRW, peak_equity: "3700000" } }, positions: [] });
const quiet: AttentionInput = {
  halt: { kind: "running", state: { active: false, reason: "", updated_at_utc: NOW } }, approvals: ready([]), orders: ready([]), attempts: [],
  schedules: ready([]), account: ready(calm), limits: ready(LIMITS), watches: ready({ watches: [] }),
  notices: ready({ notices: [], changed_strategies: [], not_protected: [], order_lists_down: {} }),
};
const build = (patch: Partial<AttentionInput>) => buildAttention({ ...quiet, ...patch });
const order = (patch: Partial<OrderRecord>) => orderFor({ strategy_id: "w1", run_id: "r1", symbol: { exchange: "KRX", ticker: "005930" }, side: "buy", quantity: "1", spec: { kind: "market" }, reference_price: "1", rationale: "" }, patch);
const balance = (patch: object) => AccountSnapshotSchema.parse({ balances: { KRW: { ...ACCOUNT.balances.KRW, total_equity: "1000000", peak_equity: "1000000", daily_pnl: "0", ...patch } }, positions: [] });

describe("what needs action", () => {
  it("is empty and complete only when every source answered", () => {
    expect(build({})).toEqual({ items: [], complete: true });
    expect(build({ approvals: { kind: "loading" } })).toEqual({ items: [], complete: false });
  });

  it("never looks finished or calm while the halt is unread", () => {
    expect(build({ halt: { kind: "checking" } })).toEqual({ items: [], complete: false });
    expect(build({ halt: { kind: "unknown", last: null } }).items).toEqual([{ kind: "halt_unknown", last: null }]);
  });

  it.each(["approvals", "orders", "schedules", "account", "limits", "watches", "notices"] as const)("says that %s could not be read instead of looking empty", (source) => {
    expect(build({ [source]: { kind: "error", error: "down" } }).items).toEqual([{ kind: "unreadable", sources: [source] }]);
  });

  it("puts every failed read in one item, approvals first", () => {
    const failed = { kind: "error", error: "down" } as const;
    expect(build({ watches: failed, orders: failed, approvals: failed }).items).toEqual([{ kind: "unreadable", sources: ["approvals", "orders", "watches"] }]);
  });

  it("puts a halt first and old data after work", () => {
    const { items } = build({
      halt: { kind: "halted", state: { active: true, reason: "test", updated_at_utc: NOW } }, orders: ready([order({ status: "unknown_submit" })]),
      watches: { kind: "stale", data: { watches: [] }, loadedAt: 1, error: "down" },
    });
    expect(items.map(({ kind }) => kind)).toEqual(["halted", "unresolved_order", "old"]);
  });

  it("lists failed runs of enabled strategies only", () => {
    const failed = { last_status: "halted_node_error", last_error: "node_error:data" };
    const { items } = build({ schedules: ready([schedule(failed), schedule({ ...failed, schedule_id: "s2", enabled: false }), schedule({ schedule_id: "s3", last_status: "completed" })]) });
    expect(items).toMatchObject([{ kind: "strategy", failure: "stopped", schedule: { schedule_id: "s1" } }]);
  });

  it("names the shares a strategy does not guard or sell, for running strategies only", () => {
    const notices = ["hand_bought_shares_not_guarded:KRX:005930", "hand_bought_shares_not_guarded:NASDAQ:AAPL", "sale_withheld:KRX:000660", "a_newer_code:KRX:005930"];
    expect(build({ schedules: ready([schedule({ notices })]) }).items).toMatchObject([
      { kind: "sale_withheld", symbols: [{ ticker: "000660" }] },
      { kind: "unguarded", symbols: [{ ticker: "005930" }, { ticker: "AAPL" }] },
    ]);
    expect(build({ schedules: ready([schedule({ notices, enabled: false })]) }).items).toEqual([]);
  });

  describe("a stop that does not work", () => {
    const holding = (patch: object) => ({ strategy_id: "w1", symbol: "KRX:005930", bought: "10", guarded: "5", reason: "outside_sale" as const, updated_at_utc: NOW, state: "s", ...patch });
    const notice = (kind: string, patch: Partial<OwnerNotice> = {}): OwnerNotice => ({ notice_id: 1, kind, severity: "warning", title: "제목", message: "내용", details: { schedule_id: "s1" }, occurred_at_utc: NOW, delivery: "no_channel", seen: false, ...patch });
    const stored = (...notices: OwnerNotice[]) => ready({ notices, changed_strategies: [], not_protected: [], order_lists_down: {} });
    const kinds = (patch: Partial<AttentionInput>) => build(patch).items.map(({ kind }) => kind);

    it("comes before everything but the halt, the most urgent first", () => {
      const troubled = schedule({ holdings: [holding({}), holding({ symbol: "KRX:000660", reason: "account_changed" })], notices: ["sale_waits:KRX:035720", "sale_given_up:KRX:005380"] });
      expect(kinds({
        halt: { kind: "halted", state: { active: true, reason: "", updated_at_utc: NOW } }, orders: ready([order({ status: "unknown_submit" })]),
        approvals: { kind: "error", error: "x" }, schedules: ready([troubled]), notices: stored(notice("exit_unfilled", { severity: "critical" })),
      })).toEqual(["halted", "sale_given_up", "disputed", "sale_waits", "being_checked", "notice", "unreadable", "unresolved_order"]);
    });

    it("includes an order list that the broker does not give, while a strategy sends orders", () => {
      const down = ready({ notices: [notice("order_list_unreadable")], changed_strategies: [], not_protected: [], order_lists_down: { us: NOW, kr: "2026-01-01T00:00:00Z" } });
      expect(build({ schedules: ready([schedule()]), notices: down }).items).toEqual([{ kind: "lists_down", markets: ["kr", "us"], since: "2026-01-01T00:00:00Z" }]);
      expect(kinds({ schedules: ready([schedule({ enabled: false })]), notices: down })).toEqual([]);
    });

    it("is said once, although a run reported it in several ways", () => {
      const waiting = schedule({ holdings: [holding({ reason: "account_changed" })], notices: ["sale_waits:KRX:005930"], last_status: "completed", last_error: "Rejected KRX:005930: account_not_explained" });
      expect(kinds({ schedules: ready([waiting]), notices: stored(notice("shares_not_protected")) })).toEqual(["sale_waits"]);
      const givenUp = schedule({ notices: ["sale_given_up:KRX:005930"] });
      const alert = notice("sale_given_up", { severity: "critical", details: { strategy_id: "w1" } });
      expect(kinds({ schedules: ready([givenUp]), notices: stored(alert) })).toEqual(["sale_given_up"]);
      // A strategy that runs once a day has not reported it itself yet.
      expect(kinds({ schedules: ready([schedule()]), notices: stored(alert) })).toEqual(["notice"]);
    });

    it("is no work for a strategy that is paused or only reports", () => {
      const holdings = [holding({})];
      expect(kinds({ schedules: ready([schedule({ holdings, enabled: false }), schedule({ holdings, effective_execution_policy: "DRY_RUN" })]) })).toEqual([]);
    });

    it("shows a guarded part until its notice was read", () => {
      const partly = schedule({ notices: ["partly_guarded:KRX:005930"] });
      expect(build({ schedules: ready([partly]), notices: stored(notice("partly_guarded")) }).items).toMatchObject([{ kind: "partly_guarded", noticeIds: [1] }]);
      expect(kinds({ schedules: ready([partly]), notices: stored(notice("partly_guarded", { seen: true })) })).toEqual([]);
    });
  });

  it("asks to read what reached nobody, and nothing that the phone or another row already said", () => {
    const notice = (id: number, kind: string, patch: Partial<OwnerNotice> = {}): OwnerNotice => ({ notice_id: id, kind, severity: "warning", title: "제목", message: "내용", details: {}, occurred_at_utc: NOW, delivery: "no_channel", seen: false, ...patch });
    const { items } = build({ notices: ready({ changed_strategies: [], not_protected: [], order_lists_down: {}, notices: [
      notice(1, "outside_trading"), notice(2, "order_rejected_risk", { delivery: "dead_letter" }), notice(3, "exit_expired_unfilled", { delivery: "delivered" }),
      notice(4, "outside_trading", { seen: true }), notice(5, "kill_switch_changed", { severity: "critical" }), notice(6, "order_unsettled", { severity: "critical", delivery: "delivered" }),
      notice(7, "own_shares_turned_on"),
    ] }) });
    expect(items).toMatchObject([{ kind: "notice", notice: { notice_id: 6 } }, { kind: "notice", notice: { notice_id: 7 } }, { kind: "notices", notices: [{ notice_id: 1 }, { notice_id: 2 }] }]);
  });

  it("does not call an unconfirmed order refused", () => {
    const schedules = ready([schedule({ last_status: "completed", last_error: "Rejected KRX:005930: read timeout" })]);
    expect(build({ schedules }).items).toMatchObject([{ kind: "strategy", failure: "rejected" }]);
    expect(build({ schedules, orders: { kind: "loading" } }).items).toEqual([]);
    expect(build({ schedules, orders: ready([order({ status: "unknown_submit" })]) }).items.map(({ kind }) => kind)).toEqual(["unresolved_order"]);
  });
});

describe("limits near breach", () => {
  it("measures like the server and starts at 80%", () => {
    expect(dailyLoss(balance({ daily_pnl: "-24000" }).balances.KRW!)).toBe("0.02400000");
    expect(drawdown(balance({ peak_equity: "1250000" }).balances.KRW!)).toBe("0.20000000");
    expect(limitsNearBreach(balance({ daily_pnl: "-23999" }), LIMITS.active)).toEqual([]);
    expect(limitsNearBreach(balance({ daily_pnl: "-24000" }), LIMITS.active)).toMatchObject([{ limit: "daily_loss", reached: false }]);
    expect(limitsNearBreach(balance({ daily_pnl: "-30000" }), LIMITS.active)).toMatchObject([{ limit: "daily_loss", reached: true }]);
  });

  it("names the heaviest symbol first", () => {
    const account = AccountSnapshotSchema.parse({ ...balance({}), positions: [
      { symbol: { exchange: "KRX", ticker: "000001" }, quantity: "1", avg_cost: "1", last_price: "170000", currency: "KRW" },
      { symbol: { exchange: "KRX", ticker: "000002" }, quantity: "1", avg_cost: "1", last_price: "250000", currency: "KRW" },
      { symbol: { exchange: "KRX", ticker: "000003" }, quantity: "1", avg_cost: "1", last_price: "100000", currency: "KRW" },
    ] });
    expect(limitsNearBreach(account, LIMITS.active)).toMatchObject([{ limit: "symbol_weight", reached: true, observed: "0.25000000", symbols: [{ ticker: "000002" }, { ticker: "000001" }] }]);
  });
});
