"use client";

import { ChevronLeft } from "lucide-react";
import Link from "next/link";
import { useCallback, useMemo, useState } from "react";

import { EquityDrawdownChart, type EquityLine } from "@/components/chart/EquityDrawdownChart";
import { useTrading } from "@/components/frame/trading";
import { CheckStatus, OverallBadge } from "@/components/validation/VerdictPanel";
import { Alert, Button, EmptyState, ResourceView, SectionHeader, StateBadge } from "@/components/ui";
import { useCopy } from "@/design-system/i18n";
import { ApiRequestError } from "@/lib/api";
import { addDecimal, changeFraction, decimalSign, multiplyDecimal, percent, roundDecimal, signedPercent } from "@/lib/format";
import { analyzePortfolio, CHECK_NAMES, getQuantJob, getVerdict, listVerdictRows, type PortfolioReport, type QuantStat, type StrategyVerdict, type ValidationResult, type VerdictRow } from "@/lib/quant";
import { checkTitle, failureText, fallText, missingText, points } from "@/lib/quant-text";
import { usePolledResource } from "@/lib/trading/resource";

export const MAX_COMPARED = 5;

interface Tested { id: string; name: string; status: VerdictRow["status"]; overall: VerdictRow["overall"] }
interface Compared { id: string; name: string; stale: boolean; verdict: StrategyVerdict; result: ValidationResult | null }

/** Up to five test results side by side, on the days they share. */
export function CompareScreen({ initialIds }: { initialIds: readonly string[] }) {
  const { client } = useTrading();
  const t = useCopy();
  const [ids, setIds] = useState<readonly string[]>(() => [...new Set(initialIds)].slice(0, MAX_COMPARED));
  const loadList = useCallback(async (signal: AbortSignal): Promise<Tested[]> => {
    const [rows, graphs] = await Promise.all([listVerdictRows(client, signal), client.listWorkflows(signal)]);
    return rows.map(({ workflow_id, status, overall }) => ({ id: workflow_id, name: graphs.find((graph) => graph.id === workflow_id)?.name ?? workflow_id, status, overall }));
  }, [client]);
  const list = usePolledResource(loadList, 0);

  function toggle(id: string) {
    const next = ids.includes(id) ? ids.filter((item) => item !== id) : [...ids, id];
    setIds(next);
    window.history.replaceState(null, "", next.length ? `/strategies/compare?ids=${next.map(encodeURIComponent).join(",")}` : "/strategies/compare");
  }
  return (
    <div className="sl-screen">
      <div className="flex items-center gap-2">
        <Link href="/strategies" aria-label={t("전략 목록", "All strategies")} className="grid size-7 place-items-center rounded-md text-muted-foreground hover:bg-surface-elevated"><ChevronLeft size={17} aria-hidden /></Link>
        <SectionHeader level={1} title={t("전략 비교", "Compare strategies")} hint={t(`검증한 전략을 ${MAX_COMPARED}개까지 나란히 놓습니다.`, `Up to ${MAX_COMPARED} tested strategies side by side.`)} />
      </div>
      <section className="rounded-lg border border-border bg-surface">
        <ResourceView resource={list.resource} label={t("전략", "strategies")} onRetry={() => void list.refresh()}>
          {(all) => {
            const tested = all.filter(({ status }) => status !== "never_tested");
            const untested = all.length - tested.length;
            return tested.length === 0 ? (
              <EmptyState title={t("검증한 전략이 없습니다", "No tested strategies")} detail={t("전략을 열어 검증 탭에서 검증하면 여기에서 비교할 수 있습니다.", "Test a strategy in its Test tab, then compare it here.")}
                action={<Button asChild size="sm" variant="outline"><Link href="/strategies">{t("전략 목록으로", "All strategies")}</Link></Button>} />
            ) : (
              <fieldset className="p-3">
                <legend className="sr-only">{t("비교할 전략", "Strategies to compare")}</legend>
                <div className="flex max-h-40 flex-wrap gap-x-5 gap-y-1.5 overflow-y-auto">
                  {tested.map(({ id, name, status, overall }) => (
                    <label key={id} className="inline-flex items-center gap-1.5 text-sm">
                      <input type="checkbox" checked={ids.includes(id)} disabled={!ids.includes(id) && ids.length >= MAX_COMPARED} onChange={() => toggle(id)} />
                      {name} {status === "stale" ? <StateBadge tone="waiting">{t("다시 검증 필요", "Test again")}</StateBadge> : overall && <OverallBadge overall={overall} />}
                    </label>
                  ))}
                </div>
                <p className="mt-2 text-xs text-muted-foreground">{ids.length}/{MAX_COMPARED}{untested > 0 && ` · ${t(`검증하지 않은 전략 ${untested}개는 빠져 있습니다`, `${untested} untested strategies are left out`)}`}</p>
              </fieldset>
            );
          }}
        </ResourceView>
      </section>
      {ids.length === 0 ? <p className="text-sm text-muted-foreground">{t("위에서 비교할 전략을 고르세요.", "Choose strategies above.")}</p> : <Comparison key={ids.join()} ids={ids} />}
    </div>
  );
}

function Comparison({ ids }: { ids: readonly string[] }) {
  const { client } = useTrading();
  const t = useCopy();
  const load = useCallback(async (signal: AbortSignal) => {
    const items = await Promise.all(ids.map(async (id): Promise<Compared | string> => {
      const [view, graph] = await Promise.all([getVerdict(client, id, signal), client.getWorkflow(id, signal)]);
      if (!view.verdict) return id;
      // Old results lose their curves first. The numbers stay comparable without them.
      const result = await getQuantJob(client, view.verdict.job_id, signal).then((job) => job.result?.kind === "validation" ? job.result : null, (error: unknown) => {
        if (error instanceof ApiRequestError && error.status === 404) return null;
        throw error;
      });
      return { id, name: graph.name, stale: view.status === "stale", verdict: view.verdict, result };
    }));
    const found = items.filter((item): item is Compared => typeof item !== "string");
    const currencies = new Set(found.map(({ verdict }) => verdict.summary.assumptions.currency));
    let together: { report: PortfolioReport } | { refusal: string } | null = null;
    if (found.length > 1 && currencies.size === 1 && found.every(({ result }) => result)) {
      const weight = (Math.floor(10_000 / found.length) / 10_000).toFixed(4);
      together = await analyzePortfolio(client, found.map(({ verdict }) => ({ job_id: verdict.job_id, weight })), signal).then((report) => ({ report }), (error: unknown) => ({ refusal: failureText(error, t) }));
    }
    return { found, missing: items.filter((item) => typeof item === "string"), together, mixed: currencies.size > 1 };
  }, [client, ids, t]);
  const { resource, refresh } = usePolledResource(load, 0);
  return (
    <ResourceView resource={resource} label={t("비교", "the comparison")} onRetry={() => void refresh()}>
      {({ found, missing, together, mixed }) => (
        <div className="space-y-5">
          {missing.length > 0 && <Alert role="status" tone="warning">{t("검증 결과가 없어 뺐습니다", "Left out, because there is no test result")}: {missing.join(", ")}</Alert>}
          {found.length > 0 && <>
            <CompareTable items={found} />
            <CompareChart items={found} />
            {mixed && <p className="text-sm text-muted-foreground">{t("원화 전략과 달러 전략이 섞여 있어 함께 운용했을 때는 계산하지 않습니다. 환율이 결과를 바꿉니다.", "KRW and USD strategies are mixed, so the combination is not calculated. The exchange rate would change it.")}</p>}
            {together && <Together items={found} outcome={together} />}
          </>}
        </div>
      )}
    </ResourceView>
  );
}

function CompareTable({ items }: { items: readonly Compared[] }) {
  const t = useCopy();
  const show = (stat: QuantStat | undefined, format: (raw: string) => string) => stat?.value ? format(stat.value) : <span className="text-xs text-muted-foreground">{missingText(stat?.missing_reason, t)}</span>;
  const summary = ({ verdict }: Compared) => verdict.summary;
  const signed = (raw: string) => signedPercent(raw);
  const range = (stat: QuantStat, format: (raw: string) => string) => stat.low && stat.high ? <span className="block text-xs text-muted-foreground">{format(stat.low)} ~ {format(stat.high)}</span> : null;
  const rows: { label: string; note?: string; read: (item: Compared) => React.ReactNode }[] = [
    { label: t("판정", "Verdict"), read: ({ verdict, stale }) => stale ? <StateBadge tone="waiting">{t("다시 검증 필요", "Test again")}</StateBadge> : <OverallBadge overall={verdict.overall} /> },
    ...CHECK_NAMES.map((name) => ({ label: checkTitle(name, t), read: ({ verdict }: Compared) => {
      const check = verdict.checks.find((item) => item.name === name);
      return check ? <CheckStatus status={check.status} /> : "—";
    } })),
    { label: t("안 본 기간 연 수익률", "Yearly return, unseen"), read: (item) => show(summary(item).unseen.cagr, signed) },
    { label: t("안 본 기간 샤프", "Sharpe, unseen"), read: (item) => show(summary(item).unseen.sharpe, (raw) => roundDecimal(raw, 2)) },
    { label: t("연 수익률", "Yearly return"), note: t("비용 뺀 뒤, 아래는 90% 범위", "after costs, 90% range below"), read: (item) => <>{show(summary(item).headline.cagr, signed)}{range(summary(item).expected_cagr, signed)}</> },
    { label: t("같은 비중 보유보다", "Against holding at equal exposure"), read: (item) => show(summary(item).benchmarks.find(({ kind }) => kind === "matched_exposure")?.excess_cagr, points) },
    { label: t("평균 투자 비중", "Average exposure"), read: (item) => {
      const exposure = summary(item).benchmarks.find(({ kind }) => kind === "matched_exposure")?.exposure;
      return exposure ? percent(exposure, 1) : "—";
    } },
    { label: t("최대 낙폭", "Largest fall"), read: (item) => show(summary(item).headline.max_drawdown, (raw) => fallText(raw)) },
    { label: t("끝난 거래", "Closed trades"), read: (item) => t(`${summary(item).headline.closed_trades}회`, String(summary(item).headline.closed_trades)) },
    { label: t("시험 기간", "Period"), read: (item) => <span className="text-xs">{summary(item).assumptions.first_day} ~ {summary(item).assumptions.last_day}</span> },
  ];
  return (
    <div className="overflow-x-auto rounded-lg border border-border bg-surface">
      <table className="sl-tabular w-full text-sm" aria-label={t("검증 결과 비교", "Test results compared")}>
        <thead><tr className="border-b border-border">
          <th scope="col" className="sticky left-0 bg-surface px-3 py-2 text-left text-xs font-normal text-muted-foreground">{t("검증 결과", "Test result")}</th>
          {items.map(({ id, name }) => <th key={id} scope="col" className="min-w-40 px-3 py-2 text-right align-bottom font-semibold"><Link href={`/strategies/${encodeURIComponent(id)}?tab=test`} className="hover:underline">{name}</Link></th>)}
        </tr></thead>
        <tbody>
          {rows.map(({ label, note, read }) => (
            <tr key={label} className="border-b border-border last:border-0">
              <th scope="row" className="sticky left-0 bg-surface px-3 py-1.5 text-left font-normal text-muted-foreground">{label}{note && <span className="block text-xs">{note}</span>}</th>
              {items.map((item) => <td key={item.id} className="px-3 py-1.5 text-right">{read(item)}</td>)}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** Lines that all start at 100 on the first day every strategy has. */
export function indexedLines(items: readonly { id: string; name: string; days: readonly string[]; values: readonly string[] }[]): EquityLine[] {
  const from = items.map(({ days }) => days[0] ?? "").sort().at(-1) ?? "";
  const to = items.map(({ days }) => days.at(-1) ?? "").sort()[0] ?? "";
  return items.flatMap(({ id, name, days, values }) => {
    const inside = days.flatMap((date, index) => date >= from && date <= to ? [{ date, value: values[index] ?? "0" }] : []);
    const base = inside[0]?.value;
    if (base === undefined || decimalSign(base) <= 0) return [];
    return [{ id, label: name, kind: "strategy" as const, points: inside.map(({ date, value }) => ({ date, value: multiplyDecimal(addDecimal(changeFraction(value, base) ?? "0", "1"), "100") })) }];
  });
}
function CompareChart({ items }: { items: readonly Compared[] }) {
  const t = useCopy();
  const lines = useMemo(() => indexedLines(items.flatMap(({ id, name, result }) => result ? [{ id, name, days: result.curve.days, values: result.curve.strategy }] : [])), [items]);
  const [first, ...rest] = lines;
  const without = items.length - lines.length;
  if (!first) return <p className="text-sm text-muted-foreground">{t("저장된 곡선이 없습니다. 전략을 다시 검증하면 나옵니다.", "No stored curves. Test the strategies again to see them.")}</p>;
  return (
    <section className="space-y-1.5">
      <SectionHeader title={t("같은 날 100에서 시작한 자산", "Equity, all starting at 100")} hint={t(`모두 겹치는 ${first.points[0]?.date} ~ ${first.points.at(-1)?.date}. 아래 낙폭은 ${first.label}의 것입니다.`, `Shared days ${first.points[0]?.date} to ${first.points.at(-1)?.date}. The fall below belongs to ${first.label}.`)} />
      <EquityDrawdownChart lines={[first, ...rest]} currency={null} height={320} label={t(`전략 ${lines.length}개의 자산 비교`, `Equity of ${lines.length} strategies`)} />
      {without > 0 && <p className="text-xs text-muted-foreground">{t(`${without}개는 저장된 곡선이 없어 빠졌습니다.`, `${without} left out, because the stored curves are gone.`)}</p>}
    </section>
  );
}

function Together({ items, outcome }: { items: readonly Compared[]; outcome: { report: PortfolioReport } | { refusal: string } }) {
  const t = useCopy();
  const title = <SectionHeader title={t("함께 운용하면", "Run together")} hint={t("같은 금액씩 나눠 매일 비중을 맞춘 결과. 비중을 맞추는 비용은 빠져 있습니다.", "Equal amounts, rebalanced daily, before the cost of rebalancing.")} />;
  if ("refusal" in outcome) return <section className="space-y-2">{title}<p className="text-sm text-muted-foreground">{outcome.refusal}</p></section>;
  const { report } = outcome;
  const name = (jobId: string) => items.find(({ verdict }) => verdict.job_id === jobId)?.name ?? jobId;
  const pairs = report.correlations.filter(({ first, second }) => first !== second);
  const number = (stat: QuantStat, format: (raw: string) => string) => stat.value ? format(stat.value) : missingText(stat.missing_reason, t);
  return (
    <section className="space-y-2">
      {title}
      <p className="sl-tabular text-sm">{t("연 수익률", "Yearly return")} <strong>{number(report.cagr, (raw) => signedPercent(raw))}</strong> · {t("샤프", "Sharpe")} <strong>{number(report.sharpe, (raw) => roundDecimal(raw, 2))}</strong> · {t("최대 낙폭", "Largest fall")} <strong>{number(report.max_drawdown, (raw) => fallText(raw))}</strong> <span className="text-xs text-muted-foreground">{t(`겹치는 ${report.sample.toLocaleString("en-US")}일`, `${report.sample.toLocaleString("en-US")} shared days`)}</span></p>
      <table className="sl-tabular w-full max-w-2xl text-sm">
        <thead><tr className="border-b border-border text-xs text-muted-foreground"><th scope="col" className="py-1 text-left font-normal">{t("두 전략", "Pair")}</th><th scope="col" className="py-1 text-right font-normal">{t("함께 움직이는 정도 (1이면 똑같이, 0이면 따로)", "How alike they move (1 same, 0 unrelated)")}</th></tr></thead>
        <tbody>{pairs.map(({ first, second, correlation }) => <tr key={`${first}-${second}`} className="border-b border-border last:border-0"><td className="py-1">{name(first)} · {name(second)}</td><td className="py-1 text-right">{number(correlation, (raw) => roundDecimal(raw, 2))}</td></tr>)}</tbody>
      </table>
    </section>
  );
}
