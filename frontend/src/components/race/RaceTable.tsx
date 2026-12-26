"use client";

import Link from "next/link";

import { byDecimal } from "@/components/dock/cells";
import { Button, DataTable, EmptyState, StateBadge, type DataColumn } from "@/components/ui";
import { useCopy } from "@/design-system/i18n";
import { directionClass, signedPercent } from "@/lib/format";
import { fallText } from "@/lib/quant-text";
import type { ShadowEntryView } from "@/lib/shadow-schemas";

/** Set by the server (`shadow/models.py`). */
export const MAX_RACERS = 5;

interface RaceTableProps {
  entries: readonly ShadowEntryView[];
  benchmark: ShadowEntryView | null;
  busy: boolean;
  onReview: (entry: ShadowEntryView) => void;
  onRestart: (entry: ShadowEntryView) => void;
  onLeave: (entry: ShadowEntryView) => void;
}

/** An edited strategy is no longer the one that was observed, so it cannot be promoted. */
export const isEdited = ({ version_intact, status }: ShadowEntryView): boolean => !version_intact || status === "invalidated_edited";
export const canPromote = (entry: ShadowEntryView): boolean => entry.graduation.eligible && !isEdited(entry) && entry.status !== "promoted";

export function RaceTable({ entries, benchmark, busy, onReview, onRestart, onLeave }: RaceTableProps) {
  const t = useCopy();
  const columns: DataColumn<ShadowEntryView>[] = [
    { id: "name", title: true, header: t("전략", "Strategy"), grow: true, cell: (entry) => entry.is_benchmark ? <span className="text-muted-foreground">{t("그냥 보유 (비교 기준)", "Holding (baseline)")}</span>
      : <Link href={`/strategies/${encodeURIComponent(entry.workflow_id)}`} className="font-medium hover:underline" title={entry.workflow_name}>{entry.workflow_name}</Link> },
    { id: "return", header: t("비용 뺀 수익", "Return after costs"), align: "end", cell: ({ net_return_pct }) => <span className={`font-medium ${directionClass(net_return_pct)}`}>{signedPercent(net_return_pct)}</span>, compare: byDecimal(({ net_return_pct }) => net_return_pct) },
    { id: "alpha", header: t("보유보다", "Against holding"), align: "end", cell: ({ benchmark_alpha_pct: alpha, is_benchmark }) => is_benchmark || alpha === null ? "—" : <span className={directionClass(alpha)}>{signedPercent(alpha)}</span>, compare: byDecimal(({ benchmark_alpha_pct }) => benchmark_alpha_pct) },
    { id: "fall", header: t("최대 낙폭", "Largest fall"), align: "end", cell: ({ max_drawdown_pct }) => fallText(max_drawdown_pct, 2), compare: byDecimal(({ max_drawdown_pct }) => max_drawdown_pct) },
    { id: "trades", header: t("이긴 거래 / 끝난 거래", "Won / closed"), align: "end", cell: ({ winning_trades, closed_trades, is_benchmark }) => is_benchmark ? "—" : `${winning_trades} / ${closed_trades}`, compare: (a, b) => a.closed_trades - b.closed_trades },
    { id: "progress", header: t("관찰한 거래일", "Days observed"), cell: ({ trading_days_observed: days, graduation, is_benchmark }) => is_benchmark ? "—" : (
      <span className="inline-flex items-center gap-2"><progress className="sl-progress w-20" max={graduation.min_trading_days} value={Math.min(days, graduation.min_trading_days)} aria-label={t("운용으로 넘기기까지 관찰한 거래일", "Days observed towards promotion")} />{days}/{graduation.min_trading_days}</span>
    ), compare: (a, b) => a.trading_days_observed - b.trading_days_observed },
    { id: "state", header: t("상태", "State"), cell: (entry) => entry.is_benchmark ? "" : isEdited(entry) ? <StateBadge tone="problem" title={t("참가한 뒤 규칙이 바뀌어 이 기록으로는 운용으로 넘길 수 없습니다", "The rule changed after joining, so this record cannot be promoted")}>{t("규칙이 바뀜", "Rule changed")}</StateBadge>
      : entry.status === "promoted" ? <StateBadge tone="ok">{t("운용으로 넘김", "Promoted")}</StateBadge>
        : entry.graduation.eligible ? <StateBadge tone="ok">{t("운용 가능", "Can be promoted")}</StateBadge>
          : <StateBadge tone="running">{t(`조건 ${entry.graduation.required_passed_count}/${entry.graduation.required_total_count}`, `${entry.graduation.required_passed_count}/${entry.graduation.required_total_count} met`)}</StateBadge> },
    { id: "actions", header: t("할 일", "Actions"), actions: true, cell: (entry) => entry.is_benchmark ? null : (
      <span className="inline-flex gap-1.5">
        {isEdited(entry) && <Button size="sm" variant="outline" disabled={busy} onClick={() => onRestart(entry)}>{t("0일부터 다시", "Restart")}</Button>}
        <Button size="sm" variant="outline" disabled={isEdited(entry) || entry.status === "promoted"} onClick={() => onReview(entry)}>{canPromote(entry) ? t("운용으로 넘기기", "Review promotion") : t("조건 보기", "See conditions")}</Button>
        <Button size="sm" variant="ghost" disabled={busy} onClick={() => onLeave(entry)}>{t("빼기", "Remove")}</Button>
      </span>
    ) },
  ];
  return (
    <div className="overflow-x-auto rounded-lg border border-border bg-surface">
      <DataTable label={t("경주 순위", "Race standings")} rows={benchmark ? [...entries, benchmark] : entries} columns={columns} rowKey={({ entry_id }) => entry_id}
        empty={<EmptyState title={t("참가한 전략이 없습니다", "No strategy has joined")} detail={t("위에서 저장한 전략을 참가시키세요.", "Add a saved strategy above.")} />} />
    </div>
  );
}
