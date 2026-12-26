"use client";

import type { KeyboardEvent, PointerEvent } from "react";

interface ResizeHandleProps {
  /** `vertical` moves left and right, `horizontal` up and down, as in the ARIA separator role. */
  orientation: "vertical" | "horizontal";
  label: string;
  value: number;
  min: number;
  max: number;
  /** The panel grows when the handle moves left or up. */
  onChange: (value: number) => void;
}

/** Divider for the pane and the dock. Drag it, or use the arrow keys. */
export function ResizeHandle({ orientation, label, value, min, max, onChange }: ResizeHandleProps) {
  const vertical = orientation === "vertical";
  function onPointerDown(event: PointerEvent<HTMLDivElement>) {
    if (event.button !== 0) return;
    event.preventDefault();
    const handle = event.currentTarget;
    const start = vertical ? event.clientX : event.clientY;
    handle.setPointerCapture(event.pointerId);
    const move = (moved: globalThis.PointerEvent) => onChange(Math.round(value + start - (vertical ? moved.clientX : moved.clientY)));
    const stop = () => {
      handle.removeEventListener("pointermove", move);
      handle.removeEventListener("pointerup", stop);
      handle.removeEventListener("pointercancel", stop);
    };
    handle.addEventListener("pointermove", move);
    handle.addEventListener("pointerup", stop);
    handle.addEventListener("pointercancel", stop);
  }
  function onKeyDown(event: KeyboardEvent) {
    const grow = vertical ? "ArrowLeft" : "ArrowUp";
    const shrink = vertical ? "ArrowRight" : "ArrowDown";
    if (event.key !== grow && event.key !== shrink) return;
    event.preventDefault();
    onChange(value + (event.key === grow ? 16 : -16));
  }
  return (
    <div role="separator" tabIndex={0} aria-orientation={orientation} aria-label={label} aria-valuenow={value} aria-valuemin={min} aria-valuemax={max}
      onPointerDown={onPointerDown} onKeyDown={onKeyDown} className={vertical ? "sl-resize sl-resize-x" : "sl-resize sl-resize-y"} />
  );
}
