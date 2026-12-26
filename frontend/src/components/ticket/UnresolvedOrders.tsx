"use client";

import { TriangleAlert } from "lucide-react";
import { useState } from "react";

import { useTrading } from "@/components/frame/trading";
import { ResolveOrderDialog } from "@/components/ResolveOrderDialog";
import { Button } from "@/components/ui";
import { useCopy, useI18n } from "@/design-system/i18n";
import { needsOperator } from "@/lib/order-status";
import { describeFailure } from "@/lib/plain-error";
import type { OrderRecord } from "@/lib/schemas";
import { symbolCode } from "@/lib/symbols";
import type { PendingAttempt } from "@/lib/trading/order-desk";

/**
 * Orders sent from this browser that nobody has confirmed. Asking again reuses the same key, so
 * it returns the first result and cannot place a second order.
 */
export function UnresolvedOrders() {
  const { attempts, client, orders, refreshBook, retryAttempt, dismissAttempt, safety } = useTrading();
  const { locale, messages } = useI18n();
  const t = useCopy();
  const [busy, setBusy] = useState<string | null>(null);
  const [failure, setFailure] = useState<string | null>(null);
  const [resolving, setResolving] = useState<OrderRecord | null>(null);
  const dialog = resolving && (
    <ResolveOrderDialog key={resolving.idempotency_key} order={resolving} client={client} onClose={() => setResolving(null)} onResolved={refreshBook} />
  );
  const open = attempts.filter(({ state, signature }) => state === "unresolved" || busy === signature);
  // The dialog outlives the row, because it still has to say that the broker had the order.
  if (open.length === 0) return dialog;

  async function act(attempt: PendingAttempt, action: () => Promise<unknown>) {
    setBusy(attempt.signature);
    setFailure(null);
    try {
      await action();
    } catch (error) {
      setFailure(describeFailure(error));
    } finally {
      setBusy(null);
    }
  }

  return (
    <section aria-label={t("접수를 확인하지 못한 주문", "Unconfirmed orders")} data-testid="unresolved-orders"
      className="space-y-2 rounded-md border border-warning-border bg-warning-surface p-2.5 text-xs">
      <p className="flex items-center gap-1.5 font-semibold text-warning-text">
        <TriangleAlert size={14} aria-hidden />{t("접수를 확인하지 못한 주문", "Order not confirmed")}
      </p>
      {open.map((attempt) => {
        const { intent } = attempt;
        const record = orders.kind === "ready" ? orders.data.find(({ run_id }) => run_id === intent.run_id) : undefined;
        const absent = orders.kind === "ready" && orders.loadedAt > attempt.sentAt && !record;
        const working = busy === attempt.signature;
        return (
          <div key={attempt.signature} className="space-y-1.5">
            <p className="sl-tabular text-foreground">
              {symbolCode(intent.symbol, locale)} {messages.orderSide[intent.side]} {intent.quantity}{t("주", " sh")} ·{" "}
              {new Date(attempt.sentAt).toLocaleTimeString(locale, { hour: "2-digit", minute: "2-digit", second: "2-digit" })}
            </p>
            <p className="text-foreground">
              {absent
                ? t("서버 기록에 이 주문이 없습니다. 다시 보내도 두 번 주문되지 않습니다.", "The server has no record of it. Sending it again cannot order twice.")
                : t("증권사가 받았는지 아직 알 수 없습니다. 체결 동기화로 확인하세요. 다시 보내도 같은 주문 번호라 두 번 주문되지 않습니다.",
                    "The broker may have it. Sync first. Sending it again uses the same key, so it cannot order twice.")}
            </p>
            <div className="flex flex-wrap gap-1.5">
              <Button type="button" size="sm" variant="outline" disabled={working}
                onClick={() => void act(attempt, async () => { await client.reconcileOrders(); await refreshBook(); })}>
                {t("체결 동기화", "Sync")}
              </Button>
              <Button type="button" size="sm" variant="outline" disabled={working || safety.blocked}
                onClick={() => void act(attempt, () => retryAttempt(attempt))}>{t("같은 주문 다시 보내기", "Send again")}</Button>
              {record && needsOperator(record) && (
                <Button type="button" size="sm" variant="outline" disabled={working} onClick={() => setResolving(record)}>{t("접수 여부 정리", "Resolve")}</Button>
              )}
              {absent && (
                <Button type="button" size="sm" variant="ghost" disabled={working} onClick={() => dismissAttempt(attempt)}>
                  {t("보내지 않기", "Discard")}
                </Button>
              )}
            </div>
          </div>
        );
      })}
      {failure && <p role="alert" className="text-warning-text">{failure}</p>}
      {dialog}
    </section>
  );
}
