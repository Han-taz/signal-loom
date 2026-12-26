import type { ReactNode } from "react";

import { cn } from "@/lib/utils";

/** A number, or the reason there is none. There is no way to pass neither. */
export type StatValue =
  | { kind: "value"; text: ReactNode; tone?: "neutral" | "up" | "down" }
  | { kind: "missing"; reason: string };

interface StatProps {
  label: string;
  value: StatValue;
  /** What the number rests on: "거래 41회", "일봉 2,480개". */
  sample?: string;
  /** Interval, comparison or as-of time. */
  note?: ReactNode;
  size?: "md" | "lg";
  testId?: string;
}

const TONE = { neutral: "text-foreground", up: "text-profit", down: "text-loss" } as const;

export function Stat({ label, value, sample, note, size = "md", testId }: StatProps) {
  return (
    <div className="min-w-0">
      <p className="text-xs text-muted-foreground">{label}</p>
      {value.kind === "value" ? (
        <p data-testid={testId}
          className={cn("sl-tabular mt-0.5 font-semibold", size === "lg" ? "text-2xl" : "text-base", TONE[value.tone ?? "neutral"])}>
          {value.text}
        </p>
      ) : (
        <p data-testid={testId} className="mt-0.5 text-sm text-muted-foreground">
          <span aria-hidden>— </span>{value.reason}
        </p>
      )}
      {(sample || note) && (
        <p className="sl-tabular mt-0.5 text-xs text-muted-foreground">
          {sample}{sample && note ? " · " : ""}{note}
        </p>
      )}
    </div>
  );
}
