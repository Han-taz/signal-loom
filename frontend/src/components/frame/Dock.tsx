"use client";

import { ChevronDown, ChevronUp, RefreshCw, X } from "lucide-react";
import { useState } from "react";

import { DecisionsTab } from "@/components/dock/DecisionsTab";
import { OrdersTab } from "@/components/dock/OrdersTab";
import { PositionsTab } from "@/components/dock/PositionsTab";
import { ErrorBoundary } from "@/components/ErrorBoundary";
import { TabStrip } from "@/components/frame/TabStrip";
import { useTrading } from "@/components/frame/trading";
import { DOCK_TABS, useWorkbench, type DockTab } from "@/components/frame/workbench";
import { DecisionReceiptDrawer } from "@/components/receipts/DecisionReceiptDrawer";
import { Button } from "@/components/ui";
import { useCopy, useI18n } from "@/design-system/i18n";
import { decimalSign } from "@/lib/format";
import { describeFailure } from "@/lib/plain-error";
import type { OutcomeGroup } from "@/lib/receipt-schemas";
import type { ReconciliationSummary } from "@/lib/schemas";
import { symbolCode } from "@/lib/symbols";
import { resourceData } from "@/lib/trading/resource";

interface ReceiptTarget { orderKey?: string; receiptId?: string; title: string }

export function Dock() {
  const { client, account, orders, refreshBook } = useTrading();
  const { dock, phone, showDock, toggleDock, closeDock } = useWorkbench();
  const { locale } = useI18n();
  const t = useCopy();
  const [group, setGroup] = useState<OutcomeGroup>("all");
  const [receipt, setReceipt] = useState<ReceiptTarget | null>(null);
  const [sync, setSync] = useState<{ kind: "idle" | "running" } | { kind: "done"; text: string } | { kind: "failed"; text: string }>({ kind: "idle" });

  const orderRows = resourceData(orders);
  const labels: Record<DockTab, string> = {
    positions: t("보유", "Positions"), orders: t("주문", "Orders"), fills: t("체결", "Fills"), decisions: t("판단 기록", "Decisions"),
  };
  const counts: Partial<Record<DockTab, number>> = {
    positions: resourceData(account)?.positions.length,
    orders: orderRows?.length,
    fills: orderRows?.filter(({ filled_qty }) => decimalSign(filled_qty) > 0).length,
  };
  const groups: Record<OutcomeGroup, string> = {
    all: t("전체", "All"), trade: t("매매", "Trades"), non_trade: t("안 산 이유", "Why not"), intervention: t("내 개입", "Mine"),
  };

  async function reconcile() {
    if (sync.kind === "running") return;
    setSync({ kind: "running" });
    try {
      const summary = await client.reconcileOrders();
      setSync({ kind: "done", text: describeSync(summary, locale === "ko") });
      await refreshBook();
    } catch (error) {
      setSync({ kind: "failed", text: t("동기화하지 못했습니다", "Sync failed") + `: ${describeFailure(error)}` });
    }
  }

  const showsOrders = dock.tab === "orders" || dock.tab === "fills";
  return (
    <section className="sl-dock" aria-label={t("계좌와 기록", "Account and records")} data-testid="dock">
      <div className="sl-panel-head gap-2">
        <TabStrip idPrefix="dock" label={t("계좌와 기록", "Account and records")} tabs={DOCK_TABS.map((id) => ({ id, label: labels[id], count: counts[id] }))}
          active={dock.open ? dock.tab : null} onSelect={(tab) => showDock(tab)} />
        <div className="ml-auto flex min-w-0 shrink-0 items-center gap-2 max-[759px]:gap-0">
          {dock.open && showsOrders && (
            <>
              {(sync.kind === "done" || sync.kind === "failed") && (
                <p role="status" title={sync.text} className={`max-w-96 truncate text-xs max-[759px]:hidden ${sync.kind === "failed" ? "text-warning-text" : "text-muted-foreground"}`}>{sync.text}</p>
              )}
              <Button size="sm" variant="ghost" disabled={sync.kind === "running"} data-testid="reconcile-orders-btn" onClick={() => void reconcile()}>
                <RefreshCw size={13} aria-hidden className={sync.kind === "running" ? "animate-spin" : ""} />
                {sync.kind === "running" ? t("동기화 중", "Syncing") : t("체결 동기화", "Sync fills")}
              </Button>
            </>
          )}
          {dock.open && dock.tab === "decisions" && (
            <label className="flex items-center gap-1.5 text-xs text-muted-foreground">
              <span className="max-[759px]:sr-only">{t("보기", "Show")}</span>
              <select value={group} onChange={(event) => {
                const next = event.target.value;
                if (next === "all" || next === "trade" || next === "non_trade" || next === "intervention") setGroup(next);
              }} className="h-6 rounded-sm border border-border bg-surface px-1.5 text-xs text-foreground">
                {(["all", "trade", "non_trade", "intervention"] as const).map((id) => <option key={id} value={id}>{groups[id]}</option>)}
              </select>
            </label>
          )}
          <Button size="sm" variant="ghost" className="w-7 px-0" aria-expanded={dock.open}
            aria-label={dock.open ? t("아래 패널 닫기 (⌘J)", "Close bottom panel (⌘J)") : t("아래 패널 열기 (⌘J)", "Open bottom panel (⌘J)")}
            onClick={phone ? closeDock : toggleDock}>
            {phone ? <X size={16} aria-hidden /> : dock.open ? <ChevronDown size={16} aria-hidden /> : <ChevronUp size={16} aria-hidden />}
          </Button>
        </div>
      </div>
      {dock.open && (
        <div role="tabpanel" id={`dock-panel-${dock.tab}`} aria-labelledby={`dock-tab-${dock.tab}`} className="min-h-0 flex-1 overflow-auto">
          <ErrorBoundary resetKey={dock.tab}>
            {phone && showsOrders && (sync.kind === "done" || sync.kind === "failed") && <p role="status" className="px-3 py-2 text-xs">{sync.text}</p>}
            {dock.tab === "positions" && <PositionsTab />}
            {showsOrders && <OrdersTab key={dock.tab} fillsOnly={dock.tab === "fills"} onOpenReceipt={(order) =>
              setReceipt({ orderKey: order.idempotency_key, title: symbolCode(order.symbol, locale) })} />}
            {dock.tab === "decisions" && <DecisionsTab key={group} group={group} onOpen={({ receipt: row }) =>
              setReceipt({ receiptId: row.receipt_id, title: row.symbol ? symbolCode(row.symbol, locale) : t("판단 기록", "Decision") })} />}
          </ErrorBoundary>
        </div>
      )}
      <DecisionReceiptDrawer isOpen={receipt !== null} onOpenChange={(open) => { if (!open) setReceipt(null); }}
        orderKey={receipt?.orderKey} selectedReceiptId={receipt?.receiptId} title={receipt?.title} locale={locale} />
    </section>
  );
}

function describeSync(summary: ReconciliationSummary, ko: boolean): string {
  const { checked, updated, filled, partially_filled: partial, cancelled, rejected } = summary;
  if (checked === 0) return ko ? "동기화했습니다. 확인할 미체결 주문이 없습니다." : "Synced. No open orders to check.";
  if (updated === 0) return ko ? `미체결 주문 ${checked}건을 확인했고 바뀐 것이 없습니다.` : `Checked ${checked} open orders. Nothing changed.`;
  return ko
    ? `${checked}건 확인, ${updated}건 변경 (체결 ${filled}, 부분 체결 ${partial}, 취소 ${cancelled}, 거절 ${rejected})`
    : `${checked} checked, ${updated} updated (${filled} filled, ${partial} partial, ${cancelled} cancelled, ${rejected} rejected)`;
}
