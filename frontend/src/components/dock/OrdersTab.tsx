"use client";

import { ReceiptText, Sparkles } from "lucide-react";
import { useEffect, useRef, useState } from "react";

import { byDecimal, byText, SideCell, SymbolCell, TimeCell } from "@/components/dock/cells";
import { useTrading } from "@/components/frame/trading";
import { useWorkbench } from "@/components/frame/workbench";
import { CancelSaleDialog } from "@/components/dock/CancelSaleDialog";
import { ResolveOrderDialog } from "@/components/ResolveOrderDialog";
import { Alert, Button, DataTable, EmptyState, ResourceView, StateBadge, type DataColumn, type StateTone } from "@/components/ui";
import { useCopy, useI18n } from "@/design-system/i18n";
import { decimalSign, formatPrice, multiplyDecimal } from "@/lib/format";
import { canCancel, isUnresolvedOrderStatus, needsOperator, orderReason, strategySaleReason } from "@/lib/order-status";
import { describeFailure } from "@/lib/plain-error";
import { humanizeRiskReasons, orderCurrency } from "@/lib/risk-reason";
import type { OrderRecord, OrderStatus } from "@/lib/schemas";
import { symbolCode, symbolKey } from "@/lib/symbols";

const TONE: Record<OrderStatus, StateTone> = {
  pending_submit: "problem",
  unknown_submit: "problem",
  submitted: "waiting",
  partially_filled: "waiting",
  filled: "ok",
  cancelled: "off",
  rejected: "problem",
};

export function OrdersTab({ fillsOnly = false, onOpenReceipt }: { fillsOnly?: boolean; onOpenReceipt: (order: OrderRecord) => void }) {
  const { client, orders, orderPage, refreshBook } = useTrading();
  const { askAgent, focusedOrder } = useWorkbench();
  const { locale, messages } = useI18n();
  const t = useCopy();
  const [cancelling, setCancelling] = useState<ReadonlySet<string>>(new Set());
  const inFlight = useRef(new Set<string>());
  const [failure, setFailure] = useState<string | null>(null);
  const [asking, setAsking] = useState<OrderRecord | null>(null);
  const [resolving, setResolving] = useState<OrderRecord | null>(null);
  const body = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (focusedOrder) body.current?.querySelector('[aria-selected="true"]')?.scrollIntoView?.({ block: "nearest" });
  }, [focusedOrder]);

  async function cancel(order: OrderRecord) {
    const key = order.idempotency_key;
    if (inFlight.current.has(key)) return;
    inFlight.current.add(key);
    setCancelling(new Set(inFlight.current));
    setFailure(null);
    try {
      await client.cancelOrder(key);
    } catch (error) {
      setFailure(t(`${order.symbol.ticker} 주문을 취소하지 못했습니다`, `Could not cancel ${order.symbol.ticker}`) + `: ${describeFailure(error)}`);
    } finally {
      await refreshBook();
      inFlight.current.delete(key);
      setCancelling(new Set(inFlight.current));
    }
  }

  const price = (order: OrderRecord) => order.avg_fill_price ?? order.limit_price;
  const note = (order: OrderRecord): string =>
    order.rejection_reason
      ? humanizeRiskReasons(order.rejection_reason, { locale, currency: orderCurrency(order.symbol) }).join(" ")
      : isUnresolvedOrderStatus(order.status)
        ? needsOperator(order)
          ? t("증권사가 받았는지 확인되지 않아 이 종목의 새 매수가 막혀 있습니다. 증권사 앱에서 확인한 뒤 정리하세요.", "Unconfirmed at the broker, so new buys of this symbol are blocked. Check the broker's own app, then resolve it.")
          : t("증권사 답을 확인하지 못했습니다. 체결 동기화로 확인하세요.", "The broker's answer is unknown. Sync fills to check.")
        : order.status === "cancelled" && order.cancel_requested_by === "user"
          ? t("직접 취소했습니다.", "You cancelled it.")
          : order.status === "cancelled" && order.cancel_requested_by === "engine"
            ? order.side === "sell"
              ? t("이 가격으로는 팔리지 않아 앱이 거둬들였습니다. 남은 수량은 전략이 다시 판단합니다.", "It could not fill at this price, so the app took it back. The strategy decides about the rest.")
              : t("전략이 팔기로 해서 남은 매수를 앱이 거둬들였습니다.", "The strategy decided to sell, so the app took back this open buy.")
            : orderReason(order, locale === "ko");

  const columns: DataColumn<OrderRecord>[] = [
    { id: "time", header: fillsOnly ? t("갱신 시각", "Updated") : t("주문 시각", "Time"),
      cell: (order) => <TimeCell iso={fillsOnly ? order.updated_at_utc : order.created_at_utc} />,
      compare: byText((order) => (fillsOnly ? order.updated_at_utc : order.created_at_utc)) },
    { id: "symbol", title: true, header: t("종목", "Symbol"), cell: ({ symbol }) => <SymbolCell symbol={symbol} />, compare: byText(({ symbol }) => symbolKey(symbol)) },
    { id: "side", header: t("구분", "Side"), cell: (order) => <SideCell order={order} />, compare: byText(({ side }) => side) },
    { id: "quantity", header: t("체결 / 주문", "Filled / ordered"), align: "end", cell: (order) => `${order.filled_qty} / ${order.quantity}`, compare: byDecimal(({ quantity }) => quantity) },
    { id: "price", header: fillsOnly ? t("평균 체결가", "Avg fill") : t("가격", "Price"), align: "end", cell: (order) => {
      const shown = price(order);
      return shown ? formatPrice(shown, orderCurrency(order.symbol)) : messages.orderLog.marketShort;
    } },
    ...(fillsOnly ? [{
      id: "amount", header: t("체결 금액", "Amount"), align: "end" as const, cell: (order: OrderRecord) =>
        order.avg_fill_price ? formatPrice(multiplyDecimal(order.avg_fill_price, order.filled_qty), orderCurrency(order.symbol)) : "—",
    }] : []),
    { id: "status", header: t("상태", "Status"), cell: ({ status }) => <StateBadge tone={TONE[status]}>{messages.orderStatus[status]}</StateBadge>, compare: byText(({ status }) => status) },
    { id: "note", header: t("사유", "Reason"), grow: true, cell: (order) => <span title={note(order)} className="text-muted-foreground min-[760px]:break-keep min-[760px]:whitespace-normal">{note(order) || "—"}</span> },
    { id: "actions", header: t("동작", "Actions"), align: "end", actions: true, cell: (order) => (
      <span className="inline-flex gap-1">
        {canCancel(order) && (
          <Button size="sm" variant="outline" disabled={cancelling.has(order.idempotency_key)} onClick={() => strategySaleReason(order) ? setAsking(order) : void cancel(order)}>
            {cancelling.has(order.idempotency_key) ? messages.orderLog.cancelling : messages.orderLog.cancel}
          </Button>
        )}
        {needsOperator(order) && (
          <Button size="sm" variant="outline" data-testid="resolve-order-btn" onClick={() => setResolving(order)}>{t("접수 여부 정리", "Resolve")}</Button>
        )}
        {order.status === "rejected" && (
          <Button size="sm" variant="ghost" aria-label={t(`${order.symbol.ticker} 거절 이유를 AI에게 묻기`, `Ask AI why ${order.symbol.ticker} was rejected`)}
            onClick={() => askAgent({
              prompt: t("이 주문은 왜 거절됐나요? 어떻게 바꾸면 통과하나요?", "Why was this order rejected, and what would make it pass?"),
              selection: { kind: "order", id: order.idempotency_key.slice(0, 64), label: `${symbolCode(order.symbol, locale)} ${messages.orderSide[order.side]} ${order.quantity} · ${messages.orderStatus[order.status]}` },
            })}>
            <Sparkles size={13} aria-hidden />AI
          </Button>
        )}
        <Button size="sm" variant="ghost" aria-label={t(`${order.symbol.ticker} 판단 기록`, `Decision record for ${order.symbol.ticker}`)} onClick={() => onOpenReceipt(order)}>
          <ReceiptText size={14} aria-hidden />{t("근거", "Why")}
        </Button>
      </span>
    ) },
  ];

  return (
    <div ref={body} className="@container">
      {failure && <Alert role="alert" tone="error" className="m-2 text-xs">{failure}</Alert>}
      <ResourceView resource={orders} label={t("주문", "orders")} onRetry={() => void refreshBook()}>
        {(all) => {
          const rows = fillsOnly ? all.filter(({ filled_qty }) => decimalSign(filled_qty) > 0) : all;
          return (
            <>
              <DataTable label={fillsOnly ? t("체결", "Fills") : t("주문", "Orders")} rows={rows} columns={columns}
                rowKey={({ idempotency_key }) => idempotency_key} selectedKey={focusedOrder}
                empty={fillsOnly
                  ? <EmptyState title={t("체결된 주문이 없습니다", "No fills")} detail={t("증권사에서 체결됐는데 보이지 않으면 체결 동기화를 누르세요.", "If the broker shows a fill, press Sync fills.")} />
                  : <EmptyState title={t("주문이 없습니다", "No orders")} detail={t("보낸 주문과 거절된 주문이 모두 여기에 남습니다.", "Sent and rejected orders both stay here.")} />} />
              {all.length >= orderPage && (
                <p className="px-3 py-2 text-xs text-muted-foreground">
                  {t(`최근 주문 ${orderPage}건 안에서 보여줍니다.`, `From the latest ${orderPage} orders.`)}
                </p>
              )}
            </>
          );
        }}
      </ResourceView>
      {asking && <CancelSaleDialog order={asking} onClose={() => setAsking(null)} onConfirm={() => cancel(asking)} />}
      {resolving && (
        <ResolveOrderDialog key={resolving.idempotency_key} order={resolving} client={client} onClose={() => setResolving(null)} onResolved={refreshBook} />
      )}
    </div>
  );
}
