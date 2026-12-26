import { useEffect, useRef } from "react";

/**
 * Scrolls a panel into view and focuses it whenever `request` changes identity. Pass a fresh
 * object per click so that choosing the same row again reveals the panel again.
 */
export function useRevealPanel(request: object | null) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!request) return;
    ref.current?.focus({ preventScroll: true });
    ref.current?.scrollIntoView?.({ block: "nearest" });
  }, [request]);
  return ref;
}
