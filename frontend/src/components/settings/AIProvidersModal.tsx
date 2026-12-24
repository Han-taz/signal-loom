"use client";

import { Button } from "@astryxdesign/core/Button";
import { HStack } from "@astryxdesign/core/HStack";
import { Settings2, X } from "lucide-react";
import { useEffect, useMemo, useState } from "react";

import { AIProvidersPanel } from "@/components/settings/AIProvidersPanel";
import { useI18n } from "@/design-system/i18n";
import { SignalLoomApiClient } from "@/lib/api";

export function AIProvidersButton() {
  const { locale } = useI18n();
  const ko = locale === "ko";
  const [open, setOpen] = useState(false);
  const client = useMemo(() => new SignalLoomApiClient(), []);

  useEffect(() => {
    if (!open) return;
    function onKeyDown(e: KeyboardEvent) {
      if (e.key === "Escape") setOpen(false);
    }
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [open]);

  return (
    <>
      <Button
        type="button"
        size="sm"
        variant="secondary"
        icon={<Settings2 size={15} />}
        data-testid="open-ai-settings-btn"
        label={ko ? "AI 설정" : "AI Settings"}
        onClick={() => setOpen(true)}
      />

      {open && (
        <div
          role="dialog"
          aria-modal="true"
          aria-label={ko ? "AI 프로바이더 설정" : "AI Provider Settings"}
          data-testid="ai-settings-dialog"
          className="fixed inset-0 z-50 flex items-center justify-center bg-canvas/80 p-4 max-sm:p-2 backdrop-blur-sm"
          onMouseDown={(e) => {
            if (e.target === e.currentTarget) setOpen(false);
          }}
        >
          <div className="max-h-[88dvh] w-full max-w-3xl overflow-y-auto rounded-xl border border-border-strong bg-surface p-5 max-sm:p-3 shadow-2xl">
            <HStack justify="end" className="mb-2 max-sm:sticky max-sm:top-0 max-sm:z-10">
              <Button
                type="button"
                size="sm"
                variant="secondary"
                isIconOnly
                icon={<X size={16} />}
                data-testid="close-ai-settings-btn"
                label={ko ? "닫기" : "Close"}
                onClick={() => setOpen(false)}
              />
            </HStack>
            <AIProvidersPanel client={client} />
          </div>
        </div>
      )}
    </>
  );
}
