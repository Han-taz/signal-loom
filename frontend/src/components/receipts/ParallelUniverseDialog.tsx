"use client";

import { Badge } from "@astryxdesign/core/Badge";
import { Card } from "@astryxdesign/core/Card";
import { Dialog, DialogHeader } from "@astryxdesign/core/Dialog";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { Layout, LayoutContent } from "@astryxdesign/core/Layout";
import { SegmentedControl, SegmentedControlItem } from "@astryxdesign/core/SegmentedControl";
import { Text } from "@astryxdesign/core/Text";
import { VStack } from "@astryxdesign/core/VStack";
import { useEffect, useState } from "react";

import { ParallelEquityChart } from "@/components/receipts/ParallelEquityChart";
import type { FetchLike } from "@/lib/api";
import { compactDecimal, formatMoney } from "@/lib/format";
import {
  formatCounterfactualVerdict,
  formatDivergenceStory,
  type ReceiptLocale,
} from "@/lib/plain-receipt";
import { getScheduleCounterfactual } from "@/lib/receipt-api";
import type {
  CounterfactualReport,
  CounterfactualScenario,
} from "@/lib/receipt-schemas";

export interface ParallelUniverseDialogProps {
  isOpen: boolean;
  onOpenChange: (isOpen: boolean) => void;
  scheduleId: string;
  scheduleName?: string;
  onSelectReceipt?: (receiptId: string) => void;
  locale?: ReceiptLocale;
  baseUrl?: string;
  fetchImpl?: FetchLike;
  initialReport?: CounterfactualReport | null;
}

function fmtSignedPct(raw: string): string {
  const cleaned = compactDecimal(raw);
  if (cleaned === "0") return "0%";
  return cleaned.startsWith("-") ? `${cleaned}%` : `+${cleaned}%`;
}

export function ParallelUniverseDialog({
  isOpen,
  onOpenChange,
  scheduleId,
  scheduleName,
  onSelectReceipt,
  locale = "ko",
  baseUrl,
  fetchImpl,
  initialReport = null,
}: ParallelUniverseDialogProps) {
  const [windowDays, setWindowDays] = useState<"7" | "30" | "90">("30");
  const [scenario, setScenario] = useState<CounterfactualScenario>("pure_strategy");
  const [report, setReport] = useState<CounterfactualReport | null>(initialReport);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!isOpen) return;
    if (initialReport && !fetchImpl && windowDays === "30" && scenario === "pure_strategy") {
      setReport(initialReport);
      return;
    }

    const controller = new AbortController();
    setLoading(true);
    setError(null);
    getScheduleCounterfactual(scheduleId, {
      windowDays: Number(windowDays),
      scenario,
      includeManualTrades: true,
      baseUrl,
      fetchImpl,
      signal: controller.signal,
    })
      .then((res) => setReport(res))
      .catch((err: unknown) => {
        if (controller.signal.aborted) return;
        setError(err instanceof Error ? err.message : "Failed to load counterfactual report");
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });

    return () => controller.abort();
  }, [isOpen, scheduleId, windowDays, scenario, baseUrl, fetchImpl, initialReport]);

  const copy =
    locale === "ko"
      ? {
          title: scheduleName ? `평행우주 복기 · ${scheduleName}` : "평행우주 복기",
          subtitle: "실제 내 계좌 결과와 개입 없이 전략대로만 실행했을 때를 비교합니다.",
          windowLabel: "비교 기간",
          scenarioLabel: "비교 기준",
          days7: "7일",
          days30: "30일",
          days90: "90일",
          pureStrategy: "전략 그대로",
          approveAll: "승인만 전부 수락",
          loading: "평행우주 시뮬레이션을 계산하는 중...",
          actualTitle: "실제 내 계좌",
          parallelTitle: "평행우주 전략",
          finalEquity: "최종 자산",
          returnPct: "기간 수익률",
          mdd: "최대 낙폭",
          fills: "체결 횟수",
          fees: "추정 수수료·세금",
          divergencesTitle: "결과를 가른 결정적 순간",
          noDivergences: "선택한 기간 동안 전략과 크게 어긋난 개입 기록이 없습니다.",
          viewReceipt: "영수증 보기",
          disclosure:
            "안내: 평행우주 곡선은 저장된 일봉 종가와 표준 수수료·세금·슬리피지 모델(KRX 수수료 0.015%·매도세 0.18%, US 수수료 0.25%, 슬리피지 5bps)을 기반으로 계산된 반사실 시뮬레이션이며 실제 체결가와 차이가 날 수 있습니다.",
        }
      : {
          title: scheduleName ? `Parallel Universe · ${scheduleName}` : "Parallel Universe",
          subtitle: "Compare observed fills against an uninterrupted deterministic strategy replay.",
          windowLabel: "Window",
          scenarioLabel: "Scenario",
          days7: "7D",
          days30: "30D",
          days90: "90D",
          pureStrategy: "Pure Strategy",
          approveAll: "Approve All Only",
          loading: "Computing parallel-universe replay...",
          actualTitle: "Actual Observed",
          parallelTitle: "Parallel Strategy",
          finalEquity: "Final Equity",
          returnPct: "Return",
          mdd: "Max Drawdown",
          fills: "Fills",
          fees: "Est. Fees & Tax",
          divergencesTitle: "Key Divergences",
          noDivergences: "No significant divergences recorded in this window.",
          viewReceipt: "Open receipt",
          disclosure:
            "Disclosure: Counterfactual curves use persisted daily closes and standard fee/tax/slippage models (KRX 0.015% fee, 0.18% sell tax; US 0.25% fee; 5 bps slippage) and are estimates, not guaranteed live fills.",
        };

  const verdict = report ? formatCounterfactualVerdict(report, locale) : null;
  const heroClass =
    verdict?.tone === "profit"
      ? "sl-outcome-profit p-4"
      : verdict?.tone === "loss"
        ? "sl-outcome-loss p-4"
        : "rounded-lg border border-border bg-surface-elevated p-4";

  return (
    <Dialog
      isOpen={isOpen}
      onOpenChange={onOpenChange}
      width={780}
      maxHeight="88dvh"
      data-testid="parallel-universe-dialog"
    >
      <Layout
        header={
          <DialogHeader
            title={copy.title}
            subtitle={copy.subtitle}
            onOpenChange={onOpenChange}
          />
        }
        content={
          <LayoutContent>
            <VStack gap={4}>
              {/* Window & Scenario Controls */}
              <HStack gap={3} align="center" justify="between" wrap="wrap">
                <SegmentedControl
                  size="sm"
                  label={copy.windowLabel}
                  value={windowDays}
                  onChange={(val) => setWindowDays(val as "7" | "30" | "90")}
                >
                  <SegmentedControlItem value="7" label={copy.days7} />
                  <SegmentedControlItem value="30" label={copy.days30} />
                  <SegmentedControlItem value="90" label={copy.days90} />
                </SegmentedControl>

                <SegmentedControl
                  size="sm"
                  label={copy.scenarioLabel}
                  value={scenario}
                  onChange={(val) => setScenario(val as CounterfactualScenario)}
                >
                  <SegmentedControlItem value="pure_strategy" label={copy.pureStrategy} />
                  <SegmentedControlItem value="approve_all_only" label={copy.approveAll} />
                </SegmentedControl>
              </HStack>

              {error && (
                <div
                  role="alert"
                  className="rounded-md border border-danger-border bg-danger-surface p-3 text-xs text-danger-text"
                >
                  {error}
                </div>
              )}

              {loading && (
                <Text size="sm" color="secondary">
                  {copy.loading}
                </Text>
              )}

              {report && verdict && (
                <>
                  {/* Calm Korean Hero Verdict */}
                  <div className={heroClass} data-testid="parallel-verdict-hero">
                    <Heading level={3}>{verdict.headline}</Heading>
                    <p className="mt-1 text-sm text-muted-foreground">{verdict.subtext}</p>
                  </div>

                  {/* Dual-Line SVG Chart */}
                  {!report.insufficient_data && (
                    <ParallelEquityChart
                      actualCurve={report.actual_curve}
                      counterfactualCurve={report.counterfactual_curve}
                      currency={report.currency}
                      locale={locale}
                    />
                  )}

                  {/* Comparison Metrics */}
                  <div className="sl-metrics-grid sl-tabular">
                    <Card padding={3}>
                      <VStack gap={2}>
                        <Heading level={4}>{copy.actualTitle}</Heading>
                        <dl className="space-y-1 text-xs">
                          <div className="flex justify-between">
                            <dt className="text-muted-foreground">{copy.finalEquity}</dt>
                            <dd className="font-semibold text-foreground">
                              {formatMoney(report.actual_metrics.final_equity, report.currency)}
                            </dd>
                          </div>
                          <div className="flex justify-between">
                            <dt className="text-muted-foreground">{copy.returnPct}</dt>
                            <dd className="font-semibold text-foreground">
                              {fmtSignedPct(report.actual_metrics.return_pct)}
                            </dd>
                          </div>
                          <div className="flex justify-between">
                            <dt className="text-muted-foreground">{copy.mdd}</dt>
                            <dd className="text-foreground">
                              -{compactDecimal(report.actual_metrics.max_drawdown_pct)}%
                            </dd>
                          </div>
                          <div className="flex justify-between">
                            <dt className="text-muted-foreground">{copy.fills}</dt>
                            <dd className="text-foreground">{report.actual_metrics.total_fills}</dd>
                          </div>
                          <div className="flex justify-between">
                            <dt className="text-muted-foreground">{copy.fees}</dt>
                            <dd className="text-foreground">
                              {formatMoney(report.actual_metrics.total_fees, report.currency)}
                            </dd>
                          </div>
                        </dl>
                      </VStack>
                    </Card>

                    <Card padding={3}>
                      <VStack gap={2}>
                        <Heading level={4}>{copy.parallelTitle}</Heading>
                        <dl className="space-y-1 text-xs">
                          <div className="flex justify-between">
                            <dt className="text-muted-foreground">{copy.finalEquity}</dt>
                            <dd className="font-semibold text-backtest">
                              {formatMoney(
                                report.counterfactual_metrics.final_equity,
                                report.currency,
                              )}
                            </dd>
                          </div>
                          <div className="flex justify-between">
                            <dt className="text-muted-foreground">{copy.returnPct}</dt>
                            <dd className="font-semibold text-backtest">
                              {fmtSignedPct(report.counterfactual_metrics.return_pct)}
                            </dd>
                          </div>
                          <div className="flex justify-between">
                            <dt className="text-muted-foreground">{copy.mdd}</dt>
                            <dd className="text-foreground">
                              -{compactDecimal(report.counterfactual_metrics.max_drawdown_pct)}%
                            </dd>
                          </div>
                          <div className="flex justify-between">
                            <dt className="text-muted-foreground">{copy.fills}</dt>
                            <dd className="text-foreground">
                              {report.counterfactual_metrics.total_fills}
                            </dd>
                          </div>
                          <div className="flex justify-between">
                            <dt className="text-muted-foreground">{copy.fees}</dt>
                            <dd className="text-foreground">
                              {formatMoney(
                                report.counterfactual_metrics.total_fees,
                                report.currency,
                              )}
                            </dd>
                          </div>
                        </dl>
                      </VStack>
                    </Card>
                  </div>

                  {/* Clickable Divergence Attribution Cards */}
                  <VStack gap={2}>
                    <Heading level={4}>{copy.divergencesTitle}</Heading>
                    {report.divergences.length === 0 ? (
                      <Text size="sm" color="secondary">
                        {copy.noDivergences}
                      </Text>
                    ) : (
                      <div className="space-y-2" data-testid="parallel-divergences-list">
                        {report.divergences.map((div, idx) => {
                          const story = formatDivergenceStory(div, report.currency, locale);
                          const impactClass =
                            story.impactSign > 0
                              ? "text-profit"
                              : story.impactSign < 0
                                ? "text-loss"
                                : "text-muted-foreground";
                          const clickable = Boolean(div.linked_receipt_id && onSelectReceipt);

                          if (clickable && div.linked_receipt_id) {
                            const targetId = div.linked_receipt_id;
                            return (
                              <button
                                key={`${div.timestamp_utc}-${idx}`}
                                type="button"
                                data-testid={`divergence-card-${targetId}`}
                                onClick={() => onSelectReceipt?.(targetId)}
                                className="w-full rounded-lg border border-border bg-surface p-3 text-left transition-colors hover:border-accent hover:bg-surface-elevated"
                              >
                                <HStack gap={2} align="center" justify="between" wrap="wrap">
                                  <span className="text-sm font-medium text-foreground">
                                    {story.title}
                                  </span>
                                  <HStack gap={2} align="center">
                                    <span className={`sl-tabular text-xs font-semibold ${impactClass}`}>
                                      {story.impactText}
                                    </span>
                                    <Badge variant="info" label={copy.viewReceipt} />
                                  </HStack>
                                </HStack>
                              </button>
                            );
                          }

                          return (
                            <div
                              key={`${div.timestamp_utc}-${idx}`}
                              className="rounded-lg border border-border bg-surface p-3"
                            >
                              <HStack gap={2} align="center" justify="between" wrap="wrap">
                                <span className="text-sm font-medium text-foreground">
                                  {story.title}
                                </span>
                                <span className={`sl-tabular text-xs font-semibold ${impactClass}`}>
                                  {story.impactText}
                                </span>
                              </HStack>
                            </div>
                          );
                        })}
                      </div>
                    )}
                  </VStack>

                  {/* Honest Fee/Tax & Fidelity Disclosure */}
                  <p
                    className="rounded-md border border-border bg-surface-elevated p-3 text-xs text-muted-foreground"
                    data-testid="parallel-fee-disclosure"
                  >
                    {copy.disclosure}
                  </p>
                </>
              )}
            </VStack>
          </LayoutContent>
        }
      />
    </Dialog>
  );
}
