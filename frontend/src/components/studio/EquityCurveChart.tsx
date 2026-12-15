"use client";

import { useI18n } from "@/design-system/i18n";
import { formatMoney } from "@/lib/format";
import type { EquityPoint } from "@/lib/workflow-schemas";

interface EquityCurveChartProps {
  points: readonly EquityPoint[];
  currency: "KRW" | "USD";
}

export function EquityCurveChart({ points, currency }: EquityCurveChartProps) {
  const { messages } = useI18n();

  if (points.length === 0) {
    return null;
  }

  const values = points.map((pt) =>
    Number(currency === "KRW" ? pt.equity_krw : pt.equity_usd),
  );
  const minVal = Math.min(...values);
  const maxVal = Math.max(...values);
  const span = maxVal - minVal || 1;

  const width = 760;
  const height = 210;
  const padX = 14;
  const padY = 18;
  const innerW = width - padX * 2;
  const innerH = height - padY * 2;

  const coords = values.map((val, idx) => {
    const x =
      points.length === 1
        ? padX + innerW / 2
        : padX + (idx / (points.length - 1)) * innerW;
    const y = padY + innerH - ((val - minVal) / span) * innerH;
    return { x, y };
  });

  const polylinePoints = coords
    .map((c) => `${c.x.toFixed(1)},${c.y.toFixed(1)}`)
    .join(" ");

  const firstVal = values[0] ?? 0;
  const lastVal = values[values.length - 1] ?? 0;
  const isGain = lastVal >= firstVal;

  const baselineY = padY + innerH - ((firstVal - minVal) / span) * innerH;
  const firstDate = points[0]?.timestamp_utc.slice(0, 10) ?? "";
  const lastDate = points[points.length - 1]?.timestamp_utc.slice(0, 10) ?? "";

  return (
    <div className="rounded-lg border border-border bg-canvas p-4">
      <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
        <span className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
          {messages.studio.equityCurveTitle} ({currency})
        </span>
        <div className="sl-tabular flex items-center gap-4 font-mono text-xs text-muted-foreground">
          <span>
            Min: {formatMoney(String(minVal), currency)}
          </span>
          <span>
            Max: {formatMoney(String(maxVal), currency)}
          </span>
        </div>
      </div>

      <svg
        viewBox={`0 0 ${width} ${height}`}
        className="h-48 w-full"
        role="img"
        aria-label={messages.studio.equityCurveTitle}
      >
        <line
          x1={padX}
          y1={baselineY}
          x2={width - padX}
          y2={baselineY}
          stroke="var(--sl-border-strong)"
          strokeDasharray="4 4"
          strokeWidth="1"
        />
        <polyline
          fill="none"
          stroke={isGain ? "var(--sl-profit)" : "var(--sl-loss)"}
          strokeWidth="2.5"
          strokeLinejoin="round"
          strokeLinecap="round"
          points={polylinePoints}
        />
        {coords.map((pt, idx) => (
          <circle
            key={points[idx]?.timestamp_utc ?? idx}
            cx={pt.x}
            cy={pt.y}
            r="2.5"
            fill={isGain ? "var(--sl-profit)" : "var(--sl-loss)"}
          />
        ))}
      </svg>

      <div className="mt-1 flex items-center justify-between font-mono text-[11px] text-muted-foreground">
        <span>{firstDate}</span>
        <span>{lastDate}</span>
      </div>
    </div>
  );
}
