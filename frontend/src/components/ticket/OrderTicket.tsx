"use client";

import { Calculator, Minus, Plus, RefreshCw, TriangleAlert } from "lucide-react";
import { useCallback, useEffect, useRef, useState, type FormEvent, type KeyboardEvent } from "react";

import { SymbolSearch } from "@/components/frame/SymbolSearch";
import { useSymbolName } from "@/components/frame/symbol-name";
import { useTrading } from "@/components/frame/trading";
import { useWorkbench } from "@/components/frame/workbench";
import { OrderRiskPreviewPill } from "@/components/risk/OrderRiskPreviewPill";
import { LossSizer } from "@/components/ticket/LossSizer";
import { UnresolvedOrders } from "@/components/ticket/UnresolvedOrders";
import {
  EMPTY_DRAFT, MANUAL_STRATEGY, readDraft, type FieldProblem, type TicketDraft,
} from "@/components/ticket/ticket-draft";
import { Alert, Button, ConfirmDialog, Input, Label } from "@/components/ui";
import { useCopy, useI18n } from "@/design-system/i18n";
import { decimalSign, formatAmount, formatPrice } from "@/lib/format";
import { canCancel, endedOrderReason } from "@/lib/order-status";
import { describeFailure } from "@/lib/plain-error";
import { humanizeRiskReasons, orderCurrency } from "@/lib/risk-reason";
import type { OrderRecord, SymbolId } from "@/lib/schemas";
import { isKoreanSymbol, sameSymbol, symbolCode, symbolKey } from "@/lib/symbols";
import type { OrderRequest } from "@/lib/trading/order-desk";
import { resourceData } from "@/lib/trading/resource";

type Notice =
  | { kind: "accepted"; order: OrderRecord }
  | { kind: "ended"; order: OrderRecord }
  | { kind: "settled"; order: OrderRecord }
  | { kind: "rejected"; symbol: SymbolId; reasons: string[] }
  | { kind: "refused"; message: string }
  | { kind: "cancel_failed"; order: OrderRecord; message: string };

/** The app's only order form. Everything else opens it through `useWorkbench().openTicket`. */
export function OrderTicket() {
  const trading = useTrading();
  const { client, getQuote, refreshBook, safety, submitOrder, lastSettled } = trading;
  const { symbol, setSymbol, ticket, showDock } = useWorkbench();
  const { locale, messages } = useI18n();
  const t = useCopy();
  const catalogName = useSymbolName(symbol);
  const requestName = sameSymbol(ticket.request.symbol, symbol) ? ticket.request.name : undefined;
  const name = catalogName ?? requestName ?? symbol.ticker;
  const currency = orderCurrency(symbol);
  const korean = isKoreanSymbol(symbol);

  const [draft, setDraft] = useState<TicketDraft>(EMPTY_DRAFT);
  const [touched, setTouched] = useState(false);
  const [notice, setNotice] = useState<Notice | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [confirming, setConfirming] = useState<OrderRequest | null>(null);
  const [sizing, setSizing] = useState(false);
  const [quote, setQuote] = useState<"idle" | "loading" | "failed">("idle");
  const quoteRequest = useRef<AbortController | null>(null);

  /** Any edit or symbol change outranks a quote that is still on its way. */
  const dropQuote = useCallback(() => {
    quoteRequest.current?.abort();
    quoteRequest.current = null;
    setQuote("idle");
  }, []);
  useEffect(() => () => quoteRequest.current?.abort(), []);

  function edit(patch: Partial<TicketDraft>) {
    if ("price" in patch) dropQuote();
    setTouched(true);
    setNotice(null);
    setDraft((current) => ({ ...current, ...("price" in patch ? { priceAsOf: null } : {}), ...patch }));
  }

  const loadQuote = useCallback(async () => {
    dropQuote();
    const controller = new AbortController();
    quoteRequest.current = controller;
    setQuote("loading");
    try {
      const answer = await getQuote(symbol, controller.signal);
      if (controller.signal.aborted) return;
      if (!sameSymbol(answer.symbol, symbol) || answer.currency !== currency || decimalSign(answer.last_price) <= 0) {
        setQuote("failed");
        return;
      }
      setDraft((current) => ({ ...current, price: answer.last_price, priceAsOf: answer.as_of_utc }));
      setQuote("idle");
    } catch {
      if (!controller.signal.aborted) setQuote("failed");
    }
  }, [currency, dropQuote, getQuote, symbol]);

  const quantityField = useRef<HTMLInputElement>(null);
  const submitButton = useRef<HTMLButtonElement>(null);
  /** Where Escape goes back to. */
  const opener = useRef<Element | null>(null);
  const key = symbolKey(symbol);
  const shown = useRef({ key, revision: 0 });
  useEffect(() => {
    if (shown.current.key === key && shown.current.revision === ticket.revision) return;
    const request = shown.current.revision !== ticket.revision && symbolKey(ticket.request.symbol) === key ? ticket.request : null;
    shown.current = { key, revision: ticket.revision };
    dropQuote();
    setNotice(null);
    setTouched(false);
    // A price or a size belongs to one symbol, so neither may survive a change of symbol.
    setDraft((current) => ({
      ...EMPTY_DRAFT,
      side: request?.side ?? (request ? "buy" : current.side),
      orderKind: request?.orderKind === "market" ? "market" : "limit",
      quantity: request?.quantity ?? "",
      price: request?.limitPrice ?? "",
      priceAsOf: request?.priceAsOf ?? null,
      rationale: request?.rationale ?? "",
      strategyId: request?.strategyId ?? MANUAL_STRATEGY,
    }));
    if (!request) return;
    // Opening the ticket on purpose is asking for a price. Browsing symbols is not.
    if (!request.limitPrice) void loadQuote();
    // The price comes by itself, so the quantity is what is left to type.
    opener.current = document.activeElement;
    quantityField.current?.focus({ preventScroll: true });
    quantityField.current?.select();
  }, [dropQuote, key, loadQuote, ticket]);

  // An attempt the order list resolved later still needs an answer on the ticket.
  useEffect(() => {
    if (lastSettled) setNotice({ kind: "settled", order: lastSettled });
  }, [lastSettled]);

  const orderKind = korean ? draft.orderKind : "limit";
  const read = readDraft(symbol, draft);
  const orderPrice = read.kind === "ready" && read.order.spec.kind === "limit" ? formatAmount(read.order.spec.limit_price, currency, locale) : messages.orderKind.market;
  const mode = safety.mode;
  /** Why the server would refuse this very order. The button follows it. */
  const [refusal, setRefusal] = useState<string | null>(null);
  const canSubmit = read.kind === "ready" && !safety.blocked && mode !== null && !submitting && refusal === null;

  async function send(order: OrderRequest) {
    setSubmitting(true);
    setNotice(null);
    const outcome = await submitOrder(order);
    setSubmitting(false);
    switch (outcome.kind) {
      case "accepted":
        setNotice({ kind: "accepted", order: outcome.order });
        break;
      case "ended":
        setNotice({ kind: "ended", order: outcome.order });
        break;
      case "rejected":
        setNotice({ kind: "rejected", symbol: order.symbol, reasons: outcome.reasons });
        break;
      case "refused":
        setNotice({ kind: "refused", message: outcome.message });
        break;
      case "unresolved":
        // UnresolvedOrders reads the attempt from the desk, so it also shows after a reload.
        break;
      default: {
        const _exhaustive: never = outcome;
        return _exhaustive;
      }
    }
  }

  /** A paper order goes out without a question, so taking it back is one press away. */
  async function cancelSent(order: OrderRecord) {
    setSubmitting(true);
    try {
      setNotice({ kind: "ended", order: await client.cancelOrder(order.idempotency_key) });
    } catch (error) {
      setNotice({ kind: "cancel_failed", order, message: describeFailure(error) });
    }
    setSubmitting(false);
    void refreshBook();
  }

  function onSubmit(event: FormEvent) {
    event.preventDefault();
    setTouched(true);
    if (!canSubmit) return;
    if (mode === "live") setConfirming(read.order);
    else void send(read.order);
  }

  /** Enter in a field never sends. It moves to the button, which says exactly what will be sent. */
  function onKeyDown(event: KeyboardEvent<HTMLFormElement>) {
    if (event.nativeEvent.isComposing || event.defaultPrevented) return;
    const { target } = event;
    if (event.key === "Enter" && target instanceof HTMLInputElement && target.type !== "radio" && target.role !== "combobox") {
      event.preventDefault();
      setTouched(true);
      if (canSubmit) submitButton.current?.focus();
      else if (read.kind === "incomplete") (read.quantity ? quantityField.current : document.getElementById("ticket-price"))?.focus();
    } else if (event.key === "Escape") {
      event.preventDefault();
      const back = opener.current instanceof HTMLElement && opener.current.isConnected && opener.current !== document.body ? opener.current : document.getElementById("work");
      back?.focus();
    }
  }

  function problemText(field: "quantity" | "price", problem: FieldProblem | null): string | null {
    if (!problem) return null;
    const label = field === "quantity" ? t("수량", "Quantity") : t("가격", "Price");
    switch (problem) {
      case "missing": return t(`${label}을 입력하세요.`, `Enter a ${label.toLowerCase()}.`);
      case "not_number": return t(`${label}은 쉼표 없이 숫자로 입력하세요.`, `${label} must be a number without commas.`);
      case "not_positive": return field === "quantity" ? t("수량은 1주 이상이어야 합니다.", "Quantity must be at least 1.")
        : t("가격은 0보다 커야 합니다.", "Price must be above 0.");
      case "not_whole": return t("1주 단위로만 주문할 수 있습니다.", "Whole shares only.");
      default: {
        const _exhaustive: never = problem;
        return _exhaustive;
      }
    }
  }
  const quantityError = read.kind === "incomplete" && (touched && read.quantity !== "missing") ? problemText("quantity", read.quantity) : null;
  const priceError = read.kind === "incomplete" && (touched && read.price !== "missing") && !draft.price.endsWith(".")
    ? problemText("price", read.price) : null;
  const nextStep = read.kind === "ready" ? null : problemText("price", read.price) ?? problemText("quantity", read.quantity);

  const account = resourceData(trading.account);
  const balance = account?.balances[currency];
  const held = account?.positions.find((position) => sameSymbol(position.symbol, symbol));
  const whole = /^\d+$/.test(draft.quantity.trim()) ? BigInt(draft.quantity.trim()) : null;
  const sideText = messages.orderSide[draft.side];
  const share = (percent: bigint) => held ? String((BigInt(held.quantity.split(".")[0] ?? "0") * percent) / 100n) : "0";

  return (
    <form onSubmit={onSubmit} onKeyDown={onKeyDown} className="flex h-full min-h-0 flex-col" aria-label={t("주문서", "Order ticket")} noValidate>
      <div className="min-h-0 flex-1 space-y-3 overflow-y-auto p-3">
        <SymbolSearch label={t("주문할 종목", "Symbol to order")} placeholder={t("다른 종목 찾기", "Change symbol")} onSelect={setSymbol} />
        <div data-testid="ticket-symbol">
          <p className="truncate text-base font-semibold">{name}</p>
          <p className="sl-tabular text-xs text-muted-foreground">{symbolCode(symbol, locale)}{held && ` · ${t("보유", "holding")} ${held.quantity}${t("주", " sh")} · ${t("평균", "avg")} ${formatPrice(held.avg_cost, currency)}`}</p>
        </div>

        <UnresolvedOrders />

        <fieldset className="grid grid-cols-2 gap-1 rounded-md bg-surface-elevated p-1">
          <legend className="sr-only">{t("매수 또는 매도", "Side")}</legend>
          {(["buy", "sell"] as const).map((side) => (
            <label key={side} className="cursor-pointer rounded-sm py-1 text-center text-sm font-medium text-muted-foreground has-checked:bg-segment has-checked:text-foreground has-checked:shadow-sm has-focus-visible:ring-2 has-focus-visible:ring-ring">
              <input type="radio" name="ticket-side" className="sr-only" checked={draft.side === side} onChange={() => edit({ side })} />
              {messages.orderSide[side]}
            </label>
          ))}
        </fieldset>

        <div className="space-y-1">
          <div className="flex items-center justify-between">
            <Label htmlFor="ticket-price">
              {orderKind === "limit" ? t("지정가", "Limit price") : t("예상 가격 (시장가)", "Estimated price (market)")}
            </Label>
            {korean && (
              <button type="button" className="text-xs text-muted-foreground underline underline-offset-2 hover:text-foreground"
                onClick={() => edit({ orderKind: orderKind === "limit" ? "market" : "limit" })}>
                {orderKind === "limit" ? t("시장가로 바꾸기", "Use market") : t("지정가로 바꾸기", "Use limit")}
              </button>
            )}
          </div>
          <div className="flex gap-1.5">
            <Input id="ticket-price" inputMode="decimal" autoComplete="off" className="sl-tabular text-right" value={draft.price}
              aria-invalid={priceError !== null} aria-describedby="ticket-price-note" onChange={(event) => edit({ price: event.target.value })} />
            <Button variant="outline" disabled={quote === "loading"} data-testid="load-quote-btn" onClick={() => void loadQuote()} type="button">
              <RefreshCw size={13} aria-hidden className={quote === "loading" ? "animate-spin" : ""} />{t("현재가", "Quote")}
            </Button>
          </div>
          <p id="ticket-price-note" className={`sl-tabular -mb-2 min-h-4 text-xs ${priceError || quote === "failed" ? "text-warning-text" : "text-muted-foreground"}`}>
            {priceError ?? (quote === "failed" ? t("현재가를 읽지 못했습니다. 직접 입력하세요.", "Could not load a quote. Type a price.")
              : draft.priceAsOf ? `${t("시세를 읽은 시각", "Price read at")} ${new Date(draft.priceAsOf).toLocaleString(locale, { month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit", second: "2-digit" })}` : "")}
          </p>
        </div>

        <div className="space-y-1">
          <div className="flex items-center justify-between">
            <Label htmlFor="ticket-quantity">{t("수량 (주)", "Quantity (shares)")}</Label>
            <button type="button" aria-expanded={sizing} onClick={() => setSizing((open) => !open)}
              className="inline-flex items-center gap-1 text-xs text-muted-foreground underline underline-offset-2 hover:text-foreground">
              <Calculator size={12} aria-hidden />{t("손실로 계산", "Size by loss")}
            </button>
          </div>
          <div className="flex gap-1.5">
            <Input ref={quantityField} id="ticket-quantity" inputMode="numeric" autoComplete="off" className="sl-tabular text-right" value={draft.quantity}
              aria-invalid={quantityError !== null} aria-describedby="ticket-quantity-note" onChange={(event) => edit({ quantity: event.target.value })} />
            <Button type="button" variant="outline" className="w-8 px-0" aria-label={t("한 주 빼기", "One share fewer")}
              disabled={whole === null || whole <= 1n} onClick={() => whole !== null && edit({ quantity: String(whole - 1n) })}><Minus size={14} aria-hidden /></Button>
            <Button type="button" variant="outline" className="w-8 px-0" aria-label={t("한 주 더하기", "One share more")}
              onClick={() => edit({ quantity: String((whole ?? 0n) + 1n) })}><Plus size={14} aria-hidden /></Button>
          </div>
          {draft.side === "sell" && held && (
            <div className="flex gap-1.5" role="group" aria-label={t("보유 수량 비율", "Share of holding")}>
              {([25n, 50n, 100n] as const).map((percent) => (
                <Button key={String(percent)} type="button" size="sm" variant="outline" className="flex-1" disabled={share(percent) === "0"}
                  onClick={() => edit({ quantity: share(percent) })}>{percent === 100n ? t("전량", "All") : `${percent}%`}</Button>
              ))}
            </div>
          )}
          {quantityError && <p id="ticket-quantity-note" className="text-xs text-warning-text">{quantityError}</p>}
        </div>
        {sizing && <LossSizer symbol={symbol} price={draft.price} onUse={(quantity) => edit({ quantity })} />}

        <div className="space-y-1">
          <Label htmlFor="ticket-rationale">{t("주문 이유 (선택)", "Reason (optional)")}</Label>
          <Input id="ticket-rationale" value={draft.rationale} maxLength={1000} onChange={(event) => edit({ rationale: event.target.value })} />
        </div>

        {read.kind === "ready" && (
          <OrderRiskPreviewPill symbol={symbol} side={draft.side} quantity={read.order.quantity} referencePrice={read.order.reference_price}
            orderKind={read.order.spec.kind} limitPrice={read.order.spec.kind === "limit" ? read.order.spec.limit_price : null} locale={locale} haltState={safety.halt.kind} onRefusal={setRefusal} />
        )}
      </div>

      <div className="space-y-2 border-t border-border p-3">
        <dl className="sl-tabular grid grid-cols-[auto_1fr] gap-x-3 gap-y-0.5 text-xs text-muted-foreground">
          <dt>{t("예상 금액 (비용 제외)", "Estimate before costs")}</dt>
          <dd className="text-right text-sm font-semibold text-foreground" data-testid="order-preview">
            {read.kind === "ready" ? formatAmount(read.total, currency, locale) : "—"}
          </dd>
          <dt>{t("주문 가능 현금", "Cash available")}</dt>
          <dd className="text-right">{balance ? formatAmount(balance.cash_available, currency, locale) : t("확인 안 됨", "Unknown")}</dd>
        </dl>
        {notice && <TicketNotice notice={notice} busy={submitting} onCancel={(order) => void cancelSent(order)} onShowOrders={() => showDock("orders")} />}
        {safety.blocked && (
          <p className="flex items-center gap-1.5 text-xs text-warning-text">
            <TriangleAlert size={13} aria-hidden className="shrink-0" />
            {safety.halt.kind === "checking" ? t("거래할 수 있는지 확인하는 중입니다.", "Checking whether trading is allowed.")
              : safety.unverified ? t("거래 상태를 확인하지 못해 주문이 막혀 있습니다.", "Trading status is unknown, so orders are blocked.")
              : t("거래가 정지되어 주문이 막혀 있습니다.", "Trading is halted, so orders are blocked.")}
          </p>
        )}
        <Button ref={submitButton} type="submit" className="h-9 w-full" disabled={!canSubmit} data-testid="submit-order-intent">
          <span className="truncate">
            {submitting ? t("보내는 중", "Sending")
              : read.kind === "ready" && refusal ? t(`보낼 수 없음: ${refusal}`, `Cannot be sent: ${refusal}`)
              : read.kind === "ready"
                ? t(`${messages.tradingMode[mode ?? "connecting"]} · ${name} ${draft.quantity.trim()}주 ${orderPrice} ${sideText}`,
                    `${messages.tradingMode[mode ?? "connecting"]} · ${sideText} ${draft.quantity.trim()} ${symbol.ticker} ${orderPrice}`)
                : nextStep}
          </span>
        </Button>
      </div>

      <ConfirmDialog open={confirming !== null} onOpenChange={(open) => { if (!open) setConfirming(null); }}
        title={t("실제 돈으로 주문합니다", "This order uses real money")}
        description={confirming && (
          <span className="sl-tabular">
            {name} ({symbolCode(symbol, locale)}) · {messages.orderSide[confirming.side]} {confirming.quantity}{t("주", " shares")} · {messages.orderKind[confirming.spec.kind]}{" "}
            {confirming.spec.kind === "limit" && formatAmount(confirming.spec.limit_price, currency, locale)}
          </span>
        )}
        confirmLabel={t("실전 주문 보내기", "Send live order")}
        onConfirm={() => { if (confirming) void send(confirming); }} />
    </form>
  );
}

function TicketNotice({ notice, busy, onCancel, onShowOrders }: { notice: Notice; busy: boolean; onCancel: (order: OrderRecord) => void; onShowOrders: () => void }) {
  const { locale, messages } = useI18n();
  const t = useCopy();
  switch (notice.kind) {
    case "accepted":
    case "ended":
    case "settled": {
      const { order } = notice;
      const line = `${order.symbol.ticker} ${order.quantity}${t("주", " sh")} ${messages.orderSide[order.side]} · ${messages.orderStatus[order.status]}`;
      const ended = endedOrderReason(order);
      return (
        <Alert role={ended ? "alert" : "status"} tone={ended ? "warning" : "success"} className="flex items-center justify-between gap-2 text-xs">
          <span>
            {notice.kind === "settled" && t("확인됨: ", "Confirmed: ")}{line}
            {ended && <span className="block font-normal">{humanizeRiskReasons(ended, { locale, currency: orderCurrency(order.symbol) }).join(" ")}</span>}
          </span>
          <span className="flex shrink-0 gap-2.5">
            {notice.kind === "accepted" && canCancel(order) && <button type="button" className="underline underline-offset-2" disabled={busy} onClick={() => onCancel(order)}>{t("주문 취소", "Cancel order")}</button>}
            <button type="button" className="underline underline-offset-2" onClick={onShowOrders}>{t("주문 보기", "Orders")}</button>
          </span>
        </Alert>
      );
    }
    case "rejected":
      return (
        <Alert role="alert" tone="error" className="text-xs">
          {t("거절됨. ", "Rejected. ")}
          {humanizeRiskReasons(notice.reasons, { locale, currency: orderCurrency(notice.symbol) }).join(" ")}
        </Alert>
      );
    case "cancel_failed":
      return <Alert role="alert" tone="error" className="text-xs">{t(`${notice.order.symbol.ticker} 주문을 취소하지 못했습니다. `, `Could not cancel ${notice.order.symbol.ticker}. `)}{notice.message}</Alert>;
    case "refused":
      return <Alert role="alert" tone="error" className="text-xs">{t("주문을 보내지 못했습니다. ", "Not sent. ")}{notice.message}</Alert>;
    default: {
      const _exhaustive: never = notice;
      return _exhaustive;
    }
  }
}
