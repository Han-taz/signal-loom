"use client";

import { Button } from "@astryxdesign/core/Button";
import { Sparkles } from "lucide-react";
import { useEffect, useMemo, useState } from "react";

import {
  COPILOT_CONTEXT_EVENT,
  COPILOT_FILL_ORDER_EVENT,
  COPILOT_OPEN_EVENT,
  getLatestCopilotContext,
  type CopilotPageContext,
} from "@/components/copilot/copilot-events";
import { CopilotPanel } from "@/components/copilot/CopilotPanel";
import { useI18n } from "@/design-system/i18n";
import { SignalLoomApiClient } from "@/lib/api";

export function CopilotDrawerButton({
  page,
}: {
  page: "/" | "/studio" | "/gurus" | "/settings" | "/design-system";
}) {
  const { locale } = useI18n();
  const ko = locale === "ko";
  const [open, setOpen] = useState(false);
  const [initialPrompt, setInitialPrompt] = useState<string | undefined>(undefined);
  const [context, setContext] = useState<CopilotPageContext>(() => ({
    ...getLatestCopilotContext(),
    page: page === "/design-system" ? "/" : page,
  }));
  const client = useMemo(() => new SignalLoomApiClient(), []);

  useEffect(() => {
    setContext((prev) => ({
      ...prev,
      page: page === "/design-system" ? "/" : page,
    }));
  }, [page]);

  useEffect(() => {
    function onCtx(e: Event) {
      const detail = (e as CustomEvent<CopilotPageContext>).detail;
      if (detail) setContext(detail);
    }
    function onOpen(e: Event) {
      const detail = (e as CustomEvent<{ initialPrompt?: string }>).detail;
      setInitialPrompt(detail?.initialPrompt);
      setOpen(true);
    }
    function onKey(e: KeyboardEvent) {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setOpen((prev) => !prev);
      } else if (e.key === "Escape") {
        setOpen(false);
      }
    }
    // The order form sits behind this drawer on the dashboard; close so the filled draft is visible.
    function onFillOrder() {
      if (page === "/") setOpen(false);
    }
    window.addEventListener(COPILOT_FILL_ORDER_EVENT, onFillOrder);
    window.addEventListener(COPILOT_CONTEXT_EVENT, onCtx);
    window.addEventListener(COPILOT_OPEN_EVENT, onOpen);
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener(COPILOT_FILL_ORDER_EVENT, onFillOrder);
      window.removeEventListener(COPILOT_CONTEXT_EVENT, onCtx);
      window.removeEventListener(COPILOT_OPEN_EVENT, onOpen);
      window.removeEventListener("keydown", onKey);
    };
  }, [page]);

  return (
    <>
      <Button
        type="button"
        size="sm"
        variant="secondary"
        icon={<Sparkles size={15} />}
        data-testid="open-copilot-btn"
        label={ko ? "AI 도우미" : "AI Copilot"}
        onClick={() => setOpen((prev) => !prev)}
      />

      {open && (
        <div
          className="fixed inset-0 z-50 flex justify-end bg-canvas/55 backdrop-blur-[2px]"
          onMouseDown={(e) => {
            if (e.target === e.currentTarget) setOpen(false);
          }}
        >
          <div
            role="dialog"
            aria-modal="true"
            aria-label={ko ? "SignalLoom AI" : "SignalLoom AI"}
            data-testid="copilot-drawer"
            className="h-full w-[min(460px,100vw)] border-l border-border-strong bg-surface shadow-2xl"
          >
            <CopilotPanel
              client={client}
              context={context}
              initialPrompt={initialPrompt}
              variant="sheet"
              onClose={() => setOpen(false)}
            />
          </div>
        </div>
      )}
    </>
  );
}
