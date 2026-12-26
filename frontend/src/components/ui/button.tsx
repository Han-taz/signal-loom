"use client";

import { Slot } from "@radix-ui/react-slot";
import { cva, type VariantProps } from "class-variance-authority";
import type { ComponentProps } from "react";

import { cn } from "@/lib/utils";

export const buttonVariants = cva(
  "inline-flex items-center justify-center gap-2 rounded-md font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:cursor-not-allowed disabled:opacity-45 whitespace-nowrap",
  {
    variants: {
      variant: {
        primary: "bg-accent text-accent-foreground hover:bg-accent-hover",
        secondary:
          "bg-surface-muted text-foreground hover:bg-surface-elevated border border-border-strong",
        danger: "bg-danger text-danger-foreground hover:bg-danger-hover",
        success: "bg-success text-success-foreground hover:bg-success-hover",
        outline:
          "border border-border-strong bg-surface text-foreground hover:bg-surface-elevated",
        ghost: "text-muted-foreground hover:bg-surface-elevated hover:text-foreground",
      },
      size: {
        sm: "h-6.5 px-2 text-xs gap-1.5",
        md: "h-8 px-3 text-sm",
      },
    },
    defaultVariants: {
      variant: "primary",
      size: "md",
    },
  },
);

export interface ButtonProps
  extends ComponentProps<"button">,
    VariantProps<typeof buttonVariants> {
  asChild?: boolean;
}

export function Button({
  className,
  variant,
  size,
  asChild = false,
  ...props
}: ButtonProps) {
  const Comp = asChild ? Slot : "button";
  return (
    <Comp
      data-button=""
      className={cn(buttonVariants({ variant, size }), className)}
      {...props}
    />
  );
}
