import { describe, expect, it, vi } from "vitest";

import { ApiRequestError } from "@/lib/api";
import type { OrderIntentRequest, OrderRecord } from "@/lib/schemas";
import { browserAttemptStore, OrderDesk, type AttemptStore, type OrderRequest, type PendingAttempt } from "@/lib/trading/order-desk";
import { orderFor } from "@/test/fake-server";

const ORDER: OrderRequest = {
  strategy_id: "manual-dashboard", symbol: { exchange: "KRX", ticker: "005930" }, side: "buy", quantity: "3",
  spec: { kind: "limit", limit_price: "70000" }, reference_price: "70000", rationale: "",
};

function memoryStore(initial: PendingAttempt[] = []): AttemptStore & { saved: PendingAttempt[] } {
  const store = { saved: initial, load: () => store.saved, save: (next: readonly PendingAttempt[]) => { store.saved = [...next]; } };
  return store;
}

type Answer = (intent: OrderIntentRequest) => OrderRecord | Error | Promise<OrderRecord>;

function desk(answers: Answer[], { store = memoryStore(), blocked = () => null as string | null } = {}) {
  const intents: OrderIntentRequest[] = [];
  const submitOrderIntent = vi.fn(async (intent: OrderIntentRequest) => {
    intents.push(intent);
    const answer = await answers[Math.min(intents.length, answers.length) - 1]!(intent);
    if (answer instanceof Error) throw answer;
    return answer;
  });
  const created = new OrderDesk({ client: { submitOrderIntent }, store, blockedReason: blocked });
  return { desk: created, intents, runIds: () => intents.map(({ run_id }) => run_id), store };
}

const ok: Answer = (intent) => orderFor(intent);
const failWith = (status: number, code = "failed", detail: string[] | null = null): Answer => () => new ApiRequestError(status, code, code, detail);

describe("one key per logical order", () => {
  it.each([
    ["a gateway timeout", failWith(504)],
    ["a server error", failWith(500)],
    ["a proxy limit", failWith(408)],
    ["a cancelled request", failWith(499)],
    ["a dropped connection", (() => new TypeError("fetch failed")) as Answer],
    ["a success the client cannot read", failWith(201, "schema_validation_failed")],
    ["an order the broker has not confirmed", ((intent) => orderFor(intent, { status: "unknown_submit", broker_order_id: null })) as Answer],
    ["an order still being sent", ((intent) => orderFor(intent, { status: "pending_submit", broker_order_id: null })) as Answer],
  ])("keeps the key after %s", async (_name, first) => {
    const { desk: subject, runIds } = desk([first, ok]);
    expect((await subject.submit(ORDER)).kind).toBe("unresolved");
    expect(subject.getAttempts()).toHaveLength(1);
    expect((await subject.submit(ORDER)).kind).toBe("accepted");
    expect(runIds()[1]).toBe(runIds()[0]);
    expect(subject.getAttempts()).toHaveLength(0);
  });

  it("makes a new key after a confirmed success", async () => {
    const { desk: subject, runIds } = desk([ok]);
    await subject.submit(ORDER);
    await subject.submit(ORDER);
    expect(new Set(runIds()).size).toBe(2);
  });

  it("makes a new key after a risk rejection and reports the reasons", async () => {
    const { desk: subject, runIds } = desk([failWith(422, "risk_rejected", ["market_closed:KRX"]), ok]);
    expect(await subject.submit(ORDER)).toEqual({ kind: "rejected", reasons: ["market_closed:KRX"] });
    await subject.submit(ORDER);
    expect(runIds()[1]).not.toBe(runIds()[0]);
  });

  it("reads a replayed rejection as a rejection, although the status code says success", async () => {
    const { desk: subject } = desk([(intent) => orderFor(intent, { status: "rejected", rejection_reason: "market_closed:KRX" })]);
    expect(await subject.submit(ORDER)).toEqual({ kind: "rejected", reasons: ["market_closed:KRX"] });
  });

  it.each([
    ["cancelled", "0", "order_previously_cancelled"],
    ["cancelled", "2", "order_partly_filled_then_cancelled:2"],
  ] as const)("reads a replayed %s order with %s filled as ended, with the reason and a new key", async (state, filled, reason) => {
    const { desk: subject, runIds } = desk([failWith(504), (intent) => orderFor(intent, { status: state, filled_qty: filled }), ok]);
    await subject.submit(ORDER);
    expect(await subject.submit(ORDER)).toMatchObject({ kind: "ended", reasons: [reason] });
    expect(runIds()[1]).toBe(runIds()[0]);
    expect(subject.getAttempts()).toHaveLength(0);
    await subject.submit(ORDER);
    expect(runIds()[2]).not.toBe(runIds()[0]);
  });

  it("still accepts a replayed order that is partly filled and open", async () => {
    const { desk: subject } = desk([(intent) => orderFor(intent, { status: "partially_filled", filled_qty: "1" })]);
    expect((await subject.submit(ORDER)).kind).toBe("accepted");
  });

  it.each([
    ["quantity", { quantity: "4" }],
    ["side", { side: "sell" as const }],
    ["price", { spec: { kind: "limit" as const, limit_price: "70100" }, reference_price: "70100" }],
    ["symbol", { symbol: { exchange: "KRX" as const, ticker: "000660" } }],
  ])("makes a new key when the %s changes, and still remembers the old order", async (_name, change) => {
    const { desk: subject, runIds } = desk([failWith(504), ok]);
    await subject.submit(ORDER);
    await subject.submit({ ...ORDER, ...change });
    expect(runIds()[1]).not.toBe(runIds()[0]);
    expect(subject.getAttempts()[0]?.intent.run_id).toBe(runIds()[0]);
  });

  it("treats the same numbers written differently as the same order", async () => {
    const { desk: subject, runIds } = desk([failWith(504), ok]);
    await subject.submit(ORDER);
    await subject.submit({ ...ORDER, quantity: "3.0", spec: { kind: "limit", limit_price: "70000.00" } });
    expect(runIds()[1]).toBe(runIds()[0]);
  });

  it("repeats a market order with its first reference price, because the server hashes it", async () => {
    const market: OrderRequest = { ...ORDER, spec: { kind: "market" } };
    const { desk: subject, intents } = desk([failWith(504), ok]);
    await subject.submit(market);
    await subject.submit({ ...market, reference_price: "71000" });
    expect(intents[1]).toEqual(intents[0]);
  });

  it("sends once when the button is pressed twice", async () => {
    const { desk: subject, intents } = desk([ok]);
    const [first, second] = await Promise.all([subject.submit(ORDER), subject.submit(ORDER)]);
    expect(intents).toHaveLength(1);
    expect(second).toBe(first);
  });
});

describe("an unresolved order", () => {
  it("survives a page that closed while sending", async () => {
    const store = memoryStore();
    const closed = desk([() => new Promise<OrderRecord>(() => {})], { store });
    void closed.desk.submit(ORDER);
    expect(store.saved).toHaveLength(1);

    const reopened = desk([ok], { store });
    reopened.desk.restore();
    expect(reopened.desk.getAttempts()[0]?.state).toBe("unresolved");
    await reopened.desk.submit(ORDER);
    expect(reopened.runIds()[0]).toBe(closed.runIds()[0]);
  });

  it("clears when the server's list shows what happened", async () => {
    const { desk: subject, intents } = desk([failWith(504)]);
    await subject.submit(ORDER);
    expect(subject.settleFrom([orderFor(intents[0]!, { status: "unknown_submit" })])).toEqual([]);
    expect(subject.getAttempts()).toHaveLength(1);
    const filled = orderFor(intents[0]!, { status: "filled" });
    expect(subject.settleFrom([filled])).toEqual([filled]);
    expect(subject.getAttempts()).toHaveLength(0);
  });

  it("retries with the old key even after the list settled it, so a late click cannot buy twice", async () => {
    const { desk: subject, intents, runIds } = desk([failWith(504), ok]);
    await subject.submit(ORDER);
    const attempt = subject.getAttempts()[0]!;
    subject.settleFrom([orderFor(intents[0]!, { status: "filled" })]);
    await subject.retry(attempt);
    expect(runIds()[1]).toBe(runIds()[0]);
  });

  it("ignores stored text it cannot read", () => {
    window.localStorage.setItem("signalloom.orders.unresolved", '[{"signature":1}]');
    expect(browserAttemptStore.load()).toEqual([]);
    window.localStorage.setItem("signalloom.orders.unresolved", "{broken");
    expect(browserAttemptStore.load()).toEqual([]);
  });
});

describe("what never reaches the server", () => {
  it("refuses while trading is blocked", async () => {
    const { desk: subject, intents } = desk([ok], { blocked: () => "halted" });
    expect(await subject.submit(ORDER)).toEqual({ kind: "refused", code: "blocked", message: "halted" });
    expect(intents).toHaveLength(0);
    expect(subject.getAttempts()).toHaveLength(0);
  });

  it.each([{ quantity: "0" }, { quantity: "-1" }, { reference_price: "0" }])("refuses %o", async (change) => {
    const { desk: subject, intents } = desk([ok]);
    expect((await subject.submit({ ...ORDER, ...change })).kind).toBe("refused");
    expect(intents).toHaveLength(0);
  });

  it("drops the key when the server refuses the request itself", async () => {
    const { desk: subject } = desk([failWith(400, "broker_rejected")]);
    expect(await subject.submit(ORDER)).toMatchObject({ kind: "refused", code: "broker_rejected" });
    expect(subject.getAttempts()).toHaveLength(0);
  });
});
