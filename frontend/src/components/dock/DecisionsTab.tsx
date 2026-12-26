"use client";

import { useCallback } from "react";

import { byText, SymbolCell, TimeCell } from "@/components/dock/cells";
import { DataTable, EmptyState, ResourceView, StateBadge, type DataColumn, type StateTone } from "@/components/ui";
import { useCopy, useI18n } from "@/design-system/i18n";
import { formatOutcomeLabel, formatReceiptHeadline } from "@/lib/plain-receipt";
import { listReceipts } from "@/lib/receipt-api";
import type { DecisionReceiptView, OutcomeGroup } from "@/lib/receipt-schemas";
import { symbolKey } from "@/lib/symbols";
import { usePolledResource } from "@/lib/trading/resource";

const TONE: Record<ReturnType<typeof formatOutcomeLabel>["variant"], StateTone> = {
  success: "ok", info: "waiting", neutral: "off", warning: "waiting", error: "problem",
};

interface DecisionsTabProps {
  group: OutcomeGroup;
  /** Only this strategy. All of them without it. */
  workflowId?: string;
  onOpen: (view: DecisionReceiptView) => void;
}

export function DecisionsTab({ group, workflowId, onOpen }: DecisionsTabProps) {
  const { locale } = useI18n();
  const t = useCopy();
  const load = useCallback((signal: AbortSignal) => listReceipts({ outcomeGroup: group, workflowId, limit: 100, signal }), [group, workflowId]);
  const { resource, refresh } = usePolledResource(load, 60_000);

  const columns: DataColumn<DecisionReceiptView>[] = [
    { id: "time", header: t("시각", "Time"), cell: ({ receipt }) => <TimeCell iso={receipt.last_observed_at_utc} />, compare: byText(({ receipt }) => receipt.last_observed_at_utc) },
    { id: "symbol", title: true, header: t("종목", "Symbol"), cell: ({ receipt }) => receipt.symbol ? <SymbolCell symbol={receipt.symbol} /> : "—", compare: byText(({ receipt }) => receipt.symbol ? symbolKey(receipt.symbol) : "") },
    { id: "outcome", header: t("결과", "Outcome"), cell: ({ receipt }) => {
      const { label, variant } = formatOutcomeLabel(receipt.outcome, locale, receipt.primary_reason_code);
      return <StateBadge tone={TONE[variant]}>{label}</StateBadge>;
    }, compare: byText(({ receipt }) => receipt.outcome) },
    { id: "reason", header: t("이유", "Reason"), grow: true, cell: ({ receipt, evidence }) => {
      const headline = formatReceiptHeadline(receipt, evidence, locale);
      return <span title={headline}>{headline}</span>;
    } },
    { id: "repeat", header: t("연속", "Repeats"), align: "end", cell: ({ receipt }) => receipt.repeat_count > 1 ? t(`${receipt.repeat_count}회`, `${receipt.repeat_count}x`) : "—", compare: (a, b) => a.receipt.repeat_count - b.receipt.repeat_count },
  ];
  return (
    <ResourceView resource={resource} label={t("판단 기록", "decisions")} onRetry={() => void refresh()}>
      {(rows) => (
        <DataTable label={t("판단 기록", "Decisions")} rows={rows} columns={columns} rowKey={({ receipt }) => receipt.receipt_id} onRowOpen={onOpen}
          empty={<EmptyState title={t("이 조건의 기록이 없습니다", "Nothing recorded for this filter")}
            detail={t("전략이 사거나 사지 않은 이유가 실행될 때마다 여기에 남습니다.", "Every strategy run records why it traded or did not.")} />} />
      )}
    </ResourceView>
  );
}
