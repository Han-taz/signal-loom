"use client";

import { useId } from "react";

import { parseScaled } from "@/lib/format";
import { STARTER_PRESETS } from "@/lib/workflow-graph";

export interface SampleSeriesSummary {
  closes: string[];
  days: number;
  changePct: string;
  positive: boolean;
}

function exactChangePct(firstRaw: string, lastRaw: string): { text: string; positive: boolean } {
  const first = parseScaled(firstRaw);
  const last = parseScaled(lastRaw);
  const scale = Math.max(first.scale, last.scale);
  const a = first.value * 10n ** BigInt(scale - first.scale);
  const b = last.value * 10n ** BigInt(scale - last.scale);
  if (a <= 0n) return { text: "0.0%", positive: true };
  const diff = b - a;
  const positive = diff >= 0n;
  const absDiff = positive ? diff : -diff;
  // Basis points * 10 => tenths of a percent (rounded half up)
  const tenths = (absDiff * 1000n + a / 2n) / a;
  const whole = tenths / 10n;
  const frac = tenths % 10n;
  const sign = diff > 0n ? "+" : diff < 0n ? "-" : "";
  return { text: `${sign}${whole}.${frac}%`, positive };
}

export function sampleSeriesForTicker(ticker: string): SampleSeriesSummary | null {
  const normalized = ticker.trim().toUpperCase();
  for (const preset of STARTER_PRESETS) {
    const matching = preset.sampleBars.filter((bar) => bar.symbol.ticker.toUpperCase() === normalized);
    if (matching.length >= 2) {
      // The card badge shows the latest month, not the whole synthetic history used for backtests.
      const closes = matching.slice(-30).map((bar) => bar.close);
      const { text, positive } = exactChangePct(closes[0]!, closes[closes.length - 1]!);
      return { closes, days: closes.length, changePct: text, positive };
    }
  }
  return null;
}

interface MiniSparklineProps {
  values: readonly string[];
  label: string;
  positive?: boolean;
  height?: number;
}

export function MiniSparkline({ values, label, positive = true, height = 52 }: MiniSparklineProps) {
  const gradientId = useId();
  if (values.length < 2) return null;

  const parsed = values.map((raw) => parseScaled(raw));
  const maxScale = parsed.reduce((acc, item) => Math.max(acc, item.scale), 0);
  const scaled = parsed.map((item) => item.value * 10n ** BigInt(maxScale - item.scale));
  let minVal = scaled[0]!;
  let maxVal = scaled[0]!;
  for (const v of scaled) {
    if (v < minVal) minVal = v;
    if (v > maxVal) maxVal = v;
  }
  const span = maxVal - minVal;
  const width = 220;
  const padX = 4;
  const padY = 6;
  const plotW = width - padX * 2;
  const plotH = height - padY * 2;

  const pts = scaled.map((v, idx) => {
    const x = padX + (plotW * idx) / (scaled.length - 1);
    const ratio = span === 0n ? 0.5 : Number(((v - minVal) * 10000n) / span) / 10000;
    const y = padY + plotH * (1 - ratio);
    return { x: Number(x.toFixed(2)), y: Number(y.toFixed(2)) };
  });

  const linePoints = pts.map((p) => `${p.x},${p.y}`).join(" ");
  const last = pts[pts.length - 1]!;
  const first = pts[0]!;
  const areaPoints = `${first.x},${height - 2} ${linePoints} ${last.x},${height - 2}`;
  const stroke = positive ? "var(--sl-profit)" : "var(--sl-loss)";

  return (
    <svg
      role="img"
      aria-label={label}
      viewBox={`0 0 ${width} ${height}`}
      preserveAspectRatio="none"
      className="block w-full"
      style={{ height }}
    >
      <defs>
        <linearGradient id={gradientId} x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stopColor={stroke} stopOpacity="0.28" />
          <stop offset="100%" stopColor={stroke} stopOpacity="0.01" />
        </linearGradient>
      </defs>
      <polygon points={areaPoints} fill={`url(#${gradientId})`} />
      <polyline
        fill="none"
        stroke={stroke}
        strokeWidth="2.2"
        strokeLinecap="round"
        strokeLinejoin="round"
        points={linePoints}
      />
      <circle cx={last.x} cy={last.y} r="3.2" fill={stroke} />
    </svg>
  );
}
