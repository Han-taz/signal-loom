"use client";

import { useState, type ReactNode } from "react";

import { Histogram } from "@/components/validation/Histogram";
import { CheckStatus } from "@/components/validation/VerdictPanel";
import { SectionHeader } from "@/components/ui";
import { useCopy, useI18n } from "@/design-system/i18n";
import { compareDecimal, decimalSign, directionClass, formatAmount, percent, roundDecimal, signedPercent } from "@/lib/format";
import type { QuantCheck, QuantStat, ValidationResult } from "@/lib/quant";
import type { Currency } from "@/lib/schemas";
import { checkTitle, fallText, missingText, rangeText } from "@/lib/quant-text";

interface TrustItemProps {
  id?: string;
  title: string;
  /** What the test asks, in one sentence. */
  question: string;
  status?: QuantCheck["status"];
  /** The test in short, for someone who wants to know how it was done. */
  method?: string;
  children: ReactNode;
}

export function TrustItem({ id, title, question, status, method, children }: TrustItemProps) {
  const t = useCopy();
  const [open, setOpen] = useState(false);
  return (
    <section id={id} aria-label={title} className="min-w-0 scroll-mt-4 space-y-2 border-t border-border pt-3">
      <div>
        <div className="flex items-center justify-between gap-2"><h3 className="text-sm font-semibold">{title}</h3>{status && <CheckStatus status={status} />}</div>
        <p className="text-xs text-muted-foreground">{question}{" "}
          {method && <button type="button" aria-expanded={open} className="underline underline-offset-2" onClick={() => setOpen((current) => !current)}>{open ? t("접기", "Hide") : t("어떻게 했나", "How it works")}</button>}</p>
        {open && method && <p className="mt-1 rounded-md bg-surface-elevated px-2 py-1.5 text-xs">{method}</p>}
      </div>
      {children}
    </section>
  );
}

/** The tests that need no extra run. Each one is a question, a picture and its reading. */
export function TrustTests({ result, checks, children }: { result: ValidationResult; checks: readonly QuantCheck[]; children: ReactNode }) {
  const t = useCopy();
  const status = (name: string) => checks.find((check) => check.name === name)?.status;
  const { bootstrap, cost_stress: costs, summary } = result;
  const picks = result.random_picks ?? null;
  const random = result.random_entry ?? picks;
  const holding = checks.find(({ name }) => name === "holding");
  const rate = (raw: string) => signedPercent(raw, 1);
  const count = (draws: number) => draws.toLocaleString("en-US");
  const largest = Math.max(...costs.returns.map(({ value }) => Math.abs(Number(value ?? "0"))), 0);
  return (
    <section className="space-y-3">
      <SectionHeader title={t("믿을 만한지 시험", "Can it be trusted")} />
      <div className="grid gap-x-8 gap-y-6 @4xl:grid-cols-2">
        <TrustItem title={checkTitle("luck", t)} status={status("luck")} question={picks ? t("같은 후보에서 아무거나 골랐어도 이만큼 벌었을까?", "Would picking any of the same candidates have earned as much?") : t("아무 날에나 샀어도 이만큼 벌었을까?", "Would buying on random days have earned as much?")}
          method={picks ? t(`바꿀 때마다 같은 개수의 종목을 후보 ${picks.members}개에서 무작위로 골라 여러 번 다시 계산합니다. 전략만큼 번 무작위 결과가 5% 이하면 통과입니다. 후보 중 ${picks.members_ahead}개가 시장 지수보다 올랐습니다.`, `At every change it picks as many symbols at random from the ${picks.members} candidates and recalculates many times. It passes when 5% or fewer did as well. ${picks.members_ahead} of the candidates beat the market fund.`) : t("실제로 체결된 거래의 횟수, 보유 기간, 산 크기, 비용을 그대로 두고 날짜만 무작위로 옮겨 여러 번 다시 계산합니다. 체결되지 않은 주문은 어느 쪽에도 없습니다. 전략만큼 번 무작위 결과가 5% 이하면 통과입니다.", "It keeps the filled trades with their number, length, size and costs, moves only the dates, and recalculates many times. Orders that never filled are on neither side. It passes when 5% or fewer of the random results did as well.")}>
          {random && random.distribution.length > 0 && random.strategy_return.value !== null ? (() => {
            const own = random.strategy_return.value;
            return (
              <Histogram bins={random.distribution} format={rate} highlight={({ low }) => compareDecimal(low, own) >= 0}
                marks={[{ value: own, text: signedPercent(own), label: t("이 전략", "This strategy"), kind: "own" }, ...(random.random_median.value ? [{ value: random.random_median.value, label: t("무작위의 가운데", "Middle of random"), kind: "reference" as const }] : [])]}
                label={t(`무작위로 산 ${count(random.draws)}번의 총수익 분포. 전략은 ${signedPercent(own)}, 상위 ${random.p_value.value ? percent(random.p_value.value, 1) : "—"}`, `Total returns of ${count(random.draws)} random runs. The strategy made ${signedPercent(own)}, top ${random.p_value.value ? percent(random.p_value.value, 1) : "—"}`)}
                describe={(bin) => t(`${rate(bin.low)} ~ ${rate(bin.high)}: ${count(bin.count)}번`, `${rate(bin.low)} to ${rate(bin.high)}: ${count(bin.count)} runs`)}
                note={(picks?.modelled_return?.value ? `${t(`전략 수익은 실제 계좌의 값입니다. 무작위 결과는 소수점 주식으로 계산했고, 전략을 같은 방식으로 계산한 값(${rate(picks.modelled_return.value)})과 실제 계좌의 차이를 무작위 쪽에도 똑같이 반영했습니다.`, `The strategy return is the account's own. The random runs use fractional shares, and the gap between that method (${rate(picks.modelled_return.value)}) and the account is applied to them as well.`)} ` : "") + t(`무작위 ${count(random.draws)}번의 총수익. 색칠한 쪽이 전략만큼 번 무작위입니다. 90%는 ${rangeText({ ...random.random_median, low: random.random_low.value, high: random.random_high.value }, rate) ?? "—"}.`, `Total return of ${count(random.draws)} random runs. The colored part did better than the strategy. 90% fall in ${rangeText({ ...random.random_median, low: random.random_low.value, high: random.random_high.value }, rate) ?? "—"}.`)} />
            );
          })() : <p className="text-sm text-muted-foreground">{random ? random.reasons.map((reason) => missingText(reason, t)).join(". ") : t("정한 비중으로 늘 보유하는 전략이라 무작위로 옮길 날이 없습니다. 아래 보유 비교를 보세요.", "It always holds a fixed mix, so there are no days to move. See the comparison with holding.")}</p>}
        </TrustItem>

        {result.concentration && <TrustItem title={checkTitle("concentration", t)} status={status("concentration")} question={t("가장 좋은 거래나 며칠이 없었어도 벌었을까?", "Would it have earned without its best trade or best few days?")}
          method={t("거래마다 번 돈을 더해 가장 큰 1건의 몫을 봅니다. 아직 들고 있는 종목은 마지막 종가로 계산합니다. 그 1건을 빼고 이익이 없으면 실패, 이익의 절반을 넘으면 약함입니다. 며칠을 뺀 값은 참고용이며 판정에 쓰지 않습니다.", "It adds up what each trade earned and looks at the largest one. A position still held counts at the last close. No profit without that trade is a fail, and more than half of the profit is weak. The figure without the best days is for reading only.")}>
          <ProfitSources concentration={result.concentration} total={costs.returns[0] ?? null} currency={summary.assumptions.currency} />
        </TrustItem>}

        <TrustItem title={checkTitle("holding", t)} status={status("holding")} question={t("같은 돈을 그냥 들고 있었다면 더 벌었을까?", "Would the same money, simply held, have earned more?")}
          method={t("전략이 평소에 투자한 비중만큼 같은 종목을 매일 들고 있었다고 계산합니다. 전체 기간과 안 본 기간을 따로 보고 나쁜 쪽으로 판정합니다. 더 벌고, 샤프가 1.2배 이상이고, 낙폭이 1.25배를 넘지 않아야 통과입니다. 더 벌기만 했거나, 샤프가 1.2배 이상이거나, 낙폭이 0.8배 이하면 약함입니다. 비중 고정 포트폴리오는 같은 비중으로 한 번 사서 둔 것과 비교합니다.", "It holds the same symbols every day at the strategy's average exposure. The full and the unseen period are graded separately and the worse one counts. A pass earns more, with a Sharpe ratio of at least 1.2 times and a fall of at most 1.25 times the held one. Earning more alone, 1.2 times the Sharpe ratio, or 0.8 times the fall is weak. A fixed-weight portfolio is compared with buying the same mix once.")}>
          {holding ? <HoldingTable numbers={holding.numbers} /> : <p className="text-sm text-muted-foreground">{t("서버가 이 비교를 보내지 않았습니다.", "The server did not send this comparison.")}</p>}
        </TrustItem>

        <TrustItem title={checkTitle("reshuffle", t)} status={status("reshuffle")} question={t("같은 날들이 다르게 이어졌어도 벌었을까?", "Would the same days in another order have made money?")}
          method={t(`실제 수익률을 ${bootstrap.block}일 묶음으로 뽑아 이어 붙여 다른 순서의 기록을 만듭니다. 과거에 없던 종류의 날은 나오지 않습니다. 손실로 끝나는 비율이 20% 이하면 통과입니다.`, `It draws blocks of ${bootstrap.block} real days and joins them into other histories. Days unlike the past never appear. It passes when 20% or fewer end in a loss.`)}>
          {bootstrap.distribution.length > 0 && bootstrap.losing_share.value !== null ? (
            <Histogram bins={bootstrap.distribution} format={rate} highlight={({ high }) => decimalSign(high) <= 0}
              marks={summary.headline.cagr.value ? [{ value: summary.headline.cagr.value, text: signedPercent(summary.headline.cagr.value), label: t("실제 기록", "Actual record"), kind: "own" }] : []}
              label={t(`다시 섞은 ${count(bootstrap.draws)}번의 연 수익률 분포. ${percent(bootstrap.losing_share.value, 1)}가 손실`, `Yearly returns of ${count(bootstrap.draws)} reshuffled histories. ${percent(bootstrap.losing_share.value, 1)} lost money`)}
              describe={(bin) => t(`연 ${rate(bin.low)} ~ ${rate(bin.high)}: ${count(bin.count)}번`, `${rate(bin.low)} to ${rate(bin.high)} a year: ${count(bin.count)}`)}
              note={t(`다시 섞은 ${count(bootstrap.draws)}번의 연 수익률. 색칠한 쪽이 손실로 끝난 ${percent(bootstrap.losing_share.value, 1)}입니다. 90%는 ${rangeText(bootstrap.cagr, rate) ?? "—"}.`, `Yearly return of ${count(bootstrap.draws)} reshuffled histories. The colored ${percent(bootstrap.losing_share.value, 1)} ended in a loss. 90% fall in ${rangeText(bootstrap.cagr, rate) ?? "—"}.`)} />
          ) : <p className="text-sm text-muted-foreground">{missingText(bootstrap.losing_share.missing_reason ?? bootstrap.reasons[0], t)}</p>}
        </TrustItem>

        <TrustItem title={checkTitle("costs", t)} status={status("costs")} question={t("수수료와 슬리피지가 예상보다 크면 어떻게 될까?", "What if commission and slippage are higher than expected?")}
          method={t("수수료와 슬리피지만 2배, 3배로 올려 처음부터 다시 거래시킵니다. 세금은 그대로입니다. 2배에서도 벌면 통과입니다.", "It trades again from the start with commission and slippage doubled and tripled. Taxes stay. It passes when double costs still leave a profit.")}>
          <table className="w-full text-sm">
            <tbody>
              {costs.multiples.map((multiple, index) => {
                const stat = costs.returns[index];
                const value = stat?.value ?? null;
                const width = value === null || largest === 0 ? 0 : (Math.abs(Number(value)) / largest) * 50;
                return (
                  <tr key={multiple}>
                    <th scope="row" className="w-20 py-1 text-left text-xs font-normal whitespace-nowrap text-muted-foreground">{t(`비용 ${roundDecimal(multiple, 1)}배`, `${roundDecimal(multiple, 1)}× costs`)}</th>
                    <td className="py-1"><span aria-hidden className="relative block h-3 before:absolute before:inset-y-0 before:left-1/2 before:border-l before:border-border-strong">
                      <span className={`absolute h-full ${value !== null && decimalSign(value) < 0 ? "right-1/2 rounded-l-sm bg-chart-3" : "left-1/2 rounded-r-sm bg-chart-1"}`} style={{ width: `${width}%` }} />
                    </span></td>
                    <td className={`sl-tabular w-24 py-1 text-right font-medium ${directionClass(value)}`}>{value === null ? missingText(stat?.missing_reason, t) : signedPercent(value)}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
          <p className="text-xs text-muted-foreground">{t(`총수익, 끝난 거래 ${summary.headline.closed_trades}회 기준.`, `Total return over ${summary.headline.closed_trades} closed trades.`)} {costs.break_even_multiple.value
            ? t(`비용이 ${roundDecimal(costs.break_even_multiple.value, 1)}배가 되면 수익이 0이 됩니다.`, `The profit is gone at ${roundDecimal(costs.break_even_multiple.value, 1)} times the costs.`)
            : `${missingText(costs.break_even_multiple.missing_reason, t)}.`}</p>
        </TrustItem>
        {children}
      </div>
    </section>
  );
}

/** The total return as it was, and what is left of it without its best trade and its best days. */
function ProfitSources({ concentration: found, total, currency }: { concentration: NonNullable<ValidationResult["concentration"]>; total: QuantStat | null; currency: Currency }) {
  const t = useCopy();
  const { locale } = useI18n();
  const { best_trade: best } = found;
  const rows: [string, QuantStat | null][] = [
    [t("그대로", "As it was"), total],
    [t("가장 좋은 거래 1건 빼면", "Without the best trade"), found.return_without_best_trade],
    [t(`가장 좋은 ${found.best_days}일 빼면`, `Without the best ${found.best_days} days`), found.return_without_best_days],
  ];
  return (
    <div className="space-y-1.5">
      <table className="sl-tabular w-full text-sm"><tbody>
        {rows.map(([label, stat]) => (
          <tr key={label} className="border-b border-border last:border-0">
            <th scope="row" className="py-1 text-left text-xs font-normal text-muted-foreground">{label}</th>
            <td className={`py-1 text-right font-medium ${directionClass(stat?.value ?? null)}`}>{stat?.value ? signedPercent(stat.value) : missingText(stat?.missing_reason, t)}</td>
          </tr>
        ))}
      </tbody></table>
      {best && <p className="text-xs text-muted-foreground">{t(
        `가장 좋은 거래: ${best.symbol.split(":").pop()}, ${best.opened} ~ ${best.closed ?? "보유 중"}, ${formatAmount(best.pnl, currency, locale)}. 거래 ${found.trades}건을 합친 순이익은 ${formatAmount(found.net_profit, currency, locale)}입니다.`,
        `Best trade: ${best.symbol.split(":").pop()}, ${best.opened} to ${best.closed ?? "now"}, ${formatAmount(best.pnl, currency, locale)}. All ${found.trades} trades together made ${formatAmount(found.net_profit, currency, locale)}.`)}</p>}
    </div>
  );
}

function HoldingTable({ numbers: n }: { numbers: QuantCheck["numbers"] }) {
  const t = useCopy();
  const cell = (raw: string | undefined, format: (value: string) => string) => raw === undefined ? "—" : format(raw);
  const groups = [
    { name: t("전체 기간", "Full period"), prefix: "" },
    { name: t("안 본 기간", "Unseen period"), prefix: "unseen_" },
  ];
  const columns: { header: string; key: string; format: (raw: string) => string; better: "more" | "less" }[] = [
    { header: t("연 수익률", "Yearly return"), key: "cagr", format: (raw) => signedPercent(raw), better: "more" },
    { header: t("샤프", "Sharpe"), key: "sharpe", format: (raw) => roundDecimal(raw, 2), better: "more" },
    { header: t("최대 낙폭", "Largest fall"), key: "max_drawdown", format: (raw) => fallText(raw), better: "less" },
  ];
  const wins = (own: string | undefined, held: string | undefined, better: "more" | "less") =>
    own !== undefined && held !== undefined && compareDecimal(own, held) === (better === "more" ? 1 : -1);
  return (
    <div className="space-y-1.5">
      <table className="sl-tabular w-full text-sm">
        <thead><tr className="border-b border-border text-xs text-muted-foreground">
          <th scope="col" className="py-1 text-left font-normal">{t("굵은 쪽이 나음", "Better one in bold")}</th>
          {columns.map(({ header, key }) => <th key={key} scope="col" className="py-1 text-right font-normal">{header}</th>)}
        </tr></thead>
        {groups.map(({ name, prefix }) => (
          <tbody key={prefix} className="border-b border-border last:border-0">
            {[{ who: t("전략", "Strategy"), mine: "", other: "held_" }, { who: t("보유", "Holding"), mine: "held_", other: "" }].map(({ who, mine, other }) => (
              <tr key={mine}>
                <th scope="row" className="py-1 text-left font-normal"><span className="text-xs text-muted-foreground">{name}</span> {who}</th>
                {columns.map(({ key, format, better }) => {
                  const own = n[`${prefix}${mine}${key}`];
                  return <td key={key} className={`py-1 text-right ${wins(own, n[`${prefix}${other}${key}`], better) ? "font-semibold" : "text-muted-foreground"}`}>{cell(own, format)}</td>;
                })}
              </tr>
            ))}
          </tbody>
        ))}
      </table>
      <p className="text-xs text-muted-foreground">{t(`보유는 전략의 평균 투자 비중 ${cell(n.exposure, (raw) => percent(raw, 1))}로 매일 들고 있는 경우입니다.`, `Holding keeps the strategy's average exposure of ${cell(n.exposure, (raw) => percent(raw, 1))} every day.`)}</p>
    </div>
  );
}
