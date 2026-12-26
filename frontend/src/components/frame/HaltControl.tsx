"use client";

import { CircleCheck, OctagonX, TriangleAlert } from "lucide-react";
import { useState } from "react";

import { HaltDialog, type HaltAction } from "@/components/frame/HaltDialog";
import { useTrading } from "@/components/frame/trading";
import type { HaltState } from "@/components/frame/use-trading-status";
import { Button } from "@/components/ui";
import { useCopy, useI18n, type Locale } from "@/design-system/i18n";
import { haltReasonText } from "@/lib/halt-reason";
import type { KillSwitchState } from "@/lib/schemas";

const lastKnown = (halt: HaltState): KillSwitchState | null => halt.kind === "checking" ? null : halt.kind === "unknown" ? halt.last : halt.state;

/** "마지막으로 확인한 상태: 전체 정지 중, 12. 25. 20:14부터 (변동성)". Null before the first answer. */
export function useLastHaltText(): (state: KillSwitchState | null) => string | null {
  const { locale, messages: { killSwitch: text } } = useI18n();
  const t = useCopy();
  return (state) => {
    if (!state) return null;
    const reason = haltReasonText(state.reason, locale);
    const since = clock(state.updated_at_utc, locale);
    return `${t("마지막으로 확인한 상태", "Last known state")}: ${state.active ? text.statusActive : text.statusDisarmed}, ${t(`${since}부터`, `since ${since}`)}${reason ? ` (${reason})` : ""}`;
  };
}

function clock(iso: string, locale: Locale): string {
  return new Date(iso).toLocaleString(locale, { month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit" });
}

/**
 * Halts all trading, or resumes it. The label changes only after the server confirms (F.2).
 * Neither depends on a status read. While the state is unknown both are offered, because
 * either can be the one the owner needs.
 *
 * `short`: a phone's bar has room for one button. 오늘 offers the other one.
 * `buttonOnly`: also drops the state, while the search field is open there.
 */
export function HaltControl({ short, buttonOnly }: { short?: boolean; buttonOnly?: boolean }) {
  const { safety: { halt } } = useTrading();
  const { messages: { killSwitch: text } } = useI18n();
  const t = useCopy();
  const lastText = useLastHaltText();
  const [dialog, setDialog] = useState<HaltAction | null>(null);

  const summary = { checking: t("확인 중", "Checking"), unknown: text.statusUnknown, halted: text.statusActive, running: text.statusDisarmed }[halt.kind];
  const Icon = halt.kind === "halted" ? OctagonX : halt.kind === "running" ? CircleCheck : TriangleAlert;
  const detail = lastText(lastKnown(halt)) ?? t("아직 서버 답을 받지 못했습니다", "No answer from the server yet");

  return (
    <div className="flex items-center gap-2" role="group" aria-label={text.regionLabel}>
      <span
        data-testid="kill-switch-status"
        hidden={buttonOnly}
        title={detail}
        className={`items-center gap-1.5 text-xs font-medium whitespace-nowrap ${buttonOnly ? "hidden" : "inline-flex"} ${halt.kind === "running" ? "text-muted-foreground" : "text-warning-text"}`}
      >
        <Icon size={15} aria-hidden />
        {summary}
        {halt.kind === "unknown" && halt.last && <span className="sr-only">{detail}</span>}
      </span>
      {halt.kind === "unknown" && !short && (
        <Button size="sm" variant="outline" data-testid="kill-switch-resume" onClick={() => setDialog("resume")}>{text.resumeAction}</Button>
      )}
      {halt.kind === "halted"
        ? <Button size="sm" variant="outline" data-testid="kill-switch-trigger" onClick={() => setDialog("resume")}>{text.resumeAction}</Button>
        : (
          <Button size="sm" data-testid="kill-switch-trigger" onClick={() => setDialog("halt")}>
            <OctagonX size={15} aria-hidden />{text.activateAction}
          </Button>
        )}
      <HaltDialog action={dialog} onClose={() => setDialog(null)} />
    </div>
  );
}
