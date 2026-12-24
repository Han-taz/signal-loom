import { cva, type VariantProps } from "class-variance-authority";
import type { HTMLAttributes } from "react";

import { cn } from "@/lib/utils";

export const badgeVariants = cva(
  "inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-xs font-semibold tracking-wider uppercase max-sm:max-w-full max-sm:shrink-0",
  {
    variants: {
      tone: {
        neutral: "border-border-strong bg-surface-muted text-foreground",
        paper: "border-paper-border bg-paper-surface text-paper",
        live: "border-live-border bg-live-surface text-live",
        backtest: "border-backtest-border bg-backtest-surface text-backtest",
        profit: "border-profit-border bg-profit-surface text-profit",
        loss: "border-loss-border bg-loss-surface text-loss",
        danger: "border-danger-border bg-danger-surface text-danger-text",
        success: "border-success-border bg-success-surface text-success-text",
      },
    },
    defaultVariants: {
      tone: "neutral",
    },
  },
);

export interface BadgeProps
  extends HTMLAttributes<HTMLSpanElement>,
    VariantProps<typeof badgeVariants> {}

export function Badge({ className, tone, ...props }: BadgeProps) {
  return <span className={cn(badgeVariants({ tone }), className)} {...props} />;
}
