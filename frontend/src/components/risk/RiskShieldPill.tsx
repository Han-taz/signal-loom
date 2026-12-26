"use client";

import { ShieldAlert, ShieldCheck, ShieldQuestion } from "lucide-react";
import Link from "next/link";
import { useCallback, useEffect, useMemo } from "react";

import { useCopy } from "@/design-system/i18n";
import { RiskApiClient } from "@/lib/risk-api";
import { usePolledResource } from "@/lib/trading/resource";

const CHANGED = "signalloom:risk-changed";

/** Call after a limit changed, so the top bar reads the risk state again. */
export function announceRiskChange(): void {
  window.dispatchEvent(new Event(CHANGED));
}

/** Risk state of the account in the top bar. Opens 설정 > 위험 점검. */
export function RiskShieldPill() {
  const t = useCopy();
  const client = useMemo(() => new RiskApiClient(), []);
  const load = useCallback((signal: AbortSignal) => client.getRiskXRay(signal), [client]);
  const { resource, refresh } = usePolledResource(load, 60_000);
  useEffect(() => {
    const onChange = () => void refresh();
    window.addEventListener(CHANGED, onChange);
    return () => window.removeEventListener(CHANGED, onChange);
  }, [refresh]);

  // An old answer must not keep saying the risk is low.
  const failed = resource.kind === "error" || resource.kind === "stale";
  const report = resource.kind === "ready" ? resource.data : null;
  const labels = { danger: t("높음", "High"), caution: t("주의", "Elevated"), safe: t("낮음", "Low") };
  const problem = failed || (report !== null && report.health_status !== "safe");
  const Icon = problem ? ShieldAlert : report ? ShieldCheck : ShieldQuestion;
  return (
    <Link href="/settings?tab=risk" data-testid="risk-shield-pill" className={`sl-top-item ${problem ? "text-warning-text" : ""}`}
      title={report ? t(report.health_summary_ko, report.health_summary_en) : t("위험 점검 열기", "Open the risk check")}>
      <Icon size={14} aria-hidden />
      <span className="sl-top-label">{t("위험", "Risk")}</span>
      <span className="font-medium" data-testid="risk-shield-status">{failed ? t("확인 안 됨", "Unknown") : report ? labels[report.health_status] : t("확인 중", "Checking")}</span>
    </Link>
  );
}
