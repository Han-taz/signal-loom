"use client";

import { useMemo, useState, type ReactNode } from "react";

import { EquityDrawdownChart, type EquityLine } from "@/components/chart/EquityDrawdownChart";
import { ErrorState, LoadingState, SectionHeader, Stat, type StatValue } from "@/components/ui";
import { useCopy } from "@/design-system/i18n";
import { decimalSign, percent, roundDecimal, signedPercent } from "@/lib/format";
import type { PeriodStats, QuantStat, StrategyVerdict, ValidationResult, ValidationSummary } from "@/lib/quant";
import { fallText, missingText, points, rangeText, unseenUsage } from "@/lib/quant-text";

type Format = (raw: string) => string;
const signed: Format = (raw) => signedPercent(raw);
const fallen: Format = (raw) => fallText(raw);
const ratio: Format = (raw) => roundDecimal(raw, 2);
/** `/api/v1/quant` counts rebalancing sales for a portfolio that never goes flat. */
const tradeWord = (unit: ValidationSummary["headline"]["trade_unit"], count: number, t: ReturnType<typeof useCopy>) =>
  unit === "round_trip" ? t(`거래 ${count}회`, `${count} trades`) : t(`비중 조정 매도 ${count}회`, `${count} rebalancing sales`);

/** The same four numbers before and after the line that the rule never saw. */
export function SeenUnseen({ summary: { seen, unseen, headline }, usage }: { summary: ValidationSummary; usage: Pick<StrategyVerdict, "unseen_period" | "earlier_versions" | "previewed_versions"> | null }) {
  const t = useCopy();
  const show = (stat: QuantStat, format: Format): ReactNode => stat.value === null ? <span className="text-xs text-muted-foreground">{missingText(stat.missing_reason, t)}</span> : format(stat.value);
  const rows: { label: string; read: (period: PeriodStats) => ReactNode }[] = [
    { label: t("연 수익률", "Yearly return"), read: ({ cagr }) => show(cagr, signed) },
    { label: t("위험 대비 수익 (샤프)", "Return per risk (Sharpe)"), read: ({ sharpe }) => show(sharpe, ratio) },
    { label: t("최대 낙폭", "Largest fall"), read: ({ max_drawdown }) => show(max_drawdown, fallen) },
    { label: t("끝난 거래", "Closed trades"), read: ({ closed_trades }) => tradeWord(headline.trade_unit, closed_trades, t) },
    { label: t("거래일", "Sessions"), read: ({ cagr }) => t(`${cagr.sample.toLocaleString("en-US")}일`, cagr.sample.toLocaleString("en-US")) },
  ];
  const head = (period: PeriodStats, name: string, className: string) => (
    <th scope="col" className={`px-3 py-1.5 text-right align-bottom text-xs font-medium ${className}`}>
      {name}<span className="sl-tabular block font-normal whitespace-nowrap text-muted-foreground">{period.first_day.slice(0, 7)} ~ {period.last_day.slice(0, 7)}</span>
    </th>
  );
  return (
    <section aria-label={t("본 기간과 안 본 기간", "Seen and unseen periods")} className="min-w-0">
      <table className="w-full border-collapse text-sm">
        <thead><tr className="border-b border-border">
          <th scope="col" className="text-left text-xs font-normal text-muted-foreground">{t("본 것과 안 본 것", "Seen against unseen")}</th>
          {head(seen, t("본 기간 70%", "Seen 70%"), "")}
          {head(unseen, t("안 본 기간 30%", "Unseen 30%"), "bg-success-surface")}
        </tr></thead>
        <tbody className="sl-tabular">
          {rows.map(({ label, read }) => (
            <tr key={label} className="border-b border-border last:border-0">
              <th scope="row" className="py-1.5 pr-2 text-left text-xs font-normal text-muted-foreground">{label}</th>
              <td className="px-3 text-right">{read(seen)}</td>
              <td className="bg-success-surface px-3 text-right font-semibold">{read(unseen)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <p className={`mt-1.5 text-xs ${usage?.unseen_period === "used" ? "text-warning-text" : "text-muted-foreground"}`} data-testid="unseen-usage">
        {unseenUsage(usage, t)}
      </p>
    </section>
  );
}

/** Four numbers, each with what it rests on and how far it could have moved. */
export function HeadlineNumbers({ summary, rejections }: { summary: ValidationSummary; rejections: ValidationResult["rejections"] | null }) {
  const t = useCopy();
  const { headline, expected_cagr, expected_max_drawdown, benchmarks } = summary;
  const matched = benchmarks.find(({ kind }) => kind === "matched_exposure");
  const value = (stat: QuantStat | undefined, format: Format, colored = false): StatValue =>
    stat?.value === null || stat?.value === undefined ? { kind: "missing", reason: missingText(stat?.missing_reason, t) }
      : { kind: "value", text: format(stat.value), tone: !colored ? "neutral" : decimalSign(stat.value) > 0 ? "up" : decimalSign(stat.value) < 0 ? "down" : "neutral" };
  const days = t(`${headline.cagr.sample.toLocaleString("en-US")}일`, `${headline.cagr.sample.toLocaleString("en-US")} days`);
  const cagrRange = rangeText(expected_cagr, signed);
  const fallRange = rangeText(expected_max_drawdown, fallen);
  return (<>
    <section aria-label={t("핵심 숫자", "Key numbers")} className="grid gap-x-6 gap-y-3 border-y border-border py-3 [grid-template-columns:repeat(auto-fit,minmax(170px,1fr))]">
      <Stat size="lg" testId="cagr" label={t("연 수익률 (비용 뺀 뒤)", "Yearly return after costs")} value={value(headline.cagr, signed, true)} sample={days}
        note={cagrRange && t(`90%는 ${cagrRange}`, `90% fall in ${cagrRange}`)} />
      <Stat size="lg" testId="excess" label={matched ? t(`같은 비중(${percent(matched.exposure, 1)}) 보유보다`, `Against holding at ${percent(matched.exposure, 1)}`) : t("보유보다", "Against holding")} value={value(matched?.excess_cagr, points, true)} sample={days}
        note={headline.excess_cagr.value && t(`전액 보유보다 ${points(headline.excess_cagr.value)}`, `${points(headline.excess_cagr.value)} against all-in`)} />
      <Stat size="lg" testId="drawdown" label={t("최대 낙폭 (고점에서 최저까지)", "Largest fall from a high")} value={value(headline.max_drawdown, fallen)} sample={days}
        note={fallRange && t(`90%는 ${fallRange}`, `90% fall in ${fallRange}`)} />
      <Stat size="lg" testId="trades" label={headline.trade_unit === "round_trip" ? t("끝난 거래", "Closed trades") : t("비중 조정 매도", "Rebalancing sales")} value={{ kind: "value", text: t(`${headline.closed_trades}회`, String(headline.closed_trades)) }}
        sample={t(`거절된 주문 ${headline.rejected_orders}건`, `${headline.rejected_orders} orders refused`)} />
    </section>
    {rejections && <MissedOrders rejections={rejections} />}
  </>);
}

/** Limit orders the price never reached. They can change a result more than the rule itself does. */
function MissedOrders({ rejections }: { rejections: ValidationResult["rejections"] }) {
  const t = useCopy();
  const count = (reason: string) => rejections.find((item) => item.reason === reason)?.count ?? 0;
  const buys = count("limit_buy_not_touched");
  const sells = count("limit_sell_not_touched");
  if (buys + sells === 0) return null;
  return (
    <p className="text-sm text-warning-text" data-testid="missed-orders">
      <strong className="font-semibold">{t(`지정가에 닿지 않아 놓친 주문: 못 산 ${buys}번, 못 판 ${sells}번.`, `Orders missed because the limit was never reached: ${buys} buys and ${sells} sells.`)}</strong>{" "}
      {sells > 0 && `${t("못 판 날에는 팔 때가 지났는데도 계속 들고 있었습니다.", "On a missed sell it kept holding past its exit.")} `}
      {t("결과가 크게 달라질 수 있으니, 규칙의 실행을 시장가로 바꿔 한 번 더 시험해 비교하세요.", "This can change the result a lot. Switch the rule's execution to market orders and test again to compare.")}
    </p>
  );
}

type CurveState = { kind: "loading" } | { kind: "missing"; message: string; onRetry: () => void } | { kind: "ready"; result: ValidationResult };

/** Strategy, its fall and both benchmarks on one time axis, with the unseen part shaded. */
export function CurveSection({ state, summary }: { state: CurveState; summary: ValidationSummary }) {
  const t = useCopy();
  const curve = state.kind === "ready" ? state.result.curve : null;
  // A strategy that invests a few percent is a flat line beside a fully invested one.
  const [allIn, setAllIn] = useState(true);
  const exposure = summary.benchmarks.find(({ kind }) => kind === "matched_exposure")?.exposure;
  const lines = useMemo<[EquityLine, ...EquityLine[]] | null>(() => {
    if (!curve) return null;
    const line = (id: string, label: string, values: readonly string[], kind: EquityLine["kind"]): EquityLine =>
      ({ id, label, kind, points: curve.days.map((date, index) => ({ date, value: values[index] ?? "0" })) });
    return [
      line("own", t("전략", "Strategy"), curve.strategy, "strategy"),
      line("matched", exposure ? t(`${percent(exposure, 1)}만 보유`, `Holding at ${percent(exposure, 1)}`) : t("같은 비중 보유", "Holding at equal exposure"), curve.matched_exposure, "benchmark"),
      ...(allIn ? [line("held", t("전액 보유", "Holding, all in"), curve.buy_and_hold, "benchmark")] : []),
    ];
  }, [allIn, curve, exposure, t]);
  return (
    <section className="space-y-1.5">
      <SectionHeader title={t("자산과 낙폭", "Equity and drawdown")} hint={t("세로축은 같은 비율이 같은 높이로 보이는 로그 눈금입니다.", "The vertical scale is logarithmic, so equal percentages look equal.")}
        actions={<label className="flex items-center gap-1.5 text-xs"><input type="checkbox" checked={allIn} onChange={({ target }) => setAllIn(target.checked)} />{t("전액 보유도 함께 (끄면 전략이 크게 보입니다)", "Include holding all in (off enlarges the strategy)")}</label>} />
      {state.kind === "loading" ? <LoadingState title={t("곡선을 불러오는 중", "Loading the curves")} />
        : state.kind === "missing" ? <ErrorState title={t("곡선을 불러오지 못했습니다", "Could not load the curves")} detail={state.message} onRetry={state.onRetry} />
          : lines && <EquityDrawdownChart lines={lines} currency={summary.assumptions.currency} unseenFrom={summary.unseen.first_day} height={340}
            label={t(`${summary.assumptions.first_day}부터 ${summary.assumptions.last_day}까지 전략과 두 가지 보유의 자산`, `Equity of the strategy and two ways of holding from ${summary.assumptions.first_day} to ${summary.assumptions.last_day}`)} />}
    </section>
  );
}
export type { CurveState };
