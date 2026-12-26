"use client";

import { useCallback, useMemo, useState } from "react";

import { EquityDrawdownChart, type EquityLine } from "@/components/chart/EquityDrawdownChart";
import { useTrading } from "@/components/frame/trading";
import { ResourceView, SectionHeader, Select } from "@/components/ui";
import { useCopy, useI18n } from "@/design-system/i18n";
import { directionClass, formatAmount, shiftDecimal, signedPercent } from "@/lib/format";
import { fallText } from "@/lib/quant-text";
import { formatCounterfactualVerdict, formatDivergenceStory } from "@/lib/plain-receipt";
import { getScheduleCounterfactual } from "@/lib/receipt-api";
import type { CounterfactualReport, CounterfactualScenario } from "@/lib/receipt-schemas";
import { usePolledResource } from "@/lib/trading/resource";

/** "규칙대로였다면": the account as it was, against the rule left alone. */
export function RuleOnlyPanel({ scheduleId, onOpenReceipt }: { scheduleId: string; onOpenReceipt: (receiptId: string) => void }) {
  const { client } = useTrading();
  const t = useCopy();
  const [days, setDays] = useState(30);
  const [scenario, setScenario] = useState<CounterfactualScenario>("pure_strategy");
  const load = useCallback((signal: AbortSignal) => getScheduleCounterfactual(scheduleId, { windowDays: days, scenario, includeManualTrades: true, signal, fetchImpl: client.fetchImpl }), [client, days, scenario, scheduleId]);
  const { resource, refresh } = usePolledResource(load, 0);
  return (
    <section className="space-y-2">
      <SectionHeader title={t("규칙대로였다면", "Had the rule been left alone")} hint={t("승인하지 않았거나 멈췄거나 직접 낸 주문이 결과를 얼마나 바꿨는지 봅니다.", "What declining, pausing and your own orders changed.")}
        actions={<>
          <Select aria-label={t("비교 기간", "Window")} className="w-auto" value={days} onChange={({ target }) => setDays(Number(target.value))}>{[7, 30, 90].map((count) => <option key={count} value={count}>{t(`최근 ${count}일`, `Last ${count} days`)}</option>)}</Select>
          <Select aria-label={t("비교 기준", "Compared with")} className="w-auto" value={scenario} onChange={({ target }) => setScenario(target.value === "approve_all_only" ? "approve_all_only" : "pure_strategy")}>
            <option value="pure_strategy">{t("규칙이 낸 주문 전부", "Every order of the rule")}</option><option value="approve_all_only">{t("승인 요청만 모두 승인", "Only approve every request")}</option>
          </Select>
        </>} />
      <div className="rounded-lg border border-border bg-surface p-3">
        <ResourceView resource={resource} label={t("비교", "the comparison")} onRetry={() => void refresh()}>
          {(report) => <Comparison report={report} onOpenReceipt={onOpenReceipt} />}
        </ResourceView>
      </div>
    </section>
  );
}

function Comparison({ report, onOpenReceipt }: { report: CounterfactualReport; onOpenReceipt: (receiptId: string) => void }) {
  const t = useCopy();
  const { locale } = useI18n();
  const verdict = formatCounterfactualVerdict(report, locale);
  const lines = useMemo<[EquityLine, EquityLine]>(() => {
    const line = (id: string, label: string, curve: CounterfactualReport["actual_curve"], kind: EquityLine["kind"]): EquityLine =>
      ({ id, label, kind, points: [...new Map(curve.map(({ timestamp_utc, equity }) => [timestamp_utc.slice(0, 10), equity])).entries()].map(([date, value]) => ({ date, value })) });
    return [line("actual", t("실제", "Actual"), report.actual_curve, "strategy"), line("rule", t("규칙대로", "Rule alone"), report.counterfactual_curve, "benchmark")];
  }, [report, t]);
  const rows: [string, (metrics: CounterfactualReport["actual_metrics"]) => string][] = [
    [t("마지막 자산", "Final equity"), ({ final_equity }) => formatAmount(final_equity, report.currency, locale)],
    [t("수익률", "Return"), ({ return_pct }) => signedPercent(shiftDecimal(return_pct, -2))],
    [t("최대 낙폭", "Largest fall"), ({ max_drawdown_pct }) => fallText(shiftDecimal(max_drawdown_pct, -2), 2)],
    [t("체결", "Fills"), ({ total_fills }) => String(total_fills)],
    [t("비용", "Costs"), ({ total_fees }) => formatAmount(total_fees, report.currency, locale)],
  ];
  return (
    <div className="space-y-3">
      <div data-testid="rule-only-verdict"><p className="font-medium">{verdict.headline}</p><p className="text-sm text-muted-foreground">{verdict.subtext}</p></div>
      {!report.insufficient_data && <>
        <EquityDrawdownChart lines={lines} currency={report.currency} log={false} height={220} label={t(`${report.window_start_utc.slice(0, 10)}부터 실제와 규칙대로의 자산`, `Actual equity and the rule alone since ${report.window_start_utc.slice(0, 10)}`)} />
        <table className="sl-tabular w-full max-w-xl text-sm">
          <thead><tr className="border-b border-border text-xs text-muted-foreground"><th scope="col" className="sr-only">{t("항목", "Item")}</th><th scope="col" className="py-1 text-right font-normal">{t("실제", "Actual")}</th><th scope="col" className="py-1 text-right font-normal">{t("규칙대로", "Rule alone")}</th></tr></thead>
          <tbody>{rows.map(([label, read]) => <tr key={label} className="border-b border-border last:border-0"><th scope="row" className="py-1 text-left font-normal text-muted-foreground">{label}</th><td className="py-1 text-right">{read(report.actual_metrics)}</td><td className="py-1 text-right">{read(report.counterfactual_metrics)}</td></tr>)}</tbody>
        </table>
        <div>
          <h4 className="text-xs font-medium">{t("결과를 가른 순간", "What made the difference")}</h4>
          {report.divergences.length === 0 ? <p className="text-sm text-muted-foreground">{t("이 기간에는 규칙과 다르게 한 일이 없습니다.", "Nothing departed from the rule in this window.")}</p> : (
            <ul className="divide-y divide-border">
              {report.divergences.map((item, index) => {
                const story = formatDivergenceStory(item, report.currency, locale);
                const receipt = item.linked_receipt_id;
                return (
                  <li key={`${item.timestamp_utc}-${index}`} className="flex flex-wrap items-center gap-x-3 py-1.5 text-sm">
                    <span className="sl-tabular text-xs text-muted-foreground">{item.timestamp_utc.slice(5, 10)}</span><span className="min-w-0 flex-1">{story.title}</span>
                    <span className={`sl-tabular font-medium ${directionClass(item.estimated_pnl_impact)}`}>{story.impactText}</span>
                    {receipt && <button type="button" className="text-xs underline underline-offset-2" onClick={() => onOpenReceipt(receipt)}>{t("이유 보기", "Why")}</button>}
                  </li>
                );
              })}
            </ul>
          )}
        </div>
      </>}
      <p className="text-xs text-muted-foreground" data-testid="rule-only-note">{t("일봉 종가와 기본 수수료·세금·슬리피지로 다시 계산한 추정이라 실제 체결과 다를 수 있습니다.", "This is recalculated from daily closes with standard commission, tax and slippage, so real fills may differ.")}
        {report.ai_replay_fidelity === "partial_recorded" || report.ai_replay_fidelity === "deterministic_passthrough" ? ` ${t("AI 검토는 기록이 없는 날에는 통과한 것으로 봅니다.", "Days without a recorded AI review count as agreed.")}` : ""}</p>
    </div>
  );
}
