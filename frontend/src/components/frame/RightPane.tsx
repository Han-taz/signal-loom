"use client";

import { X } from "lucide-react";
import { useEffect, useState, type ReactNode } from "react";

import { AgentPane } from "@/components/agent/AgentPane";
import { useAlerts } from "@/components/agent/use-alerts";
import { ErrorBoundary } from "@/components/ErrorBoundary";
import { TabStrip } from "@/components/frame/TabStrip";
import { useTrading } from "@/components/frame/trading";
import { PANE_TABS, useWorkbench, type PaneTab } from "@/components/frame/workbench";
import { OrderTicket } from "@/components/ticket/OrderTicket";
import { Button } from "@/components/ui";
import { WatchPane } from "@/components/watch/WatchPane";
import { useCopy } from "@/design-system/i18n";

/** 주문, 관심, AI. Panels stay mounted, so a half-typed order or question survives a tab change. */
export function RightPane() {
  const { pane, showPane, closePane } = useWorkbench();
  const { client } = useTrading();
  const alerts = useAlerts(client);
  const t = useCopy();
  const labels: Record<PaneTab, string> = { order: t("주문", "Order"), watch: t("관심", "Watch"), ai: "AI" };
  // The assistant calls the server as soon as it mounts, so it waits for its first visit.
  const [aiUsed, setAiUsed] = useState(false);
  useEffect(() => { if (pane.open && pane.tab === "ai") setAiUsed(true); }, [pane.open, pane.tab]);

  const panel = (id: PaneTab, content: ReactNode) => (
    <div key={id} role="tabpanel" id={`pane-panel-${id}`} aria-labelledby={`pane-tab-${id}`} hidden={pane.tab !== id} className="min-h-0 flex-1">
      <ErrorBoundary>{content}</ErrorBoundary>
    </div>
  );
  return (
    <aside className="sl-pane" hidden={!pane.open} aria-label={t("주문, 관심, AI", "Order, watchlist, AI")} data-testid="right-pane">
      <div className="sl-panel-head justify-between">
        <TabStrip idPrefix="pane" label={t("오른쪽 패널", "Side panel")} tabs={PANE_TABS.map((id) => ({ id, label: labels[id], count: id === "ai" ? alerts.fired.length || undefined : undefined }))} active={pane.tab} onSelect={showPane} />
        <Button size="sm" variant="ghost" className="w-7 px-0" aria-label={t("오른쪽 패널 닫기 (⌘.)", "Close side panel (⌘.)")} onClick={closePane}>
          <X size={15} aria-hidden />
        </Button>
      </div>
      {panel("order", <OrderTicket />)}
      {panel("watch", <WatchPane active={pane.open && pane.tab === "watch"} />)}
      {panel("ai", aiUsed ? <AgentPane alerts={alerts} /> : null)}
    </aside>
  );
}
