"use client";

import { useState } from "react";

import { byText, SymbolCell, TimeCell } from "@/components/dock/cells";
import { DecisionReceiptDrawer } from "@/components/receipts/DecisionReceiptDrawer";
import { decisionsToday, type Decision } from "@/components/today/strategy-rows";
import { Button, DataTable, EmptyState, ResourceView, SectionHeader, type DataColumn } from "@/components/ui";
import { useCopy, useI18n } from "@/design-system/i18n";
import { formatOutcomeLabel, formatReceiptHeadline } from "@/lib/plain-receipt";
import type { OrderRecord } from "@/lib/schemas";
import { symbolKey } from "@/lib/symbols";
import type { Resource } from "@/lib/trading/resource";
import type { StrategySchedule } from "@/lib/workflow-schemas";

const PREVIEW = 8;

interface TodayDecisionsProps {
  decisions: Resource<Decision[]>;
  /** Null while unknown. */
  orders: readonly OrderRecord[] | null;
  schedules: readonly StrategySchedule[];
  onRetry: () => Promise<void>;
}

/** 오늘의 판단. Leads with why nothing was bought, then lists the newest decisions. */
export function TodayDecisions({ decisions, orders, schedules, onRetry }: TodayDecisionsProps) {
  const { locale } = useI18n();
  const t = useCopy();
  const [all, setAll] = useState(false);
  const [open, setOpen] = useState<Decision | null>(null);
  const strategyName = (id: string | null) => id === null ? t("직접 주문", "Manual") : schedules.find(({ schedule_id }) => schedule_id === id)?.name ?? t("지워진 전략", "Deleted strategy");

  const columns: DataColumn<Decision>[] = [
    { id: "time", header: t("시각", "Time"), cell: ({ view: { receipt } }) => <TimeCell iso={receipt.last_observed_at_utc} />, compare: byText(({ view }) => view.receipt.last_observed_at_utc) },
    { id: "strategy", title: true, header: t("전략", "Strategy"), cell: ({ scheduleId }) => <span className="block max-w-48 truncate" title={strategyName(scheduleId)}>{strategyName(scheduleId)}</span>, compare: byText(({ scheduleId }) => strategyName(scheduleId)) },
    { id: "symbol", header: t("종목", "Symbol"), cell: ({ view: { receipt } }) => receipt.symbol ? <SymbolCell symbol={receipt.symbol} /> : "—", compare: byText(({ view: { receipt } }) => receipt.symbol ? symbolKey(receipt.symbol) : "") },
    { id: "outcome", header: t("결과", "Outcome"), cell: ({ view: { receipt }, mismatch }) => mismatch ? <span className="text-warning-text">{mismatch === "unconfirmed" ? t("접수 확인 안 됨", "Not confirmed") : t("주문 안 나감", "Not sent")}</span> : formatOutcomeLabel(receipt.outcome, locale, receipt.primary_reason_code).label, compare: byText(({ view }) => view.receipt.outcome) },
    { id: "reason", header: t("이유", "Reason"), grow: true, cell: ({ view: { receipt, evidence }, mismatch }) => {
      const headline = mismatch === "unconfirmed" ? t("주문을 보냈지만 증권사 답을 받지 못했습니다", "The order was sent, but the broker did not answer")
        : mismatch === "not_sent" ? t("조건은 맞았지만 서버가 주문을 막았습니다. 이유는 위 전략 표에 있습니다", "The rule matched, but the server blocked the order. The strategy table above says why") : formatReceiptHeadline(receipt, evidence, locale);
      return <span title={headline}>{headline}</span>;
    } },
  ];

  return (
    <section aria-label={t("오늘의 판단", "Decisions today")} className="rounded-lg border border-border bg-surface">
      <div className="border-b border-border px-3 py-0.5">
        <SectionHeader title={t("오늘의 판단", "Decisions today")} />
      </div>
      <ResourceView resource={decisions} label={t("판단 기록", "decisions")} onRetry={() => void onRetry()}>
        {(every) => {
          const { decisions: today, bought, reasons } = decisionsToday(every, orders, new Date());
          return (
            <>
              {today.length > 0 && (
                <p className="border-b border-border px-3 py-2 text-sm" data-testid="decision-summary">
                  <span className="font-medium">{bought === null ? t("오늘 주문을 확인하지 못했습니다.", "Today's orders are unknown.") : bought > 0 ? t(`오늘 증권사가 받은 매수 주문 ${bought}건.`, `${bought} buy orders with the broker today.`) : t("오늘 나간 매수 주문이 없습니다.", "No buy order went out today.")}</span>
                  {reasons.length > 0 && <> {t("사지 않은 이유:", "Why not:")}{" "}
                    {reasons.map(({ outcome, reason, strategies }) => t(`${formatOutcomeLabel(outcome, "ko", reason).label} ${strategies}개 전략`, `${formatOutcomeLabel(outcome, "en", reason).label} (${strategies})`)).join(", ")}</>}
                </p>
              )}
              <div className="overflow-x-auto">
                <DataTable label={t("오늘의 판단", "Decisions today")} rows={all ? today : today.slice(0, PREVIEW)} columns={columns} rowKey={({ view }) => view.receipt.receipt_id} onRowOpen={setOpen}
                  empty={<EmptyState title={t("오늘은 아직 판단이 없습니다", "No decisions yet today")}
                    detail={t("전략이 실행될 때마다 사거나 사지 않은 이유가 남습니다. 지난 기록은 아래 판단 기록에 있습니다.", "Every run records why it traded or not. Older records are in the Decisions tab below.")} />} />
              </div>
              {today.length > PREVIEW && (
                <div className="px-2 py-1"><Button size="sm" variant="ghost" onClick={() => setAll(!all)}>{all ? t("접기", "Show less") : t(`${today.length}건 모두 보기`, `Show all ${today.length}`)}</Button></div>
              )}
            </>
          );
        }}
      </ResourceView>
      <DecisionReceiptDrawer isOpen={open !== null} onOpenChange={(next) => { if (!next) setOpen(null); }}
        selectedReceiptId={open?.view.receipt.receipt_id} title={strategyName(open?.scheduleId ?? null)} locale={locale} />
    </section>
  );
}
