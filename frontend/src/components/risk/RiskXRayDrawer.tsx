"use client";

import { Drawer, DrawerHeader } from "@astryxdesign/core/Drawer";
import { Tab, TabList } from "@astryxdesign/core/TabList";
import { RefreshCw, ShieldAlert, ShieldCheck, ShieldQuestion } from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";

import { BudgetAndLimitsTab } from "@/components/risk/BudgetAndLimitsTab";
import { ConcentrationTab } from "@/components/risk/ConcentrationTab";
import { StressTestTab } from "@/components/risk/StressTestTab";
import { Alert, Badge, Button } from "@/components/ui";
import { RiskApiClient } from "@/lib/risk-api";
import type { RiskHealthStatus, RiskLimitsResponse, RiskXRayReport } from "@/lib/risk-schemas";

export type RiskXRayTabId = "stress" | "concentration" | "budget";

interface RiskXRayDrawerProps {
  isOpen: boolean;
  onOpenChange: (isOpen: boolean) => void;
  client?: RiskApiClient;
  initialReport?: RiskXRayReport | null;
  onReportUpdated?: (report: RiskXRayReport) => void;
  defaultTab?: RiskXRayTabId;
  locale?: "ko" | "en";
}

function healthToneClass(status: RiskHealthStatus | undefined): string {
  if (status === "danger") return "border-danger-border bg-danger-surface text-danger-text";
  if (status === "caution") return "border-warning-border bg-warning-surface text-warning-text";
  if (status === "safe") return "border-success-border bg-success-surface text-success-text";
  return "border-border bg-surface text-muted-foreground";
}

function healthLabel(status: RiskHealthStatus | undefined, isKo: boolean): string {
  if (status === "danger") return isKo ? "위험" : "Danger";
  if (status === "caution") return isKo ? "주의" : "Caution";
  if (status === "safe") return isKo ? "안전" : "Safe";
  return isKo ? "진단 중" : "Scanning";
}

export function RiskXRayDrawer({
  isOpen,
  onOpenChange,
  client: providedClient,
  initialReport = null,
  onReportUpdated,
  defaultTab = "stress",
  locale = "ko",
}: RiskXRayDrawerProps) {
  const isKo = locale === "ko";
  const client = useMemo(() => providedClient ?? new RiskApiClient(), [providedClient]);

  const [activeTab, setActiveTab] = useState<RiskXRayTabId>(defaultTab);
  const [report, setReport] = useState<RiskXRayReport | null>(initialReport);
  const [limits, setLimits] = useState<RiskLimitsResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (initialReport) {
      setReport(initialReport);
    }
  }, [initialReport]);

  const loadData = useCallback(
    async (signal?: AbortSignal) => {
      setLoading(true);
      setError(null);
      try {
        const [nextReport, nextLimits] = await Promise.all([
          client.getRiskXRay(signal),
          client.getRiskLimits(signal),
        ]);
        if (signal?.aborted) return;
        setReport(nextReport);
        // Keep the same object when nothing changed so a refresh cannot wipe an unsaved draft.
        setLimits((prev) =>
          JSON.stringify(prev) === JSON.stringify(nextLimits) ? prev : nextLimits,
        );
        onReportUpdated?.(nextReport);
      } catch (err) {
        if (signal?.aborted) return;
        setError(err instanceof Error ? err.message : String(err));
      } finally {
        if (!signal?.aborted) setLoading(false);
      }
    },
    [client, onReportUpdated],
  );

  useEffect(() => {
    if (!isOpen) return;
    const controller = new AbortController();
    void loadData(controller.signal);
    return () => controller.abort();
  }, [isOpen, loadData]);

  return (
    <Drawer
      isOpen={isOpen}
      onOpenChange={onOpenChange}
      side="end"
      width="min(100vw, 44rem)"
      label={isKo ? "위험 투시경 (Risk X-Ray)" : "Risk X-Ray"}
      data-testid="risk-xray-drawer"
    >
      <div className="flex h-full flex-col gap-4">
        <DrawerHeader
          title={isKo ? "위험 투시경 (Risk X-Ray)" : "Risk X-Ray"}
          subtitle={
            isKo
              ? "폭락장 스트레스 테스트 · 국경초월 편중 · 손실예산 · 안전 한도"
              : "Stress tests · Cross-border concentration · Loss budget · Safety limits"
          }
          onOpenChange={onOpenChange}
          endContent={
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={loading}
              data-testid="risk-xray-refresh"
              onClick={() => void loadData()}
            >
              <RefreshCw size={14} className={loading ? "animate-spin" : ""} />
              {isKo ? "새로고침" : "Refresh"}
            </Button>
          }
        />

        {report ? (
          <div
            className={`flex flex-wrap items-center justify-between gap-2 rounded-lg border px-3 py-2.5 text-xs ${healthToneClass(report.health_status)}`}
            data-testid="risk-xray-summary-banner"
          >
            <div className="flex items-center gap-2 font-semibold">
              {report.health_status === "safe" ? (
                <ShieldCheck size={16} />
              ) : report.health_status === "danger" ? (
                <ShieldAlert size={16} />
              ) : (
                <ShieldQuestion size={16} />
              )}
              <span className="shrink-0">{healthLabel(report.health_status, isKo)}</span>
              <span className="font-normal text-foreground">
                {isKo ? report.health_summary_ko : report.health_summary_en}
              </span>
            </div>
            <Badge tone={report.mode === "live" ? "live" : "paper"}>
              {report.mode.toUpperCase()}
            </Badge>
          </div>
        ) : null}

        {error ? (
          <Alert role="alert" tone="error">
            {error}
          </Alert>
        ) : null}

        <TabList
          role="tablist"
          value={activeTab}
          onChange={(val) => setActiveTab(val as RiskXRayTabId)}
          layout="fill"
          hasDivider
        >
          <Tab
            value="stress"
            label={isKo ? "폭락장 테스트" : "Stress Test"}
            panelId="risk-xray-panel-stress"
          />
          <Tab
            value="concentration"
            label={isKo ? "숨은 편중" : "Concentration"}
            panelId="risk-xray-panel-concentration"
          />
          <Tab
            value="budget"
            label={isKo ? "손실예산 · 한도" : "Budget & Limits"}
            panelId="risk-xray-panel-budget"
          />
        </TabList>

        <div className="min-h-0 flex-1 overflow-y-auto pb-4 max-sm:flex-none max-sm:overflow-visible">
          {activeTab === "stress" ? (
            <div id="risk-xray-panel-stress" role="tabpanel">
              {report ? (
                <StressTestTab report={report} locale={locale} />
              ) : (
                <p className="text-xs text-muted-foreground">
                  {isKo ? "위험 투시경 데이터를 불러오는 중..." : "Loading Risk X-Ray report..."}
                </p>
              )}
            </div>
          ) : null}

          {activeTab === "concentration" ? (
            <div id="risk-xray-panel-concentration" role="tabpanel">
              {report ? (
                <ConcentrationTab report={report} locale={locale} />
              ) : (
                <p className="text-xs text-muted-foreground">
                  {isKo ? "편중 분석 데이터를 불러오는 중..." : "Loading concentration analysis..."}
                </p>
              )}
            </div>
          ) : null}

          {activeTab === "budget" ? (
            <div id="risk-xray-panel-budget" role="tabpanel">
              <BudgetAndLimitsTab
                client={client}
                limits={limits}
                onLimitsUpdated={(next) => {
                  setLimits(next);
                  void loadData();
                }}
                locale={locale}
              />
            </div>
          ) : null}
        </div>
      </div>
    </Drawer>
  );
}
