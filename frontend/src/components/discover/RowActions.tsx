"use client";

import Link from "next/link";

import { newStrategyHref } from "@/components/discover/strategy-link";
import { useWorkbench, type TicketRequest } from "@/components/frame/workbench";
import { Button } from "@/components/ui";
import { useCopy } from "@/design-system/i18n";

interface RowActionsProps {
  /** Opens in the one order ticket. Nothing is sent from here. */
  ticket: TicketRequest;
  technique?: string;
  /** Adds the chart button, for places where the symbol itself is not a chart link. */
  chart?: boolean;
}

/** Where any found symbol can go next: chart, order ticket or a new strategy. */
export function RowActions({ ticket, technique, chart }: RowActionsProps) {
  const { openTicket, openChart } = useWorkbench();
  const t = useCopy();
  const { ticker } = ticket.symbol;
  return (
    <span className="inline-flex gap-1">
      {chart && <Button size="sm" variant="outline" aria-label={t(`${ticker} 차트`, `${ticker} chart`)} onClick={() => openChart(ticket.symbol)}>{t("차트", "Chart")}</Button>}
      <Button size="sm" variant="outline" aria-label={t(`${ticker} 주문서`, `${ticker} ticket`)} onClick={() => openTicket(ticket)}>{t("주문서", "Ticket")}</Button>
      <Button asChild size="sm" variant="outline"><Link href={newStrategyHref(ticket.symbol, technique)} aria-label={t(`${ticker} 새 전략`, `${ticker} new strategy`)}>{t("새 전략", "Strategy")}</Link></Button>
    </span>
  );
}
