"use client";

import { useCallback, useMemo } from "react";

import { useTrading } from "@/components/frame/trading";
import { ResourceView, SectionHeader, StateBadge } from "@/components/ui";
import { useCopy } from "@/design-system/i18n";
import { ApiRequestError } from "@/lib/api";
import { compareDecimal, directionClass, shiftDecimal, signedPercent } from "@/lib/format";
import { fallText } from "@/lib/quant-text";
import { getQuantJob, getVerdict } from "@/lib/quant";
import { getScheduleCounterfactual } from "@/lib/receipt-api";
import { expectedReturn, MIN_TRACKED_SESSIONS, standing } from "@/lib/tracking";
import { staleReason } from "@/lib/stale-verdict";
import { usePolledResource } from "@/lib/trading/resource";

/** Is it behaving as it did in its test? Compared over the same number of days, never as a yearly rate. */
export function TrackingPanel({ workflowId, scheduleId }: { workflowId: string; scheduleId: string }) {
  const { client } = useTrading();
  const t = useCopy();
  const load = useCallback(async (signal: AbortSignal) => {
    const [view, report] = await Promise.all([
      getVerdict(client, workflowId, signal),
      getScheduleCounterfactual(scheduleId, { windowDays: 365, includeManualTrades: false, signal, fetchImpl: client.fetchImpl }),
    ]);
    const verdict = view.status === "current" ? view.verdict : null;
    if (!verdict) return { report, verdict: null, stale: view.status === "stale" ? staleReason(view.revision, view.verdict?.revision, t) : null, curve: null };
    try {
      const { result } = await getQuantJob(client, verdict.job_id, signal);
      return { report, verdict, stale: null, curve: result?.kind === "validation" ? result.curve.strategy : null };
    } catch (error) {
      if (error instanceof ApiRequestError && error.status === 404) return { report, verdict, stale: null, curve: null };
      throw error;
    }
  }, [client, scheduleId, t, workflowId]);
  const { resource, refresh } = usePolledResource(load, 0);
  return (
    <section className="space-y-2">
      <SectionHeader title={t("예상과 실제", "Expected and actual")} hint={t("시험에서 보인 모습대로 움직이고 있는지 봅니다.", "Whether it behaves as it did in its test.")} />
      <div className="rounded-lg border border-border bg-surface p-3">
        <ResourceView resource={resource} label={t("예상과 실제", "expected and actual")} onRetry={() => void refresh()}>
          {(data) => <Tracking {...data} />}
        </ResourceView>
      </div>
    </section>
  );
}

type TrackingData = {
  report: Awaited<ReturnType<typeof getScheduleCounterfactual>>;
  verdict: Awaited<ReturnType<typeof getVerdict>>["verdict"];
  /** Why the stored test no longer counts, or null. */
  stale: string | null;
  curve: readonly string[] | null;
};

function Tracking({ report, verdict, stale, curve }: TrackingData) {
  const t = useCopy();
  const sessions = Math.max(0, report.actual_curve.length - 1);
  const expected = useMemo(() => curve ? expectedReturn(curve, sessions) : null, [curve, sessions]);
  if (!verdict) {
    return <p className="text-sm">{stale ? `${stale} ${t("그래서 비교할 예상 범위가 없습니다. 검증 탭에서 다시 검증하세요.", "So there is no expected range. Test it again in the Test tab.")}` : t("검증한 적이 없어 비교할 예상이 없습니다. 검증 탭에서 먼저 검증하세요.", "It was never tested, so there is nothing to expect. Test it first in the Test tab.")}</p>;
  }
  if (report.insufficient_data || sessions < 1) {
    return <p className="text-sm">{t(`아직 비교할 거래일이 없습니다. 시작한 뒤 쌓인 일봉이 ${report.bar_count}개이고 2개부터 계산합니다. 판단은 ${MIN_TRACKED_SESSIONS}거래일부터 합니다.`, `No days to compare yet: ${report.bar_count} daily bars since it started, and it takes 2. A judgement needs ${MIN_TRACKED_SESSIONS} sessions.`)}</p>;
  }
  if (!expected) return <p className="text-sm">{curve ? t("시험 기간이 짧아 이만큼의 날에 대한 예상 범위를 낼 수 없습니다.", "The test is too short to give a range for this many days.") : t("시험 곡선이 지워져 예상 범위를 낼 수 없습니다. 다시 검증하면 나옵니다.", "The test curves were deleted, so there is no range. Test it again.")}</p>;

  const actual = shiftDecimal(report.actual_metrics.return_pct, -2);
  const state = standing(actual, expected, sessions);
  const fall = shiftDecimal(report.actual_metrics.max_drawdown_pct, -2);
  const worst = verdict.summary.expected_max_drawdown.high;
  const deep = worst !== null && compareDecimal(fall, worst) > 0;
  const edges = [expected.low, expected.high, actual].map(Number);
  const low = Math.min(...edges);
  const span = Math.max(...edges) - low || 1;
  const at = (raw: string) => 4 + ((Number(raw) - low) / span) * 92;
  const reading = {
    too_early: [t("아직 이름", "Too early"), t(`${sessions}거래일이라 어떤 결과든 나올 수 있습니다. ${MIN_TRACKED_SESSIONS}거래일부터 판단합니다.`, `After ${sessions} sessions almost any result is normal. It is judged from ${MIN_TRACKED_SESSIONS}.`)],
    within: [t("예상 범위 안", "Within range"), t("시험에서 보인 모습과 다르지 않습니다.", "Nothing here differs from the test.")],
    below: [t("예상보다 나쁨", "Worse than expected"), t("시험에서는 100번 중 5번도 나오지 않던 나쁜 결과입니다. 체결 가격과 거절된 주문을 확인하고, 이어지면 멈추고 다시 검증하세요.", "Fewer than 5 in 100 stretches of the test were this bad. Check fill prices and refused orders. If it goes on, pause and test again.")],
    above: [t("예상보다 좋음", "Better than expected"), t("시험보다 좋지만 운일 수 있습니다. 이것을 보고 금액을 늘리지 마세요.", "Better than the test, which may be luck. Do not raise the size because of it.")],
  }[state];
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1">
        <StateBadge tone={state === "below" || deep ? "problem" : state === "within" ? "ok" : "waiting"}>{reading[0]}</StateBadge>
        <p className="text-sm">{reading[1]}</p>
      </div>
      <div role="img" aria-label={t(`${sessions}거래일 실제 ${signedPercent(actual)}, 시험의 90% 범위 ${signedPercent(expected.low)}에서 ${signedPercent(expected.high)}`, `Actual ${signedPercent(actual)} over ${sessions} sessions, 90% of the test between ${signedPercent(expected.low)} and ${signedPercent(expected.high)}`)} className="sl-tabular relative mt-5 h-10 text-xs">
        <span className="absolute top-3 h-px w-full bg-border" />
        <span className="absolute top-1.5 h-3 rounded-sm bg-border-strong" style={{ left: `${at(expected.low)}%`, width: `${at(expected.high) - at(expected.low)}%` }} />
        <span className="absolute top-1 h-4 border-l border-dashed border-foreground" style={{ left: `${at(expected.middle)}%` }} />
        <span className="absolute top-1.5 size-3 -translate-x-1/2 rounded-full border-2 border-surface bg-chart-1" style={{ left: `${at(actual)}%` }} />
        <span className="absolute top-6 whitespace-nowrap text-muted-foreground" style={{ left: `${Math.min(at(expected.low), 60)}%` }}>{signedPercent(expected.low)}</span>
        <span className="absolute top-6 -translate-x-full whitespace-nowrap text-muted-foreground" style={{ left: `${Math.max(at(expected.high), 40)}%` }}>{signedPercent(expected.high)}</span>
      </div>
      <dl className="sl-tabular grid gap-x-6 gap-y-2 text-sm [grid-template-columns:repeat(auto-fit,minmax(180px,1fr))]">
        <div><dt className="text-xs text-muted-foreground">{t(`실제 수익률 (${sessions}거래일)`, `Actual return (${sessions} sessions)`)}</dt><dd className={`text-base font-semibold ${directionClass(actual)}`}>{signedPercent(actual)}</dd></div>
        <div><dt className="text-xs text-muted-foreground">{t("시험에서 같은 날수의 90%", "90% of equally long stretches in the test")}</dt><dd>{signedPercent(expected.low)} ~ {signedPercent(expected.high)} <span className="text-xs text-muted-foreground">{t(`구간 ${expected.sample.toLocaleString("en-US")}개`, `${expected.sample.toLocaleString("en-US")} stretches`)}</span></dd></div>
        <div><dt className="text-xs text-muted-foreground">{t("실제 최대 낙폭", "Actual largest fall")}</dt><dd className={deep ? "font-semibold text-warning-text" : ""}>{fallText(fall, 2)} <span className="text-xs text-muted-foreground">{worst && t(`시험에서 95%는 ${fallText(worst, 1)} 안`, `95% of the test stayed within ${fallText(worst, 1)}`)}</span></dd></div>
        <div><dt className="text-xs text-muted-foreground">{t("체결", "Fills")}</dt><dd>{t(`${report.actual_metrics.total_fills}번`, String(report.actual_metrics.total_fills))}</dd></div>
      </dl>
      <p className="text-xs text-muted-foreground">{t("실제는 이 전략의 체결만 모아 일봉 종가로 평가한 값입니다. 직접 낸 주문은 빠져 있습니다.", "Actual uses only this strategy's fills, valued at daily closes. Orders you placed yourself are left out.")}</p>
    </div>
  );
}
