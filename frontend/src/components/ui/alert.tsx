import { cva, type VariantProps } from "class-variance-authority";
import type { HTMLAttributes } from "react";

import { cn } from "@/lib/utils";

const alertVariants = cva("rounded-md border px-3 py-2 text-sm font-medium", {
  variants: {
    tone: {
      error: "border-danger-border bg-danger-surface text-danger-text",
      warning: "border-warning-border bg-warning-surface text-warning-text",
      success: "border-success-border bg-success-surface text-success-text",
      info: "border-backtest-border bg-backtest-surface text-backtest",
    },
  },
  defaultVariants: {
    tone: "info",
  },
});

export interface AlertProps
  extends HTMLAttributes<HTMLDivElement>,
    VariantProps<typeof alertVariants> {}

export function Alert({ className, tone, ...props }: AlertProps) {
  return <div className={cn(alertVariants({ tone }), className)} {...props} />;
}
