"use client";

import { useMemo, useState, type CSSProperties } from "react";

import { byDecimal, byText, SymbolCell } from "@/components/dock/cells";
import { Histogram } from "@/components/validation/Histogram";
import { Button, DataTable, EmptyState, SectionHeader, type DataColumn } from "@/components/ui";
import { useCopy, useI18n } from "@/design-system/i18n";
import { compareDecimal, decimalSign, directionClass, formatAmount, percent, roundDecimal, signedAmount, signedPercent } from "@/lib/format";
import type { ClosedTrade, HistogramBin, QuantStat, ValidationResult } from "@/lib/quant";
import { missingText, rangeText, rejectionText } from "@/lib/quant-text";
import { parseSymbolKey } from "@/lib/symbols";

const FIRST_TRADES = 30;

/** Every month's return. Deeper color is a larger move, and the number is always written. */
export function MonthlyReturns({ monthly }: Pick<ValidationResult, "monthly">) {
  const t = useCopy();
  const years = [...new Set(monthly.map(({ year }) => year))].sort((a, b) => b - a);
  const strongest = Math.max(...monthly.map(({ value }) => Math.abs(Number(value ?? "0"))));
  const won = monthly.filter(({ value }) => value !== null && decimalSign(value) > 0).length;
  const flat = monthly.filter(({ value }) => value === null || decimalSign(value) === 0).length;
  const shade = (raw: string): CSSProperties | undefined => strongest === 0 || decimalSign(raw) === 0 ? undefined
    : { background: `color-mix(in oklab, var(--sl-${decimalSign(raw) > 0 ? "profit" : "loss"}) ${Math.round((Math.abs(Number(raw)) / strongest) * 32)}%, var(--sl-surface))` };
  return (
    <section className="min-w-0 space-y-2">
      <SectionHeader title={t("월별 수익률", "Monthly returns")} hint={t(`${monthly.length}개월 중 ${won}개월 수익, ${flat}개월 변화 없음`, `${won} of ${monthly.length} months gained, ${flat} did not move`)} />
      <div className="overflow-x-auto">
        <table className="sl-tabular w-full border-collapse text-xs">
          <thead><tr><th scope="col" className="sr-only">{t("해", "Year")}</th>{Array.from({ length: 12 }, (_, index) => <th key={index} scope="col" className="h-6 min-w-11 px-1 text-right font-normal text-muted-foreground">{t(`${index + 1}월`, new Date(2000, index).toLocaleString("en", { month: "short" }))}</th>)}</tr></thead>
          <tbody>
            {years.map((year) => (
              <tr key={year}>
                <th scope="row" className="pr-2 text-left font-medium">{year}</th>
                {Array.from({ length: 12 }, (_, index) => {
                  const found = monthly.find((item) => item.year === year && item.month === index + 1);
                  return <td key={index} title={found?.missing_reason ? missingText(found.missing_reason, t) : undefined} style={found?.value ? shade(found.value) : undefined}
                    className="h-6 border border-surface px-1 text-right">{!found ? "" : found.value === null ? "—" : signedPercent(found.value, 1).slice(0, -1)}</td>;
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="text-xs text-muted-foreground">{t("단위 %. 처음과 마지막 달은 일부 날만 들어 있을 수 있습니다.", "In percent. The first and last months may be partial.")}</p>
    </section>
  );
}

/** Equal steps from the worst to the best trade. With both losses and gains, zero lies between two bars. */
export function tradeBins(rates: readonly string[], steps = 24): HistogramBin[] {
  const [worst, ...others] = [...rates].sort(compareDecimal);
  if (worst === undefined) return [];
  const best = others.at(-1) ?? worst;
  const span = Number(best) - Number(worst);
  const side = (low: string, high: string): HistogramBin[] => {
    const width = Number(high) - Number(low);
    const count = Math.max(1, Math.round((width / span) * steps) || 1);
    const edge = (index: number) => index === 0 ? low : index === count ? high : (Number(low) + (width * index) / count).toFixed(8);
    return Array.from({ length: count }, (_, index) => ({ low: edge(index), high: edge(index + 1), count: 0 }));
  };
  const bins = decimalSign(worst) < 0 && decimalSign(best) > 0 ? [...side(worst, "0"), ...side("0", best)] : side(worst, best);
  for (const rate of rates) {
    const bin = bins.findLast(({ low }) => compareDecimal(rate, low) >= 0);
    if (bin) bin.count += 1;
  }
  return bins;
}

export function TradeDistribution({ result: { trades, rejections, summary } }: { result: ValidationResult }) {
  const t = useCopy();
  const { locale } = useI18n();
  const money = (raw: string) => signedAmount(raw, summary.assumptions.currency, locale);
  const rates = trades.trades.flatMap(({ return_rate }) => return_rate === null ? [] : [return_rate]);
  const bins = tradeBins(rates);
  const text = (stat: QuantStat, format: (raw: string) => string) => stat.value === null ? missingText(stat.missing_reason, t) : format(stat.value);
  const facts: [string, string][] = [
    [t("이긴 거래", "Winning trades"), text(trades.win_rate, (raw) => percent(raw, 0))],
    [t("평균 이익 / 평균 손실", "Average win / loss"), `${text(trades.average_win, money)} / ${text(trades.average_loss, (raw) => money(`-${raw}`))}`],
    [t("번 돈 ÷ 잃은 돈", "Money won ÷ lost"), text(trades.profit_factor, (raw) => roundDecimal(raw, 2))],
    [t("평균 보유", "Average holding"), text(trades.average_holding_days, (raw) => t(`${roundDecimal(raw, 1)}일`, `${roundDecimal(raw, 1)} days`))],
    [t("아직 안 판 거래", "Still open"), t(`${trades.open_trades}건`, String(trades.open_trades))],
  ];
  return (
    <section className="min-w-0 space-y-2">
      <SectionHeader title={t("거래 한 번의 수익률", "Return per trade")} hint={t(`샀다가 모두 판 거래 ${trades.trades.length}회`, `${trades.trades.length} trades from buy to full exit`)} />
      {bins.length > 0 ? (
        <Histogram bins={bins} format={(raw) => signedPercent(raw)} highlight={({ high }) => decimalSign(high) > 0}
          marks={trades.median_return.value ? [{ value: trades.median_return.value, label: t("가운데", "Middle"), kind: "own" }] : []}
          label={t(`거래 ${rates.length}회의 수익률 분포`, `Returns of ${rates.length} trades`)}
          describe={({ low, high, count }) => t(`${signedPercent(low)} ~ ${signedPercent(high)}: ${count}회`, `${signedPercent(low)} to ${signedPercent(high)}: ${count}`)}
          note={trades.percentile_5.value && trades.percentile_95.value ? t(`색칠한 쪽이 이익. 거래의 90%가 ${signedPercent(trades.percentile_5.value)} ~ ${signedPercent(trades.percentile_95.value)}입니다.`, `Colored trades won. 90% fall in ${signedPercent(trades.percentile_5.value)} to ${signedPercent(trades.percentile_95.value)}.`) : ""} />
      ) : <p className="text-sm text-muted-foreground">{summary.headline.trade_unit === "rebalance_sell" ? t("비중을 맞추기만 하고 모두 판 적이 없어 거래별 수익률이 없습니다.", "It only rebalances and never sells everything, so there is no return per trade.") : t("끝난 거래가 없습니다.", "No closed trades.")}</p>}
      <dl className="sl-tabular grid gap-x-6 text-sm @2xl:grid-cols-2">
        {facts.map(([label, value]) => <div key={label} className="flex justify-between gap-3 border-b border-border py-1"><dt className="text-muted-foreground">{label}</dt><dd className="text-right">{value}</dd></div>)}
      </dl>
      {rejections.length > 0 && (
        <p className="text-xs text-muted-foreground">{t("거절된 주문", "Refused orders")}: {rejections.map(({ reason, count }) => `${rejectionText(reason, t)} ${count}${t("건", "")}`).join(", ")}</p>
      )}
    </section>
  );
}

export function TradeList({ result: { trades, summary } }: { result: ValidationResult }) {
  const t = useCopy();
  const { locale } = useI18n();
  const [all, setAll] = useState(false);
  const { currency } = summary.assumptions;
  const newest = useMemo(() => [...trades.trades].sort((a, b) => b.closed.localeCompare(a.closed)), [trades.trades]);
  const columns: DataColumn<ClosedTrade>[] = [
    { id: "symbol", title: true, header: t("종목 (차트 열기)", "Symbol (opens the chart)"), compare: byText(({ symbol }) => symbol), cell: ({ symbol }) => {
      const parsed = parseSymbolKey(symbol);
      return parsed ? <SymbolCell symbol={parsed} /> : symbol;
    } },
    { id: "opened", header: t("산 날", "Bought"), cell: ({ opened }) => opened, compare: byText(({ opened }) => opened) },
    { id: "closed", header: t("판 날", "Sold"), cell: ({ closed }) => closed, compare: byText(({ closed }) => closed) },
    { id: "bought", header: t("산 금액", "Bought for"), align: "end", cell: ({ bought_amount }) => formatAmount(bought_amount, currency, locale), compare: byDecimal(({ bought_amount }) => bought_amount) },
    { id: "costs", header: t("비용", "Costs"), align: "end", cell: ({ costs }) => formatAmount(costs, currency, locale), compare: byDecimal(({ costs }) => costs) },
    { id: "pnl", header: t("손익", "Result"), align: "end", cell: ({ pnl }) => <span className={directionClass(pnl)}>{signedAmount(pnl, currency, locale)}</span>, compare: byDecimal(({ pnl }) => pnl) },
    { id: "rate", header: t("수익률", "Return"), align: "end", cell: ({ return_rate }) => return_rate === null ? "—" : <span className={directionClass(return_rate)}>{signedPercent(return_rate)}</span>, compare: byDecimal(({ return_rate }) => return_rate) },
  ];
  return (
    <section className="space-y-2">
      <SectionHeader title={t("거래 목록", "Trades")} count={newest.length} />
      <div className="overflow-x-auto rounded-lg border border-border bg-surface">
        <DataTable label={t("시험에서 끝난 거래", "Closed trades in the test")} rows={all ? newest : newest.slice(0, FIRST_TRADES)} columns={columns}
          rowKey={({ symbol, opened, closed }) => `${symbol}-${opened}-${closed}`} empty={<EmptyState title={t("끝난 거래가 없습니다", "No closed trades")} />} />
      </div>
      {newest.length > FIRST_TRADES && <Button size="sm" variant="outline" onClick={() => setAll((current) => !current)}>{all ? t("최근 30건만", "Latest 30 only") : t(`${newest.length}건 모두 보기`, `Show all ${newest.length}`)}</Button>}
    </section>
  );
}

/** Numbers for a reader who knows them, each with a short meaning. */
export function MoreStatistics({ performance: p }: Pick<ValidationResult, "performance">) {
  const t = useCopy();
  const two = (raw: string) => roundDecimal(raw, 2);
  const rows: [string, string, QuantStat, (raw: string) => string][] = [
    [t("샤프", "Sharpe"), t("위험 1을 감수하고 얻은 수익", "Return per unit of risk"), p.sharpe, two],
    [t("소르티노", "Sortino"), t("내린 날의 위험만 센 샤프", "Sharpe that counts only losing days as risk"), p.sortino, two],
    [t("칼마", "Calmar"), t("연 수익률 ÷ 최대 낙폭", "Yearly return ÷ largest fall"), p.calmar, two],
    [t("변동성", "Volatility"), t("한 해 동안 흔들리는 폭", "Size of the swings in a year"), p.volatility, (raw) => percent(raw, 1)],
    [t("베타", "Beta"), t("시장이 1% 움직일 때 전략이 움직이는 정도", "Move of the strategy when the market moves 1%"), p.beta, two],
    [t("알파", "Alpha"), t("시장 움직임으로 설명되지 않는 연 수익", "Yearly return not explained by the market"), p.alpha, (raw) => signedPercent(raw)],
    [t("평균 투자 비중", "Average exposure"), t("자산 중 주식에 들어가 있던 몫", "Share of equity in the market"), p.exposure, (raw) => percent(raw, 1)],
    [t("회전율", "Turnover"), t("한 해에 자산의 몇 배를 거래했는지", "Times equity traded in a year"), p.turnover, (raw) => t(`${two(raw)}배`, `${two(raw)}×`)],
    [t("왜도", "Skewness"), t("0보다 작으면 큰 손실 쪽으로 치우침", "Below zero leans towards large losses"), p.skewness, two],
    [t("첨도", "Kurtosis"), t("3보다 크면 드물게 큰 움직임이 있음", "Above 3 means rare, large moves"), p.kurtosis, two],
  ];
  return (
    <details className="rounded-lg border border-border bg-surface">
      <summary className="px-3 py-2 text-sm font-medium">{t("더 많은 통계", "More statistics")}</summary>
      <table className="sl-tabular w-full border-t border-border text-sm">
        <thead className="sr-only"><tr><th>{t("이름", "Name")}</th><th>{t("값", "Value")}</th></tr></thead>
        <tbody>
          {rows.map(([name, meaning, stat, format]) => {
            const range = rangeText(stat, format);
            return (
              <tr key={name} className="border-b border-border last:border-0">
                <th scope="row" className="px-3 py-1.5 text-left font-normal">{name} <span className="text-xs text-muted-foreground">{meaning}</span></th>
                <td className="px-3 py-1.5 text-right">{stat.value === null ? <span className="text-xs text-muted-foreground">{missingText(stat.missing_reason, t)}</span> : format(stat.value)}
                  <span className="block text-xs text-muted-foreground">{range && `${t("95% 범위", "95% range")} ${range} · `}{t(`${stat.sample.toLocaleString("en-US")}일`, `${stat.sample.toLocaleString("en-US")} days`)}</span></td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </details>
  );
}
