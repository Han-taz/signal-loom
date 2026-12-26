import { z } from "zod";

import type { ChartBar } from "@/components/chart/chart-data";
import { bollinger, macd, rsi, settlingBars, sma, type Series } from "@/lib/indicators";

const Period = z.number().int().min(2).max(240);

export const StudySettingsSchema = z.object({
  averages: z.object({ on: z.boolean(), periods: z.tuple([Period, Period, Period]) }),
  bollinger: z.object({ on: z.boolean(), period: Period }),
  rsi: z.object({ on: z.boolean(), period: Period }),
  macd: z.object({ on: z.boolean(), fast: Period }),
  log: z.boolean(),
});
export type StudySettings = z.infer<typeof StudySettingsSchema>;

export const INITIAL_STUDIES: StudySettings = {
  averages: { on: true, periods: [20, 60, 120] },
  bollinger: { on: false, period: 20 },
  rsi: { on: true, period: 14 },
  macd: { on: false, fast: 12 },
  log: false,
};

export interface ChartStudies {
  averages: { period: number; values: Series }[];
  bollinger: { period: number; middle: Series; upper: Series; lower: Series } | null;
  rsi: { period: number; values: Series } | null;
  macd: { fast: number; line: Series; signal: Series; histogram: Series } | null;
}

export function computeStudies(bars: readonly ChartBar[], settings: StudySettings): ChartStudies {
  const closes = bars.map(({ close }) => Number(close));
  return {
    averages: settings.averages.on
      ? [...new Set(settings.averages.periods)].map((period) => ({ period, values: sma(closes, period) })) : [],
    bollinger: settings.bollinger.on ? { period: settings.bollinger.period, ...bollinger(closes, settings.bollinger.period) } : null,
    rsi: settings.rsi.on ? { period: settings.rsi.period, values: rsi(closes, settings.rsi.period) } : null,
    macd: settings.macd.on ? { fast: settings.macd.fast, ...macd(closes, settings.macd.fast) } : null,
  };
}

/** Bars the indicators need before the first visible one. */
export function warmupPeriod(settings: StudySettings): number {
  return Math.max(
    20,
    ...(settings.averages.on ? settings.averages.periods : []),
    settings.bollinger.on ? settings.bollinger.period : 0,
    settings.rsi.on ? settlingBars("rsi", settings.rsi.period) : 0,
    settings.macd.on ? settlingBars("macd", settings.macd.fast) : 0,
  );
}
