"use client";

import { useState } from "react";

import { cn } from "@/lib/utils";
import { decimalSign } from "@/lib/format";
import type { HistogramBin } from "@/lib/quant";

export interface HistogramMark {
  value: string;
  /** The value as written elsewhere on the page, so that one number never appears in two roundings. */
  text?: string;
  label: string;
  /** The strategy is solid. Anything it is compared with is dashed. */
  kind: "own" | "reference";
}

interface HistogramProps {
  /** Accessible summary: what was counted and where the strategy stands. */
  label: string;
  bins: readonly HistogramBin[];
  marks: readonly HistogramMark[];
  format: (raw: string) => string;
  /** Text for one bar, shown while it is pointed at. */
  describe: (bin: HistogramBin) => string;
  /** Shown while nothing is pointed at. */
  note: string;
  /** Which bars the sentence beside the chart is about. */
  highlight: (bin: HistogramBin) => boolean;
}

/** How often each result came out, with the strategy's own result marked on the same scale. */
export function Histogram({ label, bins, marks, format, describe, note, highlight }: HistogramProps) {
  const [hovered, setHovered] = useState<number | null>(null);
  const first = bins[0];
  const last = bins.at(-1);
  if (!first || !last) return null;
  const low = Number(first.low);
  const span = Number(last.high) - low || 1;
  const tallest = Math.max(...bins.map(({ count }) => count), 1);
  const at = (raw: string) => Math.min(100, Math.max(0, ((Number(raw) - low) / span) * 100));
  const pointed = hovered === null ? null : bins[hovered];
  const zero = decimalSign(first.low) < 0 && decimalSign(last.high) > 0 ? at("0") : null;
  return (
    <figure className="min-w-0">
      <div role="img" aria-label={label} className="relative h-32 border-b border-border-strong pt-8" onPointerLeave={() => setHovered(null)}>
        <div className="flex h-full items-end gap-px">
          {bins.map((bin, index) => (
            <span key={bin.low} className="flex h-full min-w-0 basis-0 items-end" style={{ flexGrow: (Number(bin.high) - Number(bin.low)) / span || 1 }} onPointerEnter={() => setHovered(index)}>
              <span className={cn("w-full rounded-t-sm", highlight(bin) ? "bg-chart-1" : "bg-border-strong", hovered === index && "opacity-70")}
                style={{ height: bin.count === 0 ? 0 : `max(2px, ${(bin.count / tallest) * 100}%)` }} />
            </span>
          ))}
        </div>
        {marks.map((mark, index) => {
          const left = at(mark.value);
          // Away from a mark close to the right, whose line would cut through the text.
          const crowded = marks.some((other) => at(other.value) > left && at(other.value) - left < 35);
          return (
            <span key={mark.label} className={cn("pointer-events-none absolute bottom-0 border-l", mark.kind === "own" ? "border-l-2 border-foreground" : "border-dashed border-muted-foreground")}
              style={{ left: `${left}%`, top: `${index * 16}px` }}>
              <span className={cn("sl-tabular absolute top-0 px-1 text-xs leading-4 whitespace-nowrap", left > 50 || (crowded && left > 25) ? "right-full" : "left-full", mark.kind === "own" ? "font-semibold" : "text-muted-foreground")}>
                {mark.label} {mark.text ?? format(mark.value)}
              </span>
            </span>
          );
        })}
      </div>
      <div className="sl-tabular relative flex h-4 justify-between text-xs text-muted-foreground">
        <span>{format(first.low)}</span>
        {zero !== null && zero > 18 && zero < 82 && <span className="absolute -translate-x-1/2" style={{ left: `${zero}%` }}>0%</span>}
        <span>{format(last.high)}</span>
      </div>
      <figcaption className="sl-tabular mt-1 min-h-4 text-xs text-muted-foreground">{pointed ? describe(pointed) : note}</figcaption>
    </figure>
  );
}
