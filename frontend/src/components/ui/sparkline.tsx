import { decimalSign, parseScaled, subtractDecimal } from "@/lib/format";

interface SparklineProps {
  /** Exact decimal strings, oldest first. Fewer than two values draw nothing. */
  values: readonly string[];
  /** Accessible summary with the period and the change, because the line alone is not readable. */
  label: string;
  width?: number;
  height?: number;
}

/** Colored by the direction from the first value to the last. */
export function Sparkline({ values, label, width = 96, height = 24 }: SparklineProps) {
  const first = values[0];
  const last = values.at(-1);
  if (first === undefined || last === undefined || values.length < 2) return null;

  const parsed = values.map(parseScaled);
  const scale = Math.max(...parsed.map((item) => item.scale));
  const scaled = parsed.map((item) => item.value * 10n ** BigInt(scale - item.scale));
  const low = scaled.reduce((min, value) => (value < min ? value : min));
  const span = scaled.reduce((max, value) => (value > max ? value : max)) - low;
  const points = scaled.map((value, index) => {
    const share = span === 0n ? 0.5 : Number(((value - low) * 10_000n) / span) / 10_000;
    return `${((width * index) / (scaled.length - 1)).toFixed(1)},${(2 + (height - 4) * (1 - share)).toFixed(1)}`;
  });
  const direction = decimalSign(subtractDecimal(last, first));
  return (
    <svg role="img" aria-label={label} viewBox={`0 0 ${width} ${height}`} width={width} height={height} className="block">
      <polyline fill="none" strokeWidth="1.5" strokeLinejoin="round" points={points.join(" ")}
        stroke={direction > 0 ? "var(--sl-profit)" : direction < 0 ? "var(--sl-loss)" : "var(--sl-muted-foreground)"} />
    </svg>
  );
}
