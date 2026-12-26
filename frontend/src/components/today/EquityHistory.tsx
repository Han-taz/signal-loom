"use client";

import { useMemo, useState, type KeyboardEvent, type PointerEvent } from "react";

import { useCopy, useI18n } from "@/design-system/i18n";
import type { AccountHistory } from "@/lib/account-history";
import { changeFraction, compareDecimal, formatAmount, signedPercent } from "@/lib/format";

interface Slot { date: string; equity: string | null; isFinal: boolean }

/** One slot per trading day, in order. A day without a reading keeps its place and stays empty. */
export function historySlots({ points, missing_dates }: Pick<AccountHistory, "points" | "missing_dates">): Slot[] {
  return [
    ...points.map(({ date, equity, is_final }) => ({ date, equity, isFinal: is_final })),
    ...missing_dates.map((date) => ({ date, equity: null, isFinal: true })),
  ].sort((a, b) => a.date.localeCompare(b.date));
}

/** Runs of neighbouring days with a value. The line is drawn once per run, so it breaks at a gap. */
export function unbrokenRuns(slots: readonly Slot[]): { index: number; equity: string }[][] {
  const runs: { index: number; equity: string }[][] = [];
  let open = false;
  slots.forEach(({ equity }, index) => {
    if (equity === null) {
      open = false;
      return;
    }
    if (!open) runs.push([]);
    open = true;
    runs.at(-1)?.push({ index, equity });
  });
  return runs;
}

const WIDTH = 1000;
const HEIGHT = 200;

/** Daily equity since the app was installed. Pixels use floats, the readout uses the exact value. */
export function EquityHistory({ history }: { history: AccountHistory }) {
  const { locale } = useI18n();
  const t = useCopy();
  const slots = useMemo(() => historySlots(history), [history]);
  const runs = useMemo(() => unbrokenRuns(slots), [slots]);
  const [picked, setPicked] = useState<number | null>(null);
  const { currency } = history;
  const values = history.points.map(({ equity }) => equity);
  const first = history.points[0];
  const last = history.points.at(-1);

  if (!first || !last) {
    return <p className="py-6 text-center text-sm text-muted-foreground">{t("아직 기록이 없습니다. 계좌를 처음 읽은 날부터 쌓입니다.", "No history yet. It starts on the day the account is first read.")}</p>;
  }
  if (history.points.length < 2) {
    return (
      <p className="py-6 text-center text-sm text-muted-foreground">
        {t(`${first.date}부터 기록합니다. 다음 거래일부터 선이 생깁니다. 이전 자산은 알 수 없습니다.`, `Recording since ${first.date}. The line starts on the next trading day. Earlier values are not known.`)}
      </p>
    );
  }

  const low = values.reduce((min, value) => compareDecimal(value, min) < 0 ? value : min);
  const high = values.reduce((max, value) => compareDecimal(value, max) > 0 ? value : max);
  const span = Number(high) - Number(low) || 1;
  const x = (index: number) => (index / (slots.length - 1)) * WIDTH;
  const y = (equity: string) => 8 + (1 - (Number(equity) - Number(low)) / span) * (HEIGHT - 16);
  const shown = picked === null ? null : slots[picked];
  const reading = shown ?? { date: last.date, equity: last.equity, isFinal: last.is_final };
  const change = reading.equity === null ? null : changeFraction(reading.equity, first.equity);

  function point(event: PointerEvent<SVGSVGElement>) {
    const box = event.currentTarget.getBoundingClientRect();
    const share = Math.min(1, Math.max(0, (event.clientX - box.left) / box.width));
    setPicked(Math.round(share * (slots.length - 1)));
  }
  function step(event: KeyboardEvent) {
    const by = event.key === "ArrowRight" ? 1 : event.key === "ArrowLeft" ? -1 : 0;
    if (!by) return;
    event.preventDefault();
    setPicked((current) => Math.min(slots.length - 1, Math.max(0, (current ?? slots.length - 1) + by)));
  }

  return (
    <figure className="min-w-0">
      <figcaption className="sl-tabular flex flex-wrap items-baseline gap-x-2 text-xs" aria-live="polite">
        <span className="text-muted-foreground">{reading.date}{reading.isFinal ? "" : t(" 장중", " before close")}</span>
        <span className="text-sm font-semibold">{reading.equity === null ? t("읽지 못한 날", "Not read") : formatAmount(reading.equity, currency, locale)}</span>
        {change !== null && <span className="text-muted-foreground">{t(`${first.date} 대비 `, `since ${first.date} `)}{signedPercent(change)}</span>}
      </figcaption>
      <div className="mt-1 grid grid-cols-[minmax(0,1fr)_auto] gap-x-2">
        <svg role="img" tabIndex={0} data-testid="equity-history" viewBox={`0 0 ${WIDTH} ${HEIGHT}`} preserveAspectRatio="none"
          className="h-32 w-full touch-pan-y border-b border-border outline-offset-2 focus-visible:outline-2 focus-visible:outline-ring"
          aria-label={t(`${first.date}부터 ${last.date}까지 자산. 최저 ${formatAmount(low, currency, locale)}, 최고 ${formatAmount(high, currency, locale)}. 좌우 화살표로 날짜를 옮깁니다.`,
            `Equity from ${first.date} to ${last.date}. Lowest ${formatAmount(low, currency, locale)}, highest ${formatAmount(high, currency, locale)}. Arrow keys move the date.`)}
          onPointerMove={point} onPointerLeave={() => setPicked(null)} onKeyDown={step} onBlur={() => setPicked(null)}>
          {slots.map(({ date, equity }, index) => equity === null && (
            <rect key={date} data-gap={date} x={x(index - 0.5)} width={WIDTH / (slots.length - 1)} y={0} height={HEIGHT} fill="var(--sl-surface-muted)" />
          ))}
          {runs.map((run) => (
            // A run of one day has no length, so its round caps draw a dot.
            <polyline key={run[0]?.index} data-run fill="none" stroke="var(--sl-foreground)" strokeWidth={run.length === 1 ? 4 : 1.75} strokeLinecap="round" strokeLinejoin="round" vectorEffect="non-scaling-stroke"
              points={(run.length === 1 ? [...run, ...run] : run).map(({ index, equity }) => `${x(index).toFixed(1)},${y(equity).toFixed(1)}`).join(" ")} />
          ))}
          {picked !== null && <line x1={x(picked)} x2={x(picked)} y1={0} y2={HEIGHT} stroke="var(--sl-border-strong)" vectorEffect="non-scaling-stroke" />}
        </svg>
        <div className="sl-tabular flex flex-col justify-between text-right text-xs text-muted-foreground" aria-hidden>
          <span>{formatAmount(high, currency, locale)}</span><span>{formatAmount(low, currency, locale)}</span>
        </div>
        <div className="sl-tabular flex justify-between text-xs text-muted-foreground" aria-hidden><span>{first.date}</span><span>{last.date}</span></div>
      </div>
      <p className="mt-1.5 text-xs text-muted-foreground">
        {t("입금과 출금도 손익처럼 보입니다.", "Deposits and withdrawals look like gains and losses.")}
        {history.missing_dates.length > 0 && t(` 읽지 못한 거래일 ${history.missing_dates.length}일은 비워 두었습니다.`, ` ${history.missing_dates.length} trading days were not read and are left blank.`)}
      </p>
    </figure>
  );
}
