"use client";

import { useState } from "react";

import { formatMoney, parseScaled } from "@/lib/format";
import type { CounterfactualPoint } from "@/lib/receipt-schemas";
import type { Currency } from "@/lib/schemas";

interface ParallelEquityChartProps {
  actualCurve: readonly CounterfactualPoint[];
  counterfactualCurve: readonly CounterfactualPoint[];
  currency: Currency;
  locale?: "ko" | "en";
}

function projectDualSeries(
  actualValues: readonly string[],
  counterfactualValues: readonly string[],
): {
  actualY: number[];
  counterfactualY: number[];
  minRaw: string;
  maxRaw: string;
} {
  const combined = [...actualValues, ...counterfactualValues];
  const parsed = combined.map(parseScaled);
  const scale = parsed.reduce((largest, item) => Math.max(largest, item.scale), 0);
  const units = parsed.map(
    ({ value, scale: digits }) => value * 10n ** BigInt(scale - digits),
  );

  let minIdx = 0;
  let maxIdx = 0;
  for (let i = 1; i < units.length; i += 1) {
    if (units[i]! < units[minIdx]!) minIdx = i;
    if (units[i]! > units[maxIdx]!) maxIdx = i;
  }

  const minUnit = units[minIdx]!;
  const maxUnit = units[maxIdx]!;
  const span = maxUnit - minUnit;

  const toY = (unit: bigint): number => {
    if (span === 0n) return 105;
    const offset = maxUnit - unit;
    return 20 + Number((offset * 17000n) / span) / 100;
  };

  const split = actualValues.length;
  return {
    actualY: units.slice(0, split).map(toY),
    counterfactualY: units.slice(split).map(toY),
    minRaw: combined[minIdx]!,
    maxRaw: combined[maxIdx]!,
  };
}

export function ParallelEquityChart({
  actualCurve,
  counterfactualCurve,
  currency,
  locale = "ko",
}: ParallelEquityChartProps) {
  const [cursor, setCursor] = useState<number | null>(null);

  const count = Math.min(actualCurve.length, counterfactualCurve.length);
  if (count === 0) return null;

  const actualSlice = actualCurve.slice(0, count);
  const cfSlice = counterfactualCurve.slice(0, count);

  const { actualY, counterfactualY, minRaw, maxRaw } = projectDualSeries(
    actualSlice.map((p) => p.equity),
    cfSlice.map((p) => p.equity),
  );

  const times = actualSlice.map(({ timestamp_utc }) => Date.parse(timestamp_utc));
  const firstTime = times[0]!;
  const duration = times[times.length - 1]! - firstTime;
  const xForIndex = (idx: number): number => {
    if (duration > 0) {
      return 16 + ((times[idx]! - firstTime) * 728) / duration;
    }
    return count > 1 ? 16 + (idx * 728) / (count - 1) : 380;
  };

  const xs = actualSlice.map((_, idx) => xForIndex(idx));
  const actualCoords = xs.map((x, idx) => `${x},${actualY[idx]}`).join(" ");
  const cfCoords = xs.map((x, idx) => `${x},${counterfactualY[idx]}`).join(" ");
  const active = cursor !== null && cursor < count ? cursor : null;

  const labels =
    locale === "ko"
      ? {
          aria: "실제 수익 곡선과 평행우주 전략 수익 곡선 비교 차트",
          actual: "실제 내 계좌",
          parallel: "전략 그대로 (평행우주)",
          min: "최저",
          max: "최고",
        }
      : {
          aria: "Actual versus parallel-universe strategy equity chart",
          actual: "Actual Observed",
          parallel: "Pure Strategy",
          min: "Min",
          max: "Max",
        };

  return (
    <section className="sl-tabular space-y-2.5" data-testid="parallel-equity-chart">
      <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-muted-foreground">
        <div className="flex flex-wrap items-center gap-4">
          <span className="inline-flex items-center gap-1.5 text-foreground">
            <svg width="20" height="8" aria-hidden="true">
              <line
                x1="0"
                y1="4"
                x2="20"
                y2="4"
                stroke="var(--sl-accent)"
                strokeWidth="2.6"
              />
            </svg>
            {labels.actual}
          </span>
          <span className="inline-flex items-center gap-1.5 text-foreground">
            <svg width="20" height="8" aria-hidden="true">
              <line
                x1="0"
                y1="4"
                x2="20"
                y2="4"
                stroke="var(--sl-backtest)"
                strokeWidth="2.4"
                strokeDasharray="5 3"
              />
            </svg>
            {labels.parallel}
          </span>
        </div>
        <div className="flex flex-wrap gap-3">
          <span>
            {labels.min} · {formatMoney(minRaw, currency)}
          </span>
          <span>
            {labels.max} · {formatMoney(maxRaw, currency)}
          </span>
        </div>
      </div>

      <div className="sl-sparkline-box relative p-2">
        <svg
          role="img"
          viewBox="0 0 760 210"
          preserveAspectRatio="none"
          className="h-52 w-full"
          aria-label={labels.aria}
          onMouseLeave={() => setCursor(null)}
        >
          {[20, 105, 190].map((top) => (
            <line
              key={top}
              x1="16"
              x2="744"
              y1={top}
              y2={top}
              stroke="var(--sl-border)"
              strokeDasharray="4 4"
            />
          ))}

          <polyline
            data-testid="parallel-curve-counterfactual"
            fill="none"
            stroke="var(--sl-backtest)"
            strokeWidth="2.4"
            strokeDasharray="6 4"
            strokeLinecap="round"
            strokeLinejoin="round"
            points={cfCoords}
          />
          <polyline
            data-testid="parallel-curve-actual"
            fill="none"
            stroke="var(--sl-accent)"
            strokeWidth="2.8"
            strokeLinecap="round"
            strokeLinejoin="round"
            points={actualCoords}
          />

          {xs.map((x, idx) => {
            const start = idx > 0 ? (xs[idx - 1]! + x) / 2 : 0;
            const end = idx === count - 1 ? 760 : (x + xs[idx + 1]!) / 2;
            const dateStr = actualSlice[idx]!.timestamp_utc.slice(0, 10);
            return (
              <g key={actualSlice[idx]!.timestamp_utc}>
                {idx === active && (
                  <line
                    x1={x}
                    x2={x}
                    y1="10"
                    y2="200"
                    stroke="var(--sl-border-strong)"
                    strokeDasharray="3 3"
                  />
                )}
                <circle
                  cx={x}
                  cy={counterfactualY[idx]}
                  r={idx === active ? 4.5 : 2}
                  fill="var(--sl-backtest)"
                />
                <circle
                  cx={x}
                  cy={actualY[idx]}
                  r={idx === active ? 5 : 2.2}
                  fill="var(--sl-accent)"
                />
                <rect
                  x={start}
                  width={Math.max(1, end - start)}
                  height="210"
                  fill="transparent"
                  tabIndex={0}
                  aria-label={`${dateStr} ${labels.actual} ${formatMoney(actualSlice[idx]!.equity, currency)} / ${labels.parallel} ${formatMoney(cfSlice[idx]!.equity, currency)}`}
                  data-testid={`parallel-point-${idx}`}
                  onMouseEnter={() => setCursor(idx)}
                  onFocus={() => setCursor(idx)}
                  onBlur={() => setCursor(null)}
                />
              </g>
            );
          })}
        </svg>

        {active !== null && (
          <div
            role="tooltip"
            className="pointer-events-none absolute top-2 rounded-lg border border-border-strong bg-surface p-2.5 text-xs shadow-md"
            style={{ left: `${Math.min(64, Math.max(2, xs[active]! / 7.6))}%` }}
          >
            <div className="font-semibold text-foreground">
              {actualSlice[active]!.timestamp_utc.slice(0, 10)}
            </div>
            <div className="mt-1 flex items-center justify-between gap-3 text-muted-foreground">
              <span>{labels.actual}</span>
              <span className="font-semibold text-foreground">
                {formatMoney(actualSlice[active]!.equity, currency)}
              </span>
            </div>
            <div className="flex items-center justify-between gap-3 text-muted-foreground">
              <span>{labels.parallel}</span>
              <span className="font-semibold text-backtest">
                {formatMoney(cfSlice[active]!.equity, currency)}
              </span>
            </div>
          </div>
        )}
      </div>

      <div className="flex justify-between text-xs text-muted-foreground">
        <span>{actualSlice[0]!.timestamp_utc.slice(0, 10)}</span>
        <span>{actualSlice[count - 1]!.timestamp_utc.slice(0, 10)}</span>
      </div>
    </section>
  );
}
