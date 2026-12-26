"use client";

import { useEffect, useRef, useState, type ReactNode } from "react";

import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

interface MenuProps {
  /** Button text. */
  label: ReactNode;
  /** Accessible name when the text is not enough. */
  name?: string;
  children: ReactNode | ((close: () => void) => ReactNode);
  align?: "start" | "end";
  className?: string;
}

/** A small panel under a button. Closes on Escape and on a press outside. */
export function Menu({ label, name, children, align = "start", className }: MenuProps) {
  const [open, setOpen] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    function onPointer(event: PointerEvent) {
      if (event.target instanceof Node && !root.current?.contains(event.target)) setOpen(false);
    }
    function onKey(event: KeyboardEvent) {
      if (event.key !== "Escape") return;
      setOpen(false);
      root.current?.querySelector("button")?.focus();
    }
    window.addEventListener("pointerdown", onPointer, true);
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("pointerdown", onPointer, true);
      window.removeEventListener("keydown", onKey);
    };
  }, [open]);
  return (
    <div ref={root} className="relative shrink-0">
      <Button size="sm" variant="ghost" aria-expanded={open} aria-label={name} onClick={() => setOpen((current) => !current)}>{label}</Button>
      {open && (
        <div data-popover className={cn("absolute top-full z-30 mt-1 rounded-md border border-border-strong bg-surface p-3 shadow-lg", align === "end" ? "right-0" : "left-0", className)}>
          {typeof children === "function" ? children(() => setOpen(false)) : children}
        </div>
      )}
    </div>
  );
}
