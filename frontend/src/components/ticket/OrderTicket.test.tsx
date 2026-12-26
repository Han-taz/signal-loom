import { act, cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { useWorkbench, type TicketRequest } from "@/components/frame/workbench";
import type { OrderIntentRequest, OrderRecord } from "@/lib/schemas";
import { fakeClient, json, NOW, orderFor, status, type Handler } from "@/test/fake-server";
import { renderApp } from "@/test/render-app";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function Opener({ request }: { request: TicketRequest }) {
  const { openTicket, setSymbol } = useWorkbench();
  return (
    <>
      <button onClick={() => openTicket(request)}>open ticket</button>
      <button onClick={() => setSymbol({ exchange: "NASDAQ", ticker: "MSFT" })}>go to MSFT</button>
    </>
  );
}

const SAMSUNG: TicketRequest = { symbol: { exchange: "KRX", ticker: "005930" }, side: "buy" };
const APPLE: TicketRequest = { symbol: { exchange: "NASDAQ", ticker: "AAPL" }, side: "buy", limitPrice: "200" };

const price = () => screen.getByRole<HTMLInputElement>("textbox", { name: /지정가|예상 가격/ });
const quantity = () => screen.getByRole<HTMLInputElement>("textbox", { name: "수량 (주)" });
const submit = () => screen.getByTestId("submit-order-intent");
const form = () => screen.getByRole("form", { name: "주문서" });

async function openTicket(handle: Handler = () => undefined, request: TicketRequest = APPLE) {
  const user = userEvent.setup();
  const server = fakeClient(handle);
  const view = renderApp(<Opener request={request} />, { client: server.client });
  await waitFor(() => expect(screen.getByTestId("kill-switch-status")).toHaveTextContent("정지 꺼짐"));
  await user.click(screen.getByText("open ticket"));
  return { user, server, view, intents: () => server.sent("/orders/intents").map(({ body }) => body as OrderIntentRequest) };
}

/** Keeps what it was sent, so the order list agrees with the answers. */
function exchange(answer: (intent: OrderIntentRequest, count: number) => Partial<OrderRecord> | Response) {
  const book: OrderRecord[] = [];
  let count = 0;
  const handle: Handler = (path, init) => {
    if (path.startsWith("/orders?")) return book;
    if (path !== "/orders/intents") return undefined;
    const intent = JSON.parse(String(init?.body)) as OrderIntentRequest;
    const result = answer(intent, ++count);
    if (result instanceof Response) return result;
    const order = orderFor(intent, result);
    book.unshift(order);
    return json(order, 201);
  };
  return { handle, book };
}

describe("what the ticket sends", () => {
  it("sends exactly what the button says", async () => {
    const { user, intents } = await openTicket(exchange(() => ({})).handle, SAMSUNG);
    await user.clear(price());
    await user.type(price(), "70000");
    await user.type(quantity(), "5");
    await user.click(screen.getByRole("radio", { name: "매도" }));
    expect(submit()).toHaveTextContent("모의투자 · 삼성전자 5주 70,000원 매도");
    expect(screen.getByTestId("order-preview")).toHaveTextContent("350,000원");
    await user.click(submit());
    expect(await within(form()).findByText("005930 5주 매도 · 접수됨")).toBeVisible();
    expect(intents()).toMatchObject([{ strategy_id: "manual-dashboard", symbol: SAMSUNG.symbol, side: "sell", quantity: "5",
      spec: { kind: "limit", limit_price: "70000" }, reference_price: "70000" }]);
  });

  it.each([
    ["0", "200", "수량은 1주 이상이어야 합니다."],
    ["-1", "200", "수량은 1주 이상이어야 합니다."],
    ["abc", "200", "수량은 쉼표 없이 숫자로 입력하세요."],
    ["", "200", "수량을 입력하세요."],
    ["1.5", "200", "1주 단위로만 주문할 수 있습니다."],
    ["1", "", "가격을 입력하세요."],
    ["1", "0", "가격은 0보다 커야 합니다."],
    ["1", "-5", "가격은 0보다 커야 합니다."],
    ["1", "1,000", "가격은 쉼표 없이 숫자로 입력하세요."],
  ])("refuses quantity %j at price %j and says why", async (amount, limit, message) => {
    const { server } = await openTicket();
    fireEvent.change(quantity(), { target: { value: amount } });
    fireEvent.change(price(), { target: { value: limit } });
    expect(within(form()).getAllByText(message)[0]).toBeInTheDocument();
    expect(submit()).toBeDisabled();
    fireEvent.submit(form());
    expect(server.sent("/orders/intents")).toHaveLength(0);
  });

  it("offers market orders in Korea only", async () => {
    const { user, intents } = await openTicket(exchange(() => ({})).handle, { ...SAMSUNG, limitPrice: "70000", quantity: "1" });
    await user.click(screen.getByRole("button", { name: "시장가로 바꾸기" }));
    await user.click(submit());
    await waitFor(() => expect(intents()[0]?.spec).toEqual({ kind: "market" }));
    await user.click(screen.getByText("go to MSFT"));
    expect(screen.queryByRole("button", { name: "시장가로 바꾸기" })).toBeNull();
    expect(screen.getByRole("textbox", { name: "지정가" })).toBeInTheDocument();
  });

  it("keeps the source that opened it on the order record", async () => {
    const { user, intents } = await openTicket(exchange(() => ({})).handle,
      { ...APPLE, quantity: "1", strategyId: "radar-practice-1share", rationale: "발굴 신호" });
    await user.click(submit());
    await waitFor(() => expect(intents()[0]).toMatchObject({ strategy_id: "radar-practice-1share", rationale: "발굴 신호" }));
  });
});

describe("keyboard", () => {
  it("takes the focus to the quantity, and needs two presses of Enter to send", async () => {
    const { user, intents } = await openTicket(exchange(() => ({})).handle);
    expect(quantity()).toHaveFocus();
    await user.keyboard("{Enter}");
    expect(quantity()).toHaveFocus();
    await user.keyboard("3{Enter}");
    expect(submit()).toHaveFocus();
    expect(submit()).toHaveTextContent("3주 $200.00 매수");
    expect(intents()).toHaveLength(0);
    await user.keyboard("{Enter}");
    await waitFor(() => expect(intents()).toHaveLength(1));
  });

  it("goes back to the control that opened it on Escape", async () => {
    const { user } = await openTicket();
    await user.keyboard("{Escape}");
    expect(screen.getByText("open ticket")).toHaveFocus();
  });
});

describe("a paper order goes out without a question", () => {
  const cancelled = (status: number) => (path: string) => path.endsWith("/cancel") ? json(status === 200 ? { ...orderFor(book[0]!), status: "cancelled" } : { code: "broker_unavailable", message: "down" }, status) : undefined;
  let book: OrderIntentRequest[] = [];
  it.each([[200, "취소됨"], [503, "주문을 취소하지 못했습니다"]])("and can be taken back from the ticket (%i)", async (code, text) => {
    book = [];
    const market = exchange((intent) => { book.push(intent); return {}; });
    const { user } = await openTicket((path, init) => cancelled(code)(path) ?? market.handle(path, init), { ...APPLE, quantity: "1" });
    await user.click(submit());
    expect(screen.queryByRole("alertdialog")).toBeNull();
    await user.click(await within(form()).findByRole("button", { name: "주문 취소" }));
    expect(await within(form()).findByText(new RegExp(text))).toBeVisible();
  });
});

describe("the ticket never loses an order", () => {
  it("keeps the key and reports no success while the broker has not confirmed", async () => {
    const { user, intents } = await openTicket(exchange(() => ({ status: "unknown_submit", broker_order_id: null })).handle, { ...APPLE, quantity: "1" });
    await user.click(submit());
    expect(await screen.findByTestId("unresolved-orders")).toHaveTextContent("AAPL 나스닥 매수 1주");
    expect(within(form()).queryByText(/접수됨/)).toBeNull();
    await user.click(submit());
    await waitFor(() => expect(intents()).toHaveLength(2));
    expect(intents()[1]?.run_id).toBe(intents()[0]?.run_id);
  });

  it("still knows the unconfirmed order after a reload, and sends it again with the same key", async () => {
    const market = exchange((_, count) => count === 1 ? json({ code: "backend_timeout", message: "timed out" }, 504) : {});
    const first = await openTicket(market.handle, { ...APPLE, quantity: "1" });
    await first.user.click(submit());
    await screen.findByTestId("unresolved-orders");
    const key = first.intents()[0]?.run_id;
    first.view.unmount();

    const server = fakeClient(market.handle);
    renderApp(<p>another screen</p>, { client: server.client });
    const notice = await screen.findByTestId("unresolved-orders");
    await waitFor(() => expect(notice).toHaveTextContent("서버 기록에 이 주문이 없습니다"));
    await userEvent.click(within(notice).getByRole("button", { name: "같은 주문 다시 보내기" }));
    await waitFor(() => expect(screen.queryByTestId("unresolved-orders")).toBeNull());
    expect((server.sent("/orders/intents")[0]?.body as OrderIntentRequest).run_id).toBe(key);
  });

  it("reports the result once the order list has it", async () => {
    const market = exchange(() => ({ status: "unknown_submit", broker_order_id: null }));
    const { user } = await openTicket((path, init) => {
      if (path === "/orders/reconcile") {
        market.book[0] = { ...market.book[0]!, status: "filled", filled_qty: "1" };
        return { checked: 1, updated: 1, filled: 1, partially_filled: 0, cancelled: 0, rejected: 0, unchanged: 0, as_of_utc: NOW };
      }
      return market.handle(path, init);
    }, { ...APPLE, quantity: "1" });
    await user.click(submit());
    const notice = await screen.findByTestId("unresolved-orders");
    await user.click(within(notice).getByRole("button", { name: "체결 동기화" }));
    await waitFor(() => expect(screen.queryByTestId("unresolved-orders")).toBeNull());
    expect(within(form()).getByText("확인됨: AAPL 1주 매수 · 체결완료")).toBeVisible();
  });

  it.each([
    ["0", "이미 취소된 주문이에요. 새 주문은 보내지 않았어요."],
    ["2", "2주가 체결된 뒤 나머지가 취소된 주문이에요. 새 주문은 보내지 않았어요."],
  ])("shows a replayed cancelled order with %s filled as over, never as accepted", async (filled, message) => {
    const { user } = await openTicket(exchange(() => ({ status: "cancelled", filled_qty: filled })).handle, { ...APPLE, quantity: "3" });
    await user.click(submit());
    expect(await within(form()).findByRole("alert")).toHaveTextContent(message);
    expect(within(form()).queryByText(/접수됨/)).toBeNull();
  });

  it("lets the operator settle an unconfirmed order from the notice, and then reports it as closed", async () => {
    const market = exchange(() => ({ status: "unknown_submit", broker_order_id: null }));
    const { user } = await openTicket((path, init) => {
      if (path.endsWith("/resolve")) {
        market.book[0] = { ...market.book[0]!, status: "rejected", rejection_reason: "operator_confirmed_not_placed (앱에 주문 없음)" };
        return market.book[0];
      }
      return market.handle(path, init);
    }, { ...APPLE, quantity: "1" });
    await user.click(submit());
    const notice = await screen.findByTestId("unresolved-orders");
    await user.click(await within(notice).findByRole("button", { name: "접수 여부 정리" }));
    await user.type(screen.getByLabelText("확인한 내용"), "앱에 주문 없음");
    await user.click(screen.getByTestId("resolve-order-confirm"));
    await waitFor(() => expect(screen.queryByTestId("unresolved-orders")).toBeNull());
    expect(await within(form()).findByRole("alert")).toHaveTextContent("접수되지 않은 주문으로 직접 정리했어요 (앱에 주문 없음)");
  });

  it.each([
    ["a new rejection", json({ code: "risk_rejected", message: "", detail: ["market_closed:NASDAQ"] }, 422)],
    ["a replayed one", null],
  ])("shows %s as a rejection in plain words", async (_name, response) => {
    const { user } = await openTicket(exchange(() => response ?? { status: "rejected", rejection_reason: "market_closed:NASDAQ" }).handle, { ...APPLE, quantity: "1" });
    await user.click(submit());
    const alert = await within(form()).findByRole("alert");
    expect(alert).toHaveTextContent("거절됨");
    expect(alert).toHaveTextContent("미국 정규장이 열려 있지 않아요");
    expect(alert).not.toHaveTextContent("market_closed");
    expect(within(form()).queryByText(/접수됨/)).toBeNull();
  });
});

describe("prices belong to one symbol", () => {
  it("clears the price and size when the symbol changes", async () => {
    const { user } = await openTicket(undefined, { ...APPLE, quantity: "7" });
    await user.click(screen.getByText("go to MSFT"));
    expect(price()).toHaveValue("");
    expect(quantity()).toHaveValue("");
    expect(screen.getByTestId("ticket-symbol")).toHaveTextContent("MSFT 나스닥");
  });

  it("loads a quote when opened without a price", async () => {
    await openTicket(undefined, { symbol: APPLE.symbol });
    await waitFor(() => expect(price()).toHaveValue("212.50"));
    expect(form()).toHaveTextContent("시세를 읽은 시각");
  });

  it("drops a late quote after the user typed a price", async () => {
    let answer!: (response: Response) => void;
    const { user } = await openTicket((path) => path.startsWith("/quotes/") ? new Promise<Response>((resolve) => { answer = resolve; }) : undefined, { symbol: APPLE.symbol });
    await user.type(price(), "180");
    await act(async () => answer(json({ symbol: APPLE.symbol, currency: "USD", last_price: "399", volume: 1, as_of_utc: NOW })));
    expect(price()).toHaveValue("180");
  });

  it("does not accept a quote for another symbol", async () => {
    await openTicket((path) => path.startsWith("/quotes/")
      ? { symbol: { exchange: "NASDAQ", ticker: "MSFT" }, currency: "USD", last_price: "1", volume: 1, as_of_utc: NOW } : undefined, { symbol: APPLE.symbol });
    expect(await screen.findByText("현재가를 읽지 못했습니다. 직접 입력하세요.")).toBeVisible();
    expect(price()).toHaveValue("");
  });
});

describe("safety", () => {
  it.each([
    ["halted", status({ halted: true }), "거래가 정지되어"],
    ["unknown", json({ code: "down", message: "down" }, 503), "거래 상태를 확인하지 못해"],
  ])("blocks ordering while trading is %s", async (_name, answer, reason) => {
    const server = fakeClient((path) => path === "/system/status" ? answer : undefined);
    renderApp(<Opener request={{ ...APPLE, quantity: "1" }} />, { client: server.client });
    await userEvent.click(screen.getByText("open ticket"));
    await waitFor(() => expect(form()).toHaveTextContent(reason));
    expect(submit()).toBeDisabled();
    fireEvent.submit(form());
    expect(server.sent("/orders/intents")).toHaveLength(0);
  });

  it("asks before a LIVE order and sends nothing when cancelled", async () => {
    const market = exchange(() => ({}));
    const { user, server } = await openTicket((path, init) => path === "/system/status" ? status({ mode: "live" }) : market.handle(path, init), { ...APPLE, quantity: "1" });
    await user.click(submit());
    expect(screen.getByRole("alertdialog")).toHaveTextContent("실제 돈으로 주문합니다");
    await user.click(screen.getByRole("button", { name: "취소" }));
    expect(server.sent("/orders/intents")).toHaveLength(0);
    await user.click(submit());
    await user.click(screen.getByTestId("confirm-dialog-confirm"));
    await waitFor(() => expect(server.sent("/orders/intents")).toHaveLength(1));
  });

  it("says when the risk preview could not run", async () => {
    vi.stubGlobal("fetch", async () => json({ code: "down", message: "down" }, 503));
    await openTicket(undefined, { ...APPLE, quantity: "1" });
    expect(await screen.findByTestId("order-risk-preview-failed")).toHaveTextContent("위험 사전 점검을 하지 못했습니다");
  });
});

describe("an order that would be refused", () => {
  const answer = (approved: boolean) => json({
    approved, rejection_reasons: approved ? [] : ["order_notional_exceeds_limit:1175000>1000000"], risk_checks: [], severity: approved ? "safe" : "danger",
    theme_id: "semiconductors_ai", theme_label_ko: "반도체", theme_label_en: "Chips", theme_weight_before: "0", theme_weight_after: "0.1",
    worst_scenario_id: "x", worst_stress_pnl_before_krw: "0", worst_stress_pnl_after_krw: "0", worst_stress_delta_krw: "0",
    unhedged_usd_ratio_before: "0", unhedged_usd_ratio_after: "0", warnings_ko: [], warnings_en: [],
  });

  it("switches the button off with the reason on it, also for Enter, and on again when the order fits", async () => {
    vi.stubGlobal("fetch", async (_: RequestInfo | URL, init?: RequestInit) => answer(!String(init?.body).includes('"quantity":"17"')));
    const { user, intents } = await openTicket(exchange(() => ({})).handle, { ...SAMSUNG, limitPrice: "70000", quantity: "17" });
    await waitFor(() => expect(submit()).toBeDisabled());
    expect(submit()).toHaveTextContent(/^보낼 수 없음: .*한도/);
    await user.type(quantity(), "{Enter}");
    fireEvent.submit(form());
    expect(submit()).not.toHaveFocus();
    expect(intents()).toEqual([]);

    await user.clear(quantity());
    await user.type(quantity(), "3");
    await waitFor(() => expect(submit()).toBeEnabled());
    expect(submit()).toHaveTextContent("삼성전자 3주 70,000원 매수");
  });
});

describe("sizing", () => {
  it("fills the quantity from a loss the user accepts", async () => {
    const asked: unknown[] = [];
    vi.stubGlobal("fetch", async (input: RequestInfo | URL, init?: RequestInit) => {
      if (!String(input).endsWith("/risk/xray/budget")) return json({ code: "down", message: "down" }, 503);
      asked.push(JSON.parse(String(init?.body)));
      return json({ symbol: APPLE.symbol, currency: "USD", entry_price: "200", stop_loss_price: "190.00", stop_loss_pct: "0.05", max_loss_amount: "50",
        per_share_risk: "10", recommended_qty: "5", estimated_notional: "1000", estimated_max_loss: "50", budget_qty: "5", notional_cap_qty: "5",
        weight_cap_qty: "9", cash_cap_qty: "7", binding_constraint: "loss_budget", explanation_ko: "손실 예산 기준 5주입니다.", explanation_en: "5 shares." });
    });
    const { user } = await openTicket();
    await user.click(screen.getByRole("button", { name: "손실로 계산" }));
    await user.type(screen.getByLabelText("잃어도 되는 금액 ($)"), "50");
    await user.click(await screen.findByRole("button", { name: "이 수량 사용" }));
    expect(quantity()).toHaveValue("5");
    expect(asked.at(-1)).toMatchObject({ entry_price: "200", max_loss_amount: "50", stop_loss_pct: "0.05" });
  });

  it("sells a share of what is held, in whole shares", async () => {
    const { user } = await openTicket(undefined, { ...SAMSUNG, side: "sell", limitPrice: "72000" });
    await user.click(await screen.findByRole("button", { name: "25%" }));
    expect(quantity()).toHaveValue("2");
    await user.click(screen.getByRole("button", { name: "전량" }));
    expect(quantity()).toHaveValue("10");
  });
});
