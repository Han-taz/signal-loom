"use client";

import { useState } from "react";

import { SymbolCell } from "@/components/dock/cells";
import { useSymbolName } from "@/components/frame/symbol-name";
import { useTrading } from "@/components/frame/trading";
import { OrderRiskPreviewPill } from "@/components/risk/OrderRiskPreviewPill";
import { Alert, Button, ConfirmDialog } from "@/components/ui";
import { useCopy, useI18n } from "@/design-system/i18n";
import { ApiRequestError } from "@/lib/api";
import { compactDecimal, compareDecimal, decimalSign, formatAmount, multiplyDecimal } from "@/lib/format";
import { endedOrderReason, isUnresolvedOrderStatus, orderReason } from "@/lib/order-status";
import { describeFailure } from "@/lib/plain-error";
import { humanizeRiskReasons, orderCurrency, riskRejectionMessage } from "@/lib/risk-reason";
import type { PendingApproval } from "@/lib/schemas";
import { symbolKey } from "@/lib/symbols";
import type { StrategySchedule } from "@/lib/workflow-schemas";

/** Refusals that end by themselves, so approving again helps. */
const PASSES = ["account_not_explained", "sale_already_open"];

interface ApprovalItemProps {
  approval: PendingApproval;
  /** The schedule that proposed it, for what it may sell now. Unknown while it cannot be read. */
  schedule: StrategySchedule | undefined;
  now: Date;
  /** The item leaves the list after a decision, so the list says what happened. */
  onDecided: (message: string) => void;
}

/** One order a strategy wants to place. Approving runs every risk check again on the server. */
export function ApprovalItem({ approval, schedule, now, onDecided }: ApprovalItemProps) {
  const { client, safety, refreshBook } = useTrading();
  const { locale, messages } = useI18n();
  const t = useCopy();
  const { approval_id: id, intent } = approval;
  const [busy, setBusy] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const [failure, setFailure] = useState<{ message: string; final: boolean } | null>(null);

  const currency = orderCurrency(intent.symbol);
  const price = intent.spec.kind === "limit" ? intent.spec.limit_price : intent.reference_price;
  const name = useSymbolName(intent.symbol) ?? intent.symbol.ticker;
  const what = `${name} ${messages.orderSide[intent.side]} ${intent.quantity}${t("주", " sh")}`;
  const secondsLeft = Math.floor((Date.parse(approval.expires_at_utc) - now.getTime()) / 1000);
  const expired = secondsLeft <= 0;
  const why = orderReason(intent, locale === "ko");

  const holding = intent.side === "sell" ? schedule?.holdings?.find(({ symbol }) => symbol === symbolKey(intent.symbol)) : undefined;
  const less = (sold: string) => t(`제안한 것은 ${intent.quantity}주였지만 ${sold}주만 주문했습니다.`, `${intent.quantity} were proposed, and only ${sold} were ordered.`) + " " + (
    intent.side === "buy" ? t("주문할 때 다시 계산해 줄었습니다. 이유는 판단 기록에 있습니다.", "The order was computed again and got smaller. The decisions say why.")
      : holding?.reason === "outside_sale" ? t("앱 밖에서 팔린 주식이 있거나 기록이 맞지 않아, 이 전략의 것이 확실한 수만 팔았습니다.", "Shares were sold outside the app, or the records do not match, so it sold only what is surely this strategy's.")
        : t("제안한 뒤 이 전략이 팔 수 있는 주식이 줄었습니다.", "This strategy could sell fewer shares than when it proposed."));

  async function approve() {
    if (busy || safety.blocked) return;
    setBusy(true);
    setFailure(null);
    try {
      const { order } = await client.approvePendingOrder(id, "dashboard_approved");
      const ended = endedOrderReason(order);
      if (ended) {
        setFailure({ message: humanizeRiskReasons(ended, { locale, currency }).join(" "), final: true });
      } else {
        onDecided(isUnresolvedOrderStatus(order.status)
          ? t(`${what} 주문을 보냈지만 증권사가 받았는지 확인하지 못했습니다.`, `${what} was sent, but the broker has not confirmed it.`)
          : compareDecimal(order.quantity, intent.quantity) < 0
            ? `${name}: ${less(compactDecimal(order.quantity))}`
            : t(`${what} 주문을 증권사가 받았습니다. 상태: ${messages.orderStatus[order.status]}`, `The broker has ${what}. Status: ${messages.orderStatus[order.status]}`));
      }
      await refreshBook();
    } catch (error) {
      setFailure({
        message: riskRejectionMessage(error, { locale, currency }) ?? describeFailure(error),
        final: error instanceof ApiRequestError && error.code === "risk_rejected" && !PASSES.some((reason) => error.detail?.includes(reason)),
      });
      // The server records a refused order, so the order list has a new row.
      void refreshBook();
    } finally {
      setBusy(false);
    }
  }

  async function decline() {
    if (busy) return;
    setBusy(true);
    setFailure(null);
    try {
      await client.rejectPendingOrder(id, "dashboard_declined");
      onDecided(t(`${what} 주문을 보내지 않기로 했습니다.`, `${what} was declined. Nothing was sent.`));
      await refreshBook();
    } catch (error) {
      setFailure({ message: describeFailure(error), final: false });
    } finally {
      setBusy(false);
    }
  }

  return (
    <div data-testid={`pending-approval-${id}`} className="grid gap-x-4 gap-y-2 @3xl:grid-cols-[minmax(0,1fr)_minmax(0,20rem)_auto]">
      <div className="min-w-0 text-sm">
        <p className="flex flex-wrap items-baseline gap-x-2">
          <SymbolCell symbol={intent.symbol} />
          <span className="font-semibold">{messages.orderSide[intent.side]} {intent.quantity}{t("주", " sh")}</span>
          <span className="sl-tabular font-semibold">{t("약 ", "about ")}{formatAmount(multiplyDecimal(price, intent.quantity), currency, locale)}</span>
          <span className="sl-tabular text-xs text-muted-foreground">
            {intent.spec.kind === "limit" ? t("지정가", "limit") : t("시장가, 기준가", "market, reference")} {formatAmount(price, currency, locale)}
          </span>
        </p>
        <p className="mt-0.5 text-xs text-muted-foreground">{approval.schedule_name}{why && ` · ${why}`}</p>
        <p className={`sl-tabular mt-0.5 text-xs ${secondsLeft < 300 ? "font-medium text-warning-text" : "text-muted-foreground"}`}>
          <time dateTime={approval.expires_at_utc}>{new Date(approval.expires_at_utc).toLocaleTimeString(locale, { hour: "2-digit", minute: "2-digit" })}</time>
          {expired ? t(" 만료됨. 승인할 수 없습니다.", " expired. It can no longer be approved.")
            : t(`까지 · ${Math.ceil(secondsLeft / 60)}분 남음`, ` deadline · ${Math.ceil(secondsLeft / 60)} min left`)}
        </p>
      </div>
      <div className="min-w-0">
        {!expired && holding && (holding.reason === "account_changed" ? (
          <p className="mb-1 text-xs text-warning-text" data-testid="approval-less">{t("지금 승인하면 팔리지 않을 수 있습니다. 계좌가 바뀐 이유를 확인하는 중이니 1분쯤 뒤에 승인하세요.", "Approving now may sell nothing, because a change of the account is being checked. Approve in about a minute.")}</p>
        ) : compareDecimal(holding.guarded, intent.quantity) < 0 && (
          <p className="mb-1 text-xs text-warning-text" data-testid="approval-less">{decimalSign(holding.guarded) === 0
            ? t("지금 승인하면 팔리지 않습니다. 앱 밖에서 팔린 주식이 있거나 기록이 맞지 않아 이 전략의 것이 확실한 주식이 없습니다.", "Approving now sells nothing. Shares were sold outside the app, or the records do not match, and none is surely this strategy's.")
            : t(`지금 승인하면 ${holding.guarded}주만 팝니다. 앱 밖에서 팔린 주식이 있거나 기록이 맞지 않아, 이 전략의 것이 확실한 수만 팝니다.`, `Approving now sells only ${holding.guarded}. Shares were sold outside the app, or the records do not match, so it sells only what is surely this strategy's.`)}</p>
        ))}
        {!expired && (
          <OrderRiskPreviewPill symbol={intent.symbol} side={intent.side} quantity={intent.quantity} referencePrice={intent.reference_price}
            orderKind={intent.spec.kind} limitPrice={intent.spec.kind === "limit" ? intent.spec.limit_price : null} locale={locale} haltState={safety.halt.kind} />
        )}
      </div>
      <div className="flex items-start gap-2">
        <Button size="sm" data-testid={`approve-order-${id}`} disabled={busy || safety.blocked || expired}
          title={safety.blocked ? t("거래가 정지되었거나 상태를 확인하지 못해 승인할 수 없습니다", "Trading is halted or unverified, so approving is off") : undefined}
          onClick={() => { if (safety.mode === "live") setConfirming(true); else void approve(); }}>
          {busy ? t("처리 중", "Working") : t("승인하고 주문", "Approve and send")}
        </Button>
        <Button size="sm" variant="outline" data-testid={`reject-order-${id}`} disabled={busy} onClick={() => void decline()}>{t("거절", "Decline")}</Button>
      </div>
      {failure && (
        <Alert role="alert" tone="warning" className="text-xs @3xl:col-span-3">
          {failure.message}
          {failure.final && <p className="mt-1">{t("다시 승인해도 거절될 수 있습니다. '거절'을 누르면 목록에서 정리됩니다.", "Approving again may be refused again. Press Decline to clear it.")}</p>}
        </Alert>
      )}
      <ConfirmDialog open={confirming} onOpenChange={setConfirming} title={t("실제 돈으로 주문합니다", "This order uses real money")}
        description={`${what} · ${formatAmount(multiplyDecimal(price, intent.quantity), currency, locale)}`}
        confirmLabel={t("승인하고 주문", "Approve and send")} onConfirm={approve} />
    </div>
  );
}
