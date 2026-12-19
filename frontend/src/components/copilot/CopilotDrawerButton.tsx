"use client";

import { Button } from "@astryxdesign/core/Button";
import { Sparkles } from "lucide-react";
import { useEffect, useMemo, useState } from "react";

import {
  COPILOT_CONTEXT_EVENT,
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
    window.addEventListener(COPILOT_CONTEXT_EVENT, onCtx);
    window.addEventListener(COPILOT_OPEN_EVENT, onOpen);
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener(COPILOT_CONTEXT_EVENT, onCtx);
      window.removeEventListener(COPILOT_OPEN_EVENT, onOpen);
      window.removeEventListener("keydown", onKey);
    };
  }, []);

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
          role="dialog"
          aria-modal="false"
          aria-label={ko ? "SignalLoom AI 도우미" : "SignalLoom AI Copilot"}
          data-testid="copilot-drawer"
          className="fixed bottom-4 right-4 top-16 z-40 w-[min(420px,calc(100vw-2rem))] shadow-2xl"
        >
          <CopilotPanel
            client={client}
            context={context}
            initialPrompt={initialPrompt}
            onClose={() => setOpen(false)}
          />
        </div>
      )}
    </>
  );
}
