import { cleanup, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { OrderRecord } from "@/lib/schemas";
import { fakeClient, json, NOW, orderFor, status, type Handler } from "@/test/fake-server";
import { navigation } from "@/test/navigation";
import { renderApp } from "@/test/render-app";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function order(ticker: string, patch: Partial<OrderRecord>): OrderRecord {
  const base = orderFor({ strategy_id: "s", run_id: `run-${ticker}`, symbol: { exchange: "KRX", ticker }, side: "buy", quantity: "5",
    spec: { kind: "limit", limit_price: "70000" }, reference_price: "70000", rationale: "" });
  return { ...base, ...patch };
}

async function openOrders(handle: Handler, tab = /^주문/) {
  const user = userEvent.setup();
  const server = fakeClient(handle);
  renderApp(<p>screen</p>, { client: server.client });
  await user.click(within(screen.getByTestId("dock")).getByRole("tab", { name: tab }));
  return { user, server };
}

describe("positions", () => {
  it("computes value, profit and return exactly, per currency", async () => {
    renderApp(<p>screen</p>, { client: fakeClient().client });
    const apple = await screen.findByRole("row", { name: /AAPL/ });
    expect(apple).toHaveTextContent("$420.00");
    expect(apple).toHaveTextContent("+$40.00");
    expect(apple).toHaveTextContent("+10.53%");
    const samsung = screen.getByRole("row", { name: /005930/ });
    expect(samsung).toHaveTextContent("720,000원");
    expect(samsung).toHaveTextContent("-80,000원");
    expect(within(samsung).getByText("-80,000원")).toHaveClass("text-loss");
  });

  it("opens a chart from the name and a sell ticket from the row", async () => {
    const user = userEvent.setup();
    renderApp(<p>screen</p>, { client: fakeClient().client });
    const row = await screen.findByRole("row", { name: /AAPL/ });
    await user.click(within(row).getByRole("button", { name: "매도" }));
    expect(screen.getByTestId("ticket-symbol")).toHaveTextContent("AAPL 나스닥");
    expect(screen.getByRole("radio", { name: "매도" })).toBeChecked();
    await user.click(within(row).getByRole("button", { name: /차트 열기/ }));
    expect(navigation.push).toHaveBeenCalledWith("/chart?symbol=NASDAQ%3AAAPL");
  });
});

describe("orders", () => {
  it("offers cancel only for orders the broker holds, and works while halted", async () => {
    const rows = [
      order("000001", { status: "submitted" }), order("000002", { status: "partially_filled", filled_qty: "2" }),
      order("000003", { status: "filled", filled_qty: "5" }), order("000004", { status: "submitted", broker_order_id: null }),
      order("000005", { status: "unknown_submit", broker_order_id: null }), order("000006", { status: "rejected", rejection_reason: "market_closed:KRX" }),
    ];
    const { user, server } = await openOrders((path, init) => {
      if (path === "/system/status") return status({ halted: true });
      if (path.startsWith("/orders?")) return rows;
      if (path.endsWith("/cancel") && init?.method === "POST") {
        rows[0] = { ...rows[0]!, status: "cancelled" };
        return rows[0];
      }
      return undefined;
    });
    const table = await screen.findByRole("table", { name: "주문" });
    expect(within(table).getAllByRole("button", { name: "취소" })).toHaveLength(2);
    await user.click(within(within(table).getByRole("row", { name: /000001/ })).getByRole("button", { name: "취소" }));
    await waitFor(() => expect(within(table).getAllByRole("button", { name: "취소" })).toHaveLength(1));
    expect(server.calls.filter(({ path }) => path.endsWith("/cancel"))).toHaveLength(1);
    expect(within(table).getByRole("row", { name: /000001/ })).toHaveTextContent("취소됨");
  });

  it.each([
    ["position_guard stop_loss triggered (-7%)", "손절을 취소할까요?", "다음 정규장까지 이 주식을 지키는 것이 없습니다", "더 급한"],
    ["gate: position_guard take_profit triggered (20%)", "전략의 매도를 취소할까요?", "손절이나 추적 손절에 닿으면 그때는 팝니다", "지키는 것이 없습니다"],
    ["rsi above 70", "전략의 매도를 취소할까요?", "이번 장에서는 다시 내지 않습니다", "지키는 것이 없습니다"],
  ])("says what cancelling a strategy's sale means before it does it: %s", async (rationale, title, says, never) => {
    const sale = order("000001", { side: "sell", run_id: "sc-abc-1", rationale });
    const { user, server } = await openOrders((path) => path.startsWith("/orders?") ? [sale] : path.endsWith("/cancel") ? { ...sale, status: "cancelled", cancel_requested_by: "user" } : undefined);
    expect(await screen.findByRole("row", { name: /000001/ })).toHaveTextContent(/손절에 닿음|익절에 닿음|파는 조건이 맞음/);
    const cancels = () => server.calls.filter(({ path }) => path.endsWith("/cancel"));
    await user.click(await screen.findByRole("button", { name: "취소" }));
    const dialog = await screen.findByRole("alertdialog", { name: title });
    expect(dialog).toHaveTextContent(says);
    expect(dialog).not.toHaveTextContent(never);
    await user.click(within(dialog).getByRole("button", { name: "그대로 두기" }));
    expect(cancels()).toHaveLength(0);
    await user.click(screen.getByRole("button", { name: "취소" }));
    await user.click(await screen.findByRole("button", { name: "매도 취소하기" }));
    await waitFor(() => expect(cancels()).toHaveLength(1));
  });

  it("explains a rejection and an unconfirmed order in plain words", async () => {
    await openOrders((path) => path.startsWith("/orders?") ? [
      order("000005", { status: "unknown_submit", broker_order_id: null }),
      order("000006", { status: "rejected", rejection_reason: "symbol_weight_exceeds_limit:0.2223541666>0.20; market_closed:KRX" }),
    ] : undefined);
    expect(await screen.findByRole("row", { name: /000006/ })).toHaveTextContent("22.24%가 되어 한 종목 한도 20%를 넘어요. 지금은 국내 정규장이 열려 있지 않아요.");
    expect(screen.getByRole("row", { name: /000005/ })).toHaveTextContent("새 매수가 막혀 있습니다");
  });

  it("reports a failed cancel and lets the user try again", async () => {
    const { user } = await openOrders((path) => path.startsWith("/orders?") ? [order("000001", {})]
      : path.endsWith("/cancel") ? json({ code: "broker_unavailable", message: "KIS timeout" }, 503) : undefined);
    await user.click(await screen.findByRole("button", { name: "취소" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("000001 주문을 취소하지 못했습니다: 증권사가 답하지 않습니다");
    await waitFor(() => expect(screen.getByRole("button", { name: "취소" })).toBeEnabled());
  });

  it("sorts by the real number, not by its text", async () => {
    const { user } = await openOrders((path) => path.startsWith("/orders?")
      ? [order("000001", { quantity: "9" }), order("000002", { quantity: "100" }), order("000003", { quantity: "20" })] : undefined);
    const table = await screen.findByRole("table", { name: "주문" });
    await user.click(within(table).getByRole("button", { name: "체결 / 주문" }));
    const tickers = () => within(table).getAllByRole("row").slice(1).map((row) => within(row).getByRole("button", { name: /차트 열기/ }).textContent);
    expect(tickers()).toEqual(["000002", "000003", "000001"]);
    await user.click(within(table).getByRole("button", { name: "체결 / 주문" }));
    expect(tickers()).toEqual(["000001", "000003", "000002"]);
  });
});

describe("an order the broker never confirmed", () => {
  const unknown = order("000005", { status: "unknown_submit", broker_order_id: null, idempotency_key: "k1-unknown-outcome-0001" });

  async function openDialog(respond: (body: unknown) => unknown) {
    const { user, server } = await openOrders((path, init) => path.startsWith("/orders?") ? [unknown]
      : path === "/orders/k1-unknown-outcome-0001/resolve" ? respond(JSON.parse(String(init?.body))) : undefined);
    await user.click(await screen.findByTestId("resolve-order-btn"));
    return { user, bodies: () => server.calls.filter(({ path }) => path.endsWith("/resolve")).map(({ body }) => body) };
  }

  it("is closed as not placed only after the operator gives a reason", async () => {
    const { user, bodies } = await openDialog(() => ({ ...unknown, status: "rejected" }));
    expect(screen.getByTestId("resolve-order-confirm")).toBeDisabled();
    await user.type(screen.getByLabelText("확인한 내용"), "앱에 주문 없음");
    await user.click(screen.getByTestId("resolve-order-confirm"));
    await waitFor(() => expect(screen.queryByTestId("resolve-order-confirm")).toBeNull());
    expect(bodies()).toEqual([{ reason: "앱에 주문 없음", broker_order_id: null, ruled_out_broker_order_ids: [] }]);
  });

  it.each([
    ["0030012345", { broker_order_id: "0030012345", ruled_out_broker_order_ids: [] }],
    ["모두 이 주문이 아니에요", { broker_order_id: null, ruled_out_broker_order_ids: ["0030012345"] }],
  ])("asks about a listed broker order and sends the answer %s", async (choice, expected) => {
    let calls = 0;
    const { user, bodies } = await openDialog(() => ++calls === 1
      ? json({ code: "order_may_exist_at_broker", message: "maybe", detail: ["0030012345"] }, 409)
      : { ...unknown, status: "submitted", broker_order_id: "0030012345" });
    await user.type(screen.getByLabelText("확인한 내용"), "checked");
    await user.click(screen.getByTestId("resolve-order-confirm"));
    const option = await screen.findByRole("radio", { name: choice });
    expect(screen.getByTestId("resolve-order-confirm")).toBeDisabled();
    await user.click(option);
    await user.click(screen.getByTestId("resolve-order-confirm"));
    await waitFor(() => expect(bodies()).toHaveLength(2));
    expect(bodies()[1]).toEqual({ reason: "checked", ...expected });
  });

  it("says so when the broker proves that an order closed as not placed was placed", async () => {
    const { user } = await openDialog(() => ({ ...unknown, status: "filled", broker_order_id: "0030012345" }));
    await user.type(screen.getByLabelText("확인한 내용"), "앱에 주문 없음");
    await user.click(screen.getByTestId("resolve-order-confirm"));
    expect(await screen.findByText(/증권사 기록에서 이 주문을 찾았어요 \(주문번호 0030012345\)/)).toBeVisible();
    await user.click(screen.getByRole("button", { name: "확인" }));
    expect(screen.queryByText(/증권사 기록에서/)).toBeNull();
  });

  it("keeps the dialog open with the error when the broker cannot be checked", async () => {
    const { user } = await openDialog(() => json({ code: "broker_unavailable", message: "KIS down", detail: null }, 503));
    await user.type(screen.getByLabelText("확인한 내용"), "checked");
    await user.click(screen.getByTestId("resolve-order-confirm"));
    expect(await screen.findByText(/주문을 그대로 뒀습니다. 증권사가 답하지 않습니다/)).toBeVisible();
    expect(screen.getByTestId("resolve-order-confirm")).toBeEnabled();
  });

  it("is not offered once the order has a broker number, or while it is still being sent", async () => {
    await openOrders((path) => path.startsWith("/orders?")
      ? [{ ...unknown, broker_order_id: "0030012345" }, order("000006", { status: "pending_submit", broker_order_id: null })] : undefined);
    await screen.findByRole("row", { name: /000005/ });
    expect(screen.queryByTestId("resolve-order-btn")).toBeNull();
  });
});

describe("fills", () => {
  it("lists only orders with fills and reports a sync, even when nothing changed", async () => {
    let filled = false;
    const { user } = await openOrders((path) => {
      if (path.startsWith("/orders?")) return [order("000001", filled ? { status: "filled", filled_qty: "5", avg_fill_price: "69800" } : {}), order("000002", {})];
      if (path !== "/orders/reconcile") return undefined;
      const first = !filled;
      filled = true;
      return { checked: first ? 1 : 0, updated: first ? 1 : 0, filled: first ? 1 : 0, partially_filled: 0, cancelled: 0, rejected: 0, unchanged: 0, as_of_utc: NOW };
    }, /^체결/);
    expect(await screen.findByText("체결된 주문이 없습니다")).toBeVisible();
    await user.click(screen.getByTestId("reconcile-orders-btn"));
    const row = await screen.findByRole("row", { name: /000001/ });
    expect(row).toHaveTextContent("5 / 5");
    expect(row).toHaveTextContent("349,000");
    expect(screen.queryByRole("row", { name: /000002/ })).toBeNull();
    await user.click(screen.getByTestId("reconcile-orders-btn"));
    expect(await screen.findByText("동기화했습니다. 확인할 미체결 주문이 없습니다.")).toBeVisible();
  });
});

describe("decisions", () => {
  it("says that an order placed by hand was placed by hand, not that a strategy condition was met", async () => {
    const receipt = { schema_version: 1, receipt_id: "receipt-by-hand-01", run_id: "ui-1", schedule_id: null, workflow_id: "manual-dashboard", order_idempotency_key: "k", approval_id: null, mode: "paper", channel: "manual_ui",
      execution_policy: null, symbol: { exchange: "KRX", ticker: "005930" }, side: "buy", quantity: "1", reference_price: "70000", outcome: "order_submitted", primary_reason_code: "MANUAL_ORDER",
      reason_params: {}, evidence_hash: null, repeat_count: 1, decided_at_utc: NOW, last_observed_at_utc: NOW, tags: [] };
    vi.stubGlobal("fetch", async () => json([{ receipt, evidence: null }]));
    await openOrders(() => undefined, /^판단 기록/);
    expect(await screen.findByRole("row", { name: /005930/ })).toHaveTextContent("직접 낸 주문");
  });

  it("asks the server for the chosen group and says why when there is nothing", async () => {
    const urls: string[] = [];
    vi.stubGlobal("fetch", async (input: RequestInfo | URL) => { urls.push(String(input)); return json([]); });
    const { user } = await openOrders(() => undefined, /^판단 기록/);
    expect(await screen.findByText("이 조건의 기록이 없습니다")).toBeVisible();
    await user.selectOptions(screen.getByLabelText("보기"), "안 산 이유");
    await waitFor(() => expect(urls.some((url) => url.includes("outcome_group=non_trade"))).toBe(true));
  });
});
