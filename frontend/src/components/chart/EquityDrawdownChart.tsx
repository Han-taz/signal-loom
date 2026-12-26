"use client";

import {
  AreaSeries, createChart, LineSeries, LineStyle, PriceScaleMode,
  type IChartApi, type IPrimitivePaneRenderer, type ISeriesApi, type ISeriesPrimitive, type SeriesAttachedParameter, type Time,
} from "lightweight-charts";
import { useEffect, useMemo, useRef, useState } from "react";

import { CHART_FONT, readChartColors } from "@/components/chart/chart-theme";
import { drawdowns, type EquityPoint } from "@/components/chart/equity";
import { useCopy, useI18n } from "@/design-system/i18n";
import { useSignalLoomTheme } from "@/design-system/theme-provider";
import { formatAmount, roundDecimal, signedPercent } from "@/lib/format";
import type { Currency } from "@/lib/schemas";

export interface EquityLine {
  id: string;
  label: string;
  /** Oldest first, one point per date. */
  points: readonly EquityPoint[];
  /** Strategies are solid. Benchmarks are dashed, so color never tells them apart alone. */
  kind: "strategy" | "benchmark";
}

interface EquityDrawdownChartProps {
  /** Accessible summary: what, which period, and how it ended. */
  label: string;
  /** The first line is the one whose drawdown is drawn. */
  lines: readonly [EquityLine, ...EquityLine[]];
  /** Null for lines that all start at 100 instead of holding money. */
  currency: Currency | null;
  /** First date of the unseen period. Everything from here on is shaded and named. */
  unseenFrom?: string;
  /** Long periods should stay on, or early years look flat. */
  log?: boolean;
  height?: number;
}

/** Strategies after the first keep these places, and the last one is left for benchmarks. */
const SWATCHES = ["border-chart-1", "border-chart-2", "border-chart-3", "border-chart-4"] as const;
/** Benchmarks differ by dash as well: the first is dashed, the second dotted. */
function lineLook(lines: readonly EquityLine[], index: number): { slot: number; dash: "solid" | "dashed" | "dotted" } {
  if (lines[index]?.kind !== "benchmark") return { slot: (index + SWATCHES.length - 1) % SWATCHES.length, dash: "solid" };
  const nth = lines.slice(0, index).filter(({ kind }) => kind === "benchmark").length;
  return nth === 0 ? { slot: 3, dash: "dashed" } : { slot: 0, dash: "dotted" };
}
const DASH = { solid: LineStyle.Solid, dashed: LineStyle.Dashed, dotted: LineStyle.Dotted } as const;

type DrawTarget = Parameters<IPrimitivePaneRenderer["draw"]>[0];

/** Shades from a date to the right edge and draws a line at its start. */
class UnseenShade implements ISeriesPrimitive<Time> {
  private attachment: SeriesAttachedParameter<Time> | null = null;
  constructor(private readonly from: string, private readonly colors: { fill: string; line: string }) {}
  attached(attachment: SeriesAttachedParameter<Time>): void { this.attachment = attachment; }
  detached(): void { this.attachment = null; }
  paneViews() {
    return [{
      zOrder: () => "bottom" as const,
      renderer: () => ({
        draw: (target: DrawTarget) => {
          const x = this.attachment?.chart.timeScale().timeToCoordinate(this.from);
          if (x === null || x === undefined) return;
          target.useBitmapCoordinateSpace(({ context, bitmapSize, horizontalPixelRatio }) => {
            context.fillStyle = this.colors.fill;
            context.fillRect(x * horizontalPixelRatio, 0, bitmapSize.width - x * horizontalPixelRatio, bitmapSize.height);
            context.fillStyle = this.colors.line;
            context.fillRect(x * horizontalPixelRatio, 0, horizontalPixelRatio, bitmapSize.height);
          });
        },
      }),
    }];
  }
}

/** Equity above, drawdown below, on one time axis. */
export function EquityDrawdownChart({ label, lines, currency, unseenFrom, log = true, height = 320 }: EquityDrawdownChartProps) {
  const t = useCopy();
  const { locale } = useI18n();
  const { theme, marketPalette } = useSignalLoomTheme();
  const container = useRef<HTMLDivElement>(null);
  const [hovered, setHovered] = useState<string | null>(null);
  const main = lines[0];
  const falls = useMemo(() => drawdowns(main.points), [main.points]);

  useEffect(() => {
    if (!container.current) return;
    const colors = readChartColors();
    const chart: IChartApi = createChart(container.current, {
      autoSize: true,
      layout: { attributionLogo: true, fontFamily: CHART_FONT, fontSize: 11, background: { color: colors.surface }, textColor: colors.text, panes: { separatorColor: colors.border, enableResize: false } },
      grid: { vertLines: { color: colors.grid }, horzLines: { color: colors.grid } },
      rightPriceScale: { borderColor: colors.border, minimumWidth: 80 },
      timeScale: { borderColor: colors.border, minBarSpacing: 0.05 },
      localization: { dateFormat: "yyyy-MM-dd", locale },
      crosshair: { vertLine: { color: colors.muted, labelBackgroundColor: colors.ink }, horzLine: { color: colors.muted, labelBackgroundColor: colors.ink } },
    });
    const drawn: ISeriesApi<"Line">[] = lines.map((line, index) => {
      const { slot, dash } = lineLook(lines, index);
      const series = chart.addSeries(LineSeries, {
        color: index === 0 ? colors.ink : colors.lines[slot],
        lineWidth: index === 0 || dash !== "solid" ? 2 : 1, lineStyle: DASH[dash],
        priceLineVisible: false, lastValueVisible: index === 0, crosshairMarkerVisible: false,
        priceFormat: { type: "custom", minMove: 1, formatter: (value: number) => value.toLocaleString("en-US", { maximumFractionDigits: 0 }) },
      });
      series.setData(line.points.map(({ date, value }) => ({ time: date, value: Number(value) })));
      return series;
    });
    drawn[0]?.priceScale().applyOptions({ mode: log ? PriceScaleMode.Logarithmic : PriceScaleMode.Normal });
    const fall = chart.addSeries(AreaSeries, {
      lineColor: colors.text, topColor: `${colors.text}10`, bottomColor: `${colors.text}55`, lineWidth: 1, priceLineVisible: false, lastValueVisible: false,
      priceFormat: { type: "custom", minMove: 0.0001, formatter: (value: number) => `${(value * 100).toFixed(1)}%` },
    }, 1);
    // Panes share the scale options they start with, and a drawdown has no logarithm.
    fall.priceScale().applyOptions({ mode: PriceScaleMode.Normal });
    fall.setData(falls.map(({ date, value }) => ({ time: date, value: Number(value) })));
    if (unseenFrom) {
      const shade = { fill: `${colors.lines[1]}14`, line: colors.lines[1] };
      drawn[0]?.attachPrimitive(new UnseenShade(unseenFrom, shade));
      fall.attachPrimitive(new UnseenShade(unseenFrom, shade));
    }
    chart.panes()[0]?.setStretchFactor(3);
    chart.panes()[1]?.setStretchFactor(1);
    chart.timeScale().fitContent();
    chart.subscribeCrosshairMove(({ time }) => setHovered(typeof time === "string" ? time : null));
    return () => chart.remove();
    // The palette is read from the document, so a theme change has to redraw.
  }, [falls, lines, locale, log, marketPalette, theme, unseenFrom]);

  const date = hovered ?? main.points.at(-1)?.date;
  const fallNow = falls.find((point) => point.date === date);
  return (
    <figure className="min-w-0">
      <figcaption className="sl-tabular flex flex-wrap items-center gap-x-3 gap-y-0.5 px-1 pb-1 text-xs">
        <span className="text-muted-foreground">{date ?? "—"}</span>
        {lines.map((line, index) => {
          const value = line.points.find((point) => point.date === date)?.value;
          const { slot, dash } = lineLook(lines, index);
          const stroke = dash === "dashed" ? "border-dashed" : dash === "dotted" ? "border-dotted" : "";
          return (
            <span key={line.id} className="inline-flex items-center gap-1">
              <span aria-hidden className={`w-4 border-t-2 ${stroke} ${index === 0 ? "border-foreground" : SWATCHES[slot]}`} />
              <span className="text-muted-foreground">{line.label}</span> {value ? currency ? formatAmount(value, currency, locale) : roundDecimal(value, 2) : "—"}
            </span>
          );
        })}
        <span><span className="text-muted-foreground">{t("고점 대비", "Drawdown")}</span> {fallNow ? signedPercent(fallNow.value) : "—"}</span>
        {unseenFrom && <span className="text-signal">{t(`${unseenFrom}부터 안 본 기간`, `Unseen from ${unseenFrom}`)}</span>}
      </figcaption>
      <div ref={container} role="img" aria-label={label} style={{ height }} />
    </figure>
  );
}
