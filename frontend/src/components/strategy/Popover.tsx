"use client";

import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";

import { cn } from "@/lib/utils";

interface PopoverProps {
  /** The panel opens under this point and stays inside the window. */
  anchor: { readonly x: number; readonly y: number };
  label: string;
  onClose: () => void;
  className?: string;
  children: ReactNode;
}

/** A panel over the page, for controls inside a zoomed or scrolling area. Escape and a press outside close it. */
export function Popover({ anchor, label, onClose, className, children }: PopoverProps) {
  const panel = useRef<HTMLDivElement>(null);
  const [place, setPlace] = useState<{ left: number; top: number } | null>(null);
  // Read before the panel takes the focus.
  const [opener] = useState(() => document.activeElement);

  useLayoutEffect(() => {
    const box = panel.current?.getBoundingClientRect();
    if (!box) return;
    const below = anchor.y + 6;
    setPlace({
      left: Math.max(8, Math.min(anchor.x, window.innerWidth - box.width - 8)),
      top: below + box.height > window.innerHeight - 8 ? Math.max(8, window.innerHeight - box.height - 8) : below,
    });
  }, [anchor.x, anchor.y]);

  useEffect(() => {
    function onPointer(event: PointerEvent) {
      if (event.target instanceof Node && !panel.current?.contains(event.target)) onClose();
    }
    function onKey(event: KeyboardEvent) {
      if (event.key !== "Escape") return;
      event.stopPropagation();
      onClose();
      if (opener instanceof HTMLElement) opener.focus();
    }
    window.addEventListener("pointerdown", onPointer, true);
    window.addEventListener("keydown", onKey, true);
    return () => {
      window.removeEventListener("pointerdown", onPointer, true);
      window.removeEventListener("keydown", onKey, true);
    };
  }, [onClose, opener]);

  return createPortal(
    <div ref={panel} role="dialog" aria-label={label} data-popover style={{ left: place?.left ?? anchor.x, top: place?.top ?? anchor.y, opacity: place ? undefined : 0 }}
      className={cn("fixed z-50 max-h-[min(28rem,calc(100dvh-1rem))] max-w-[calc(100vw-1rem)] overflow-auto rounded-md border border-border-strong bg-surface text-sm text-foreground shadow-lg", className)}>
      {children}
    </div>,
    document.body,
  );
}
