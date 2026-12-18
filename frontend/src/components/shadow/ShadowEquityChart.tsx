"use client";

import { Badge } from "@astryxdesign/core/Badge";
import { HStack } from "@astryxdesign/core/HStack";
import { Text } from "@astryxdesign/core/Text";
import { useState } from "react";

import { decimalSign, parseScaled, percent } from "@/lib/format";
import type { ShadowEntryView } from "@/lib/shadow-schemas";

interface ShadowEquityChartProps {
  entries: readonly ShadowEntryView[];
  benchmark: ShadowEntryView | null;
}

const SERIES_TOKENS = [
  "var(--sl-accent)",
  "var(--sl-profit)",
  "var(--sl-paper)",
  "var(--sl-backtest)",
  "var(--sl-loss)",
] as const;

interface ScaledSeries {
  readonly id: string;
  readonly label: string;
  readonly isBenchmark: boolean;
  readonly stroke: string;
  readonly points: readonly { timestampUtc: string; rawReturn: string; scaled: bigint }[];
}

function formatSignedPercent(rawFraction: string): string {
  const sign = decimalSign(rawFraction);
  const formatted = percent(rawFraction);
  return sign > 0 ? `+${formatted}` : formatted;
}

export function ShadowEquityChart({ entries, benchmark }: ShadowEquityChartProps) {
  const [cursorIndex, setCursorIndex] = useState<number | null>(null);

  const allSeries: ShadowEntryView[] = [
    ...entries,
    ...(benchmark ? [benchmark] : []),
  ].filter((item) => item.equity_curve.length > 0);

  if (allSeries.length === 0) {
    return (
      <div
        data-testid="shadow-chart-empty"
        className="sl-sparkline-box flex h-44 items-center justify-center p-4 text-center"
      >
        <Text size="sm" color="secondary">
          첫 번째 틱이 실행되면 모든 전략과 단순보유 기준선의 누적 수익률 곡선이 여기에 그려집니다.
        </Text>
      </div>
    );
  }

  // Collect unified sorted timeline across all series
  const timeSet = new Set<string>();
  for (const item of allSeries) {
    for (const pt of item.equity_curve) {
      timeSet.add(pt.timestamp_utc);
    }
  }
  const timeline = Array.from(timeSet).sort((a, b) => Date.parse(a) - Date.parse(b));
  const timeMs = timeline.map((iso) => Date.parse(iso));
  const firstMs = timeMs[0] ?? 0;
  const durationMs = (timeMs[timeMs.length - 1] ?? firstMs) - firstMs;

  // Normalize all net_return_pct decimals onto a common BigInt scale for exact projection
  let maxScale = 0;
  for (const item of allSeries) {
    for (const pt of item.equity_curve) {
      const parsed = parseScaled(pt.net_return_pct);
      if (parsed.scale > maxScale) {
        maxScale = parsed.scale;
      }
    }
  }

  const scaledSeries: ScaledSeries[] = [];
  let minVal = 0n;
  let maxVal = 0n;
  let hasBounds = false;

  let colorIdx = 0;
  for (const item of allSeries) {
    const stroke = item.is_benchmark
      ? "var(--sl-muted-foreground)"
      : SERIES_TOKENS[colorIdx++ % SERIES_TOKENS.length]!;
    const pts = item.equity_curve.map((pt) => {
      const parsed = parseScaled(pt.net_return_pct);
      const unit = parsed.value * 10n ** BigInt(maxScale - parsed.scale);
      if (!hasBounds) {
        minVal = unit;
        maxVal = unit;
        hasBounds = true;
      } else {
        if (unit < minVal) minVal = unit;
        if (unit > maxVal) maxVal = unit;
      }
      return {
        timestampUtc: pt.timestamp_utc,
        rawReturn: pt.net_return_pct,
        scaled: unit,
      };
    });
    scaledSeries.push({
      id: item.entry_id,
      label: item.workflow_name,
      isBenchmark: item.is_benchmark,
      stroke,
      points: pts,
    });
  }

  // Always include 0% baseline inside the y-axis domain
  if (0n < minVal) minVal = 0n;
  if (0n > maxVal) maxVal = 0n;
  const span = maxVal - minVal;

  const projectX = (iso: string): number => {
    const ms = Date.parse(iso);
    if (!durationMs) return 380;
    return 16 + ((ms - firstMs) * 728) / durationMs;
  };

  const projectY = (scaled: bigint): number => {
    if (span === 0n) return 110;
    const offset = maxVal - scaled;
    return 20 + Number((offset * 18000n) / span) / 100;
  };

  const zeroY = projectY(0n);
  const activeTime = cursorIndex !== null ? timeline[cursorIndex] ?? null : null;

  return (
    <section className="sl-tabular space-y-3" aria-label="Shadow Arena 누적 수익률 비교 차트">
      <HStack gap={2} wrap="wrap" align="center" justify="between">
        <HStack gap={2} wrap="wrap" align="center">
          {scaledSeries.map((series) => {
            const latest = series.points[series.points.length - 1];
            const sign = latest ? decimalSign(latest.rawReturn) : 0;
            return (
              <span
                key={series.id}
                className="inline-flex items-center gap-1.5 rounded-md border border-border bg-surface px-2 py-1 text-xs"
              >
                <span
                  aria-hidden="true"
                  className="inline-block h-0.5 w-4"
                  style={{
                    backgroundColor: series.isBenchmark ? "transparent" : series.stroke,
                    borderTop: series.isBenchmark ? `2px dashed ${series.stroke}` : undefined,
                  }}
                />
                <span className="font-medium text-foreground">{series.label}</span>
                {latest && (
                  <span
                    className={
                      sign > 0
                        ? "font-mono text-profit"
                        : sign < 0
                          ? "font-mono text-loss"
                          : "font-mono text-muted-foreground"
                    }
                  >
                    {formatSignedPercent(latest.rawReturn)}
                  </span>
                )}
              </span>
            );
          })}
        </HStack>
        <Badge variant="neutral" label="단순보유(점선) 대비" />
      </HStack>

      <div className="sl-sparkline-box relative p-2">
        <svg
          role="img"
          viewBox="0 0 760 220"
          preserveAspectRatio="none"
          className="h-56 w-full"
          aria-label="전략별 누적 수익률 및 단순보유 비교 곡선"
          onMouseLeave={() => setCursorIndex(null)}
        >
          {[20, 110, 200].map((y) => (
            <line
              key={y}
              x1="16"
              x2="744"
              y1={y}
              y2={y}
              stroke="var(--sl-border)"
              strokeDasharray="4 4"
            />
          ))}
          <line
            x1="16"
            x2="744"
            y1={zeroY}
            y2={zeroY}
            stroke="var(--sl-border-strong)"
            strokeWidth="1"
          />

          {scaledSeries.map((series) => {
            const coords = series.points
              .map((pt) => `${projectX(pt.timestampUtc)},${projectY(pt.scaled)}`)
              .join(" ");
            return (
              <g key={series.id} data-testid={series.isBenchmark ? "shadow-line-benchmark" : `shadow-line-${series.id}`}>
                <polyline
                  fill="none"
                  stroke={series.stroke}
                  strokeWidth={series.isBenchmark ? "2" : "2.6"}
                  strokeDasharray={series.isBenchmark ? "6 4" : undefined}
                  strokeLinecap="round"
                  strokeLinejoin="round"
                  points={coords}
                />
                {series.points.map((pt) => (
                  <circle
                    key={`${series.id}-${pt.timestampUtc}`}
                    cx={projectX(pt.timestampUtc)}
                    cy={projectY(pt.scaled)}
                    r={activeTime === pt.timestampUtc ? 4.5 : 2}
                    fill={series.stroke}
                  />
                ))}
              </g>
            );
          })}

          {timeline.map((iso, idx) => {
            const x = projectX(iso);
            const prevX = idx > 0 ? projectX(timeline[idx - 1]!) : 0;
            const nextX = idx < timeline.length - 1 ? projectX(timeline[idx + 1]!) : 760;
            const start = idx === 0 ? 0 : (prevX + x) / 2;
            const end = idx === timeline.length - 1 ? 760 : (x + nextX) / 2;
            return (
              <g key={iso}>
                {cursorIndex === idx && (
                  <line
                    x1={x}
                    x2={x}
                    y1="10"
                    y2="210"
                    stroke="var(--sl-border-strong)"
                    strokeDasharray="3 3"
                  />
                )}
                <rect
                  x={start}
                  width={Math.max(4, end - start)}
                  height="220"
                  fill="transparent"
                  tabIndex={0}
                  aria-label={`${iso.slice(0, 10)} 수익률 시점`}
                  onMouseEnter={() => setCursorIndex(idx)}
                  onFocus={() => setCursorIndex(idx)}
                  onBlur={() => setCursorIndex(null)}
                />
              </g>
            );
          })}
        </svg>

        {activeTime !== null && (
          <div
            role="tooltip"
            className="pointer-events-none absolute top-2 right-3 space-y-1 rounded-lg border border-border-strong bg-surface p-2.5 text-xs shadow-md"
          >
            <div className="font-semibold text-foreground">{activeTime.slice(0, 10)}</div>
            {scaledSeries.map((series) => {
              const pt = series.points.find((item) => item.timestampUtc === activeTime);
              if (!pt) return null;
              return (
                <div key={series.id} className="flex items-center justify-between gap-3">
                  <span className="text-muted-foreground">{series.label}</span>
                  <span className="font-mono font-semibold text-foreground">
                    {formatSignedPercent(pt.rawReturn)}
                  </span>
                </div>
              );
            })}
          </div>
        )}
      </div>

      <div className="flex justify-between text-xs text-muted-foreground">
        <span>{timeline[0]?.slice(0, 10)}</span>
        <span>{timeline[timeline.length - 1]?.slice(0, 10)}</span>
      </div>
    </section>
  );
}
