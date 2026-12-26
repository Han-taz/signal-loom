import { Check, CircleDashed, Clock, LoaderCircle, TriangleAlert } from "lucide-react";
import type { ReactNode } from "react";

import { cn } from "@/lib/utils";

/** What a state means to the reader. Color never carries it alone: each has its own icon. */
export type StateTone = "ok" | "waiting" | "running" | "problem" | "off";

const STYLE: Record<StateTone, { icon: typeof Check; className: string }> = {
  ok: { icon: Check, className: "border-success-border text-success-text" },
  waiting: { icon: Clock, className: "border-border-strong text-foreground" },
  running: { icon: LoaderCircle, className: "border-border-strong text-foreground" },
  problem: { icon: TriangleAlert, className: "border-warning-border bg-warning-surface text-warning-text" },
  off: { icon: CircleDashed, className: "border-border text-muted-foreground" },
};

export function StateBadge({ tone, children, title }: { tone: StateTone; children: ReactNode; title?: string }) {
  const { icon: Icon, className } = STYLE[tone];
  return (
    <span title={title}
      className={cn("inline-flex h-5 items-center gap-1 rounded-sm border px-1.5 text-xs font-medium whitespace-nowrap", className)}>
      <Icon size={12} aria-hidden className={tone === "running" ? "animate-spin" : undefined} />
      {children}
    </span>
  );
}
