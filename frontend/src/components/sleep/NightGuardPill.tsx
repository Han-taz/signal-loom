"use client";

import { Moon, ShieldAlert, TriangleAlert } from "lucide-react";
import Link from "next/link";
import { useEffect } from "react";

import { useCopy, useI18n } from "@/design-system/i18n";
import { macroEventTitle } from "@/lib/macro-events";
import { getSleepModeStatus } from "@/lib/sleep-api";
import { usePolledResource } from "@/lib/trading/resource";

const CHANGED = "signalloom:night-guard-changed";

/** Call after the night guard changed, so the top bar reads it again. */
export function announceNightGuardChange(): void {
  window.dispatchEvent(new Event(CHANGED));
}

/** Night guard state in the top bar. Unknown is never shown as off. Opens 설정 > 야간 보호. */
export function NightGuardPill() {
  const t = useCopy();
  const { locale } = useI18n();
  const { resource, refresh } = usePolledResource(getSleepModeStatus, 60_000);
  useEffect(() => {
    const onChange = () => void refresh();
    window.addEventListener(CHANGED, onChange);
    return () => window.removeEventListener(CHANGED, onChange);
  }, [refresh]);

  const failed = resource.kind === "error" || resource.kind === "stale";
  const status = resource.kind === "ready" ? resource.data.status : null;
  const states = {
    off: t("꺼짐", "Off"), armed: t("대기", "Armed"), active_sleep: t("작동 중", "Active"),
    active_blackout: `${t("발표 전후 매수 막음", "Release window")}${status?.active_blackout_event ? `: ${macroEventTitle(status.active_blackout_event, locale)}` : ""}`,
  };
  const oldCalendar = status?.calendar_health === "stale_or_empty";
  const Icon = failed || status?.effective_state === "active_blackout" ? ShieldAlert : Moon;
  return (
    <Link href="/settings?tab=night" data-testid="sleep-mode-pill" className={`sl-top-item ${failed || oldCalendar ? "text-warning-text" : ""}`}>
      <Icon size={14} aria-hidden />
      <span className="sl-top-label">{t("야간 보호", "Night guard")}</span>
      <span className="font-medium">{failed ? t("확인 안 됨", "Unknown") : status ? states[status.effective_state] : t("확인 중", "Checking")}</span>
      {oldCalendar && <span className="inline-flex items-center gap-1" data-testid="night-calendar-old"><TriangleAlert size={12} aria-hidden /><span className="sl-top-label">{t("경제 일정 만료", "Calendar expired")}</span></span>}
    </Link>
  );
}
