"use client";

import { useRef, type ReactNode } from "react";

import { useRovingFocus } from "@/components/ui/roving";

/** A row of controls that is one Tab stop. Left and right move inside it. */
export function Toolbar({ label, className, children }: { label: string; className?: string; children: ReactNode }) {
  const root = useRef<HTMLDivElement>(null);
  return <div ref={root} role="toolbar" aria-label={label} className={className} {...useRovingFocus(root, "row")}>{children}</div>;
}
