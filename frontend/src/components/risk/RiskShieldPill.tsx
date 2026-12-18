"use client";

import { ShieldAlert, ShieldCheck, ShieldQuestion } from "lucide-react";
import { useEffect, useMemo, useState } from "react";

import { RiskXRayDrawer } from "@/components/risk/RiskXRayDrawer";
import { percent } from "@/lib/format";
import { RiskApiClient } from "@/lib/risk-api";
import type { RiskHealthStatus, RiskXRayReport } from "@/lib/risk-schemas";

interface RiskShieldPillProps {
  client?: RiskApiClient;
  pollIntervalMs?: number;
  locale?: "ko" | "en";
}

function pillClass(status: RiskHealthStatus | null): string {
  if (status === "danger") {
    return "border-danger-border bg-danger-surface text-danger-text";
  }
  if (status === "caution") {
    return "border-warning-border bg-warning-surface text-warning-text";
  }
  if (status === "safe") {
    return "border-success-border bg-success-surface text-success-text";
  }
  return "border-border bg-surface-elevated text-muted-foreground";
}

function pillStatusText(status: RiskHealthStatus | null, isKo: boolean): string {
  if (status === "danger") return isKo ? "위험" : "Danger";
  if (status === "caution") return isKo ? "주의" : "Caution";
  if (status === "safe") return isKo ? "안전" : "Safe";
  return isKo ? "진단" : "X-Ray";
}

export function RiskShieldPill({
  client: providedClient,
  pollIntervalMs = 0,
  locale = "ko",
}: RiskShieldPillProps) {
  const isKo = locale === "ko";
  const client = useMemo(() => providedClient ?? new RiskApiClient(), [providedClient]);

  const [report, setReport] = useState<RiskXRayReport | null>(null);
  const [drawerOpen, setDrawerOpen] = useState(false);

  useEffect(() => {
    let active = true;
    const controller = new AbortController();

    async function fetchSummary() {
      try {
        const data = await client.getRiskXRay(controller.signal);
        if (active) setReport(data);
      } catch {
        // Fail-soft in top bar pill; drawer shows detailed error when opened.
      }
    }

    void fetchSummary();
    const timer =
      pollIntervalMs > 0
        ? window.setInterval(() => {
            void fetchSummary();
          }, pollIntervalMs)
        : undefined;

    return () => {
      active = false;
      controller.abort();
      if (timer !== undefined) window.clearInterval(timer);
    };
  }, [client, pollIntervalMs]);

  const status = report?.health_status ?? null;
  const label = pillStatusText(status, isKo);

  return (
    <>
      <button
        type="button"
        data-testid="risk-shield-pill"
        onClick={() => setDrawerOpen(true)}
        title={
          report
            ? isKo
              ? report.health_summary_ko
              : report.health_summary_en
            : isKo
              ? "위험 투시경 열기"
              : "Open Risk X-Ray"
        }
        className={`inline-flex items-center gap-1.5 rounded-full border px-3 py-1 text-xs font-semibold transition-colors hover:border-border-strong ${pillClass(status)}`}
      >
        {status === "safe" ? (
          <ShieldCheck size={14} />
        ) : status === "danger" ? (
          <ShieldAlert size={14} />
        ) : (
          <ShieldQuestion size={14} />
        )}
        <span>{isKo ? "위험 투시경" : "Risk X-Ray"}</span>
        <span className="font-bold" data-testid="risk-shield-status">
          {label}
        </span>
        {report && report.worst_scenario_pnl_pct !== "0" && report.worst_scenario_pnl_pct !== "0.0000" ? (
          <span className="hidden sm:inline sl-tabular">
            ({percent(report.worst_scenario_pnl_pct)})
          </span>
        ) : null}
      </button>

      <RiskXRayDrawer
        isOpen={drawerOpen}
        onOpenChange={setDrawerOpen}
        client={client}
        initialReport={report}
        onReportUpdated={setReport}
        locale={locale}
      />
    </>
  );
}
