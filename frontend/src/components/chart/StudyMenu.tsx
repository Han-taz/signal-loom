"use client";

import { SlidersHorizontal } from "lucide-react";
import { useState, type ReactNode } from "react";

import type { StudySettings } from "@/components/chart/studies";
import { Input, Menu } from "@/components/ui";
import { useCopy } from "@/design-system/i18n";

/** Applies a whole number from 2 to 240 as it is typed. Anything else waits for a valid value. */
function PeriodInput({ label, value, onChange }: { label: string; value: number; onChange: (value: number) => void }) {
  const [text, setText] = useState(String(value));
  const parsed = /^\d+$/.test(text) ? Number(text) : NaN;
  const valid = parsed >= 2 && parsed <= 240;
  return (
    <Input aria-label={label} aria-invalid={!valid} inputMode="numeric" value={text} className={`sl-tabular h-7 w-14 px-1.5 text-right ${valid ? "" : "border-warning-border"}`}
      onChange={({ target }) => {
        setText(target.value);
        const next = /^\d+$/.test(target.value) ? Number(target.value) : NaN;
        if (next >= 2 && next <= 240) onChange(next);
      }} onBlur={() => { if (!valid) setText(String(value)); }} />
  );
}

export function StudyMenu({ settings, onChange }: { settings: StudySettings; onChange: (settings: StudySettings) => void }) {
  const t = useCopy();
  const { averages, bollinger, rsi, macd } = settings;
  const periodName = t("기간", "period");
  const setAverage = (index: 0 | 1 | 2, value: number) => {
    const periods: StudySettings["averages"]["periods"] = [...averages.periods];
    periods[index] = value;
    onChange({ ...settings, averages: { ...averages, periods } });
  };
  const row = (label: string, on: boolean, toggle: (on: boolean) => void, periods: ReactNode) => (
    <div className="flex h-8 items-center gap-2">
      <label className="flex flex-1 items-center gap-2 text-sm whitespace-nowrap">
        <input type="checkbox" checked={on} onChange={({ target }) => toggle(target.checked)} className="size-4 accent-accent" />{label}
      </label>
      {periods}
    </div>
  );
  return (
    <Menu label={<><SlidersHorizontal size={13} aria-hidden />{t("지표", "Indicators")}</>} className="w-80 max-w-[calc(100vw-2rem)]">
      {row(t("이동평균", "Moving averages"), averages.on, (on) => onChange({ ...settings, averages: { ...averages, on } }), ([0, 1, 2] as const).map((index) => (
        <PeriodInput key={index} label={`${t("이동평균", "Moving average")} ${index + 1} ${periodName}`} value={averages.periods[index]} onChange={(value) => setAverage(index, value)} />
      )))}
      {row(t("볼린저 밴드", "Bollinger bands"), bollinger.on, (on) => onChange({ ...settings, bollinger: { ...bollinger, on } }),
        <PeriodInput label={`${t("볼린저", "Bollinger")} ${periodName}`} value={bollinger.period} onChange={(period) => onChange({ ...settings, bollinger: { ...bollinger, period } })} />)}
      {row("RSI", rsi.on, (on) => onChange({ ...settings, rsi: { ...rsi, on } }),
        <PeriodInput label={`RSI ${periodName}`} value={rsi.period} onChange={(period) => onChange({ ...settings, rsi: { ...rsi, period } })} />)}
      {row("MACD", macd.on, (on) => onChange({ ...settings, macd: { ...macd, on } }),
        <PeriodInput label={`MACD ${t("빠른", "fast")} ${periodName}`} value={macd.fast} onChange={(fast) => onChange({ ...settings, macd: { ...macd, fast } })} />)}
      <p className="mt-2 border-t border-border pt-2 text-xs text-muted-foreground">
        {t("전략 조건과 같은 계산식입니다. MACD는 빠른 기간에 맞춰 느린 기간과 신호 기간이 정해집니다.", "Same formulas as strategy conditions. MACD's slow and signal periods follow the fast one.")}
      </p>
    </Menu>
  );
}
