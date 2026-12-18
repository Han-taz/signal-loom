"use client";

import { Badge } from "@astryxdesign/core/Badge";
import { Button } from "@astryxdesign/core/Button";
import { Card } from "@astryxdesign/core/Card";
import { Grid } from "@astryxdesign/core/Grid";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { Text } from "@astryxdesign/core/Text";
import { VStack } from "@astryxdesign/core/VStack";
import {
  ArrowRight,
  ChevronRight,
  Radar,
  RefreshCw,
  Sparkles,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";

import { Alert } from "@/components/ui";
import type { FetchLike } from "@/lib/api";
import { decimalSign, formatMoney, percent } from "@/lib/format";
import { getRadarBriefing, triggerRadarScan } from "@/lib/radar-api";
import type {
  RadarBriefingResponse,
  RadarSignal,
  RadarSignalKind,
} from "@/lib/radar-schemas";

export const RADAR_SIGNAL_LABELS_KO: Record<RadarSignalKind, string> = {
  rsi_oversold: "RSI 과매도",
  dip_pullback: "눌림목 조정",
  turtle_breakout: "20일 신고가 돌파",
  bollinger_bounce: "볼린저 하단 반등",
  disparity_oversold: "이격도 과매도",
  macd_turn: "MACD 양전환",
  us_kr_spillover: "미국→한국 연동",
};

export function buildStudioHandoffUrl(signal: RadarSignal): string {
  const qs = new URLSearchParams({
    exchange: signal.symbol.exchange,
    ticker: signal.symbol.ticker,
    technique: signal.recommended_technique,
  });
  return `/studio?${qs.toString()}`;
}

export function formatSignedPct(fraction: string): string {
  const sign = decimalSign(fraction);
  const formatted = percent(fraction);
  if (sign > 0 && !formatted.startsWith("+")) {
    return `+${formatted}`;
  }
  return formatted;
}

export function pickTopDistinctSignals(
  signals: readonly RadarSignal[],
  limit = 3,
): RadarSignal[] {
  const seen = new Set<string>();
  const picked: RadarSignal[] = [];
  for (const sig of signals) {
    const key = `${sig.symbol.exchange}:${sig.symbol.ticker}`;
    if (seen.has(key)) continue;
    seen.add(key);
    picked.push(sig);
    if (picked.length >= limit) break;
  }
  return picked;
}

function freshnessBadge(
  briefing: RadarBriefingResponse | null,
  scanning: boolean,
): { label: string; variant: "info" | "success" | "warning" | "neutral" } {
  if (scanning || briefing?.is_scanning) {
    return { label: "스캔 중", variant: "info" };
  }
  const scan = briefing?.scan;
  if (!scan) {
    return { label: "스캔 전", variant: "neutral" };
  }
  if (scan.status === "degraded_rate_limit") {
    return { label: "속도 제한 · 캐시 사용", variant: "warning" };
  }
  if (scan.status === "degraded_error") {
    return { label: "일부 조회 지연", variant: "warning" };
  }
  if (briefing.signals.some((sig) => sig.is_stale)) {
    return { label: "일부 지연 데이터", variant: "warning" };
  }
  return { label: "최신 스캔 완료", variant: "success" };
}

export interface RadarBriefingStripProps {
  briefing?: RadarBriefingResponse | null;
  loading?: boolean;
  error?: string | null;
  scanning?: boolean;
  onOpenDrawer?: () => void;
  onTriggerScan?: () => void;
  onSelectSignal?: (signal: RadarSignal) => void;
  fetchImpl?: FetchLike;
  baseUrl?: string;
}

export function RadarBriefingStrip({
  briefing: controlledBriefing,
  loading: controlledLoading,
  error: controlledError,
  scanning: controlledScanning,
  onOpenDrawer,
  onTriggerScan,
  onSelectSignal,
  fetchImpl,
  baseUrl,
}: RadarBriefingStripProps) {
  const isControlled = controlledBriefing !== undefined;
  const [internalBriefing, setInternalBriefing] =
    useState<RadarBriefingResponse | null>(null);
  const [internalLoading, setInternalLoading] = useState(!isControlled);
  const [internalError, setInternalError] = useState<string | null>(null);
  const [internalScanning, setInternalScanning] = useState(false);

  const loadBriefing = useCallback(
    async (signal?: AbortSignal) => {
      if (isControlled) return;
      setInternalLoading(true);
      setInternalError(null);
      try {
        const res = await getRadarBriefing({
          limit: 30,
          fetchImpl,
          baseUrl,
          signal,
        });
        if (!signal?.aborted) {
          setInternalBriefing(res);
        }
      } catch (err) {
        if (!signal?.aborted) {
          setInternalError(
            err instanceof Error ? err.message : "레이더 브리핑을 불러오지 못했습니다.",
          );
        }
      } finally {
        if (!signal?.aborted) {
          setInternalLoading(false);
        }
      }
    },
    [baseUrl, fetchImpl, isControlled],
  );

  useEffect(() => {
    if (isControlled) return;
    const controller = new AbortController();
    void loadBriefing(controller.signal);
    return () => controller.abort();
  }, [isControlled, loadBriefing]);

  const handleScanClick = useCallback(async () => {
    if (onTriggerScan) {
      onTriggerScan();
      return;
    }
    setInternalScanning(true);
    setInternalError(null);
    try {
      await triggerRadarScan({ scope: "tier1", fetchImpl, baseUrl });
      await loadBriefing();
    } catch (err) {
      setInternalError(
        err instanceof Error ? err.message : "시장 스캔 요청에 실패했습니다.",
      );
    } finally {
      setInternalScanning(false);
    }
  }, [baseUrl, fetchImpl, loadBriefing, onTriggerScan]);

  const briefing = isControlled ? controlledBriefing : internalBriefing;
  const loading = controlledLoading ?? internalLoading;
  const error = controlledError ?? internalError;
  const scanning = controlledScanning ?? internalScanning;

  const topSignals = useMemo(
    () => pickTopDistinctSignals(briefing?.signals ?? [], 3),
    [briefing],
  );
  const freshness = freshnessBadge(briefing, scanning);

  return (
    <section
      aria-label="오늘의 기회 레이더"
      data-testid="radar-briefing-strip"
      className="rounded-xl border border-border-strong bg-surface p-5"
    >
      <VStack gap={4}>
        <HStack align="center" justify="between" wrap="wrap" gap={3}>
          <HStack align="center" gap={2} wrap="wrap">
            <span className="sl-icon-pill bg-surface-elevated text-foreground">
              <Radar size={18} />
            </span>
            <VStack gap={1}>
              <HStack align="center" gap={2} wrap="wrap">
                <Heading level={2}>오늘의 기회 레이더</Heading>
                <Badge
                  label={freshness.label}
                  variant={freshness.variant}
                  data-testid="radar-freshness-badge"
                />
                {briefing && briefing.total_signals > 0 && (
                  <Badge
                    label={`${briefing.total_signals}개 포착`}
                    variant="neutral"
                  />
                )}
              </HStack>
              <Text size="sm" color="secondary">
                간밤 미국 증시 연동과 국내·미국 핵심 기술적 신호를 자동으로 추려 드립니다.
              </Text>
            </VStack>
          </HStack>

          <HStack align="center" gap={2} wrap="wrap">
            <Button
              size="sm"
              variant="secondary"
              label={scanning ? "스캔 중..." : "지금 스캔"}
              isDisabled={scanning}
              icon={
                <RefreshCw
                  size={14}
                  className={scanning ? "animate-spin" : ""}
                />
              }
              data-testid="radar-trigger-scan-btn"
              onClick={() => void handleScanClick()}
            />
            {onOpenDrawer && (
              <Button
                size="sm"
                variant="primary"
                label="전체 보기"
                endContent={<ChevronRight size={14} />}
                data-testid="radar-open-drawer-btn"
                onClick={onOpenDrawer}
              />
            )}
          </HStack>
        </HStack>

        {error && (
          <Alert role="alert" tone="warning">
            {error}
          </Alert>
        )}

        {briefing && briefing.bellwethers.length > 0 && (
          <div
            data-testid="radar-bellwether-ribbon"
            className="flex flex-wrap items-center gap-2 rounded-lg border border-border bg-surface-elevated px-3 py-2"
          >
            <Text type="supporting" color="secondary" weight="semibold">
              미국 주도주
            </Text>
            {briefing.bellwethers.slice(0, 5).map((bw) => {
              const sign = decimalSign(bw.change_1d_pct);
              const toneClass =
                sign > 0
                  ? "text-profit"
                  : sign < 0
                    ? "text-loss"
                    : "text-muted-foreground";
              return (
                <span
                  key={`${bw.symbol.exchange}:${bw.symbol.ticker}`}
                  className="inline-flex items-center gap-1.5 rounded-md border border-border bg-surface px-2 py-0.5 text-xs"
                >
                  <span className="font-medium text-foreground">
                    {bw.name_ko}
                  </span>
                  <span className={`sl-tabular font-semibold ${toneClass}`}>
                    {formatSignedPct(bw.change_1d_pct)}
                  </span>
                </span>
              );
            })}
          </div>
        )}

        {loading && !briefing ? (
          <div className="rounded-lg border border-border bg-surface-elevated p-5 text-center">
            <Text size="sm" color="secondary">
              시장 기회 레이더를 불러오는 중입니다...
            </Text>
          </div>
        ) : topSignals.length === 0 ? (
          <div
            data-testid="radar-quiet-market-empty"
            className="rounded-lg border border-border bg-surface-elevated p-5"
          >
            <HStack align="center" justify="between" wrap="wrap" gap={3}>
              <VStack gap={1}>
                <Text weight="semibold">
                  오늘은 조용한 장이에요 · 기준을 통과한 신호가 아직 없습니다
                </Text>
                <Text size="sm" color="secondary">
                  무리한 매매보다 확실한 구간을 기다리는 것이 안전합니다. 최신 시세로 다시 스캔해 볼 수 있어요.
                </Text>
              </VStack>
              <Button
                size="sm"
                variant="secondary"
                label="최신 시세 스캔"
                icon={<RefreshCw size={14} />}
                onClick={() => void handleScanClick()}
              />
            </HStack>
          </div>
        ) : (
          <Grid columns={{ minWidth: 260, max: 3 }} gap={3}>
            {topSignals.map((sig) => {
              const currency = sig.market === "kr" ? "KRW" : "USD";
              const sign = decimalSign(sig.change_1d_pct);
              const changeTone =
                sign > 0
                  ? "text-profit"
                  : sign < 0
                    ? "text-loss"
                    : "text-muted-foreground";
              const studioHref = buildStudioHandoffUrl(sig);

              return (
                <Card
                  key={`${sig.symbol.exchange}:${sig.symbol.ticker}:${sig.signal_kind}`}
                  padding={4}
                  data-testid={`radar-top-card-${sig.symbol.ticker}`}
                >
                  <VStack gap={3}>
                    <HStack align="start" justify="between" gap={2}>
                      <VStack gap={1}>
                        <HStack align="center" gap={1} wrap="wrap">
                          <Badge
                            label={RADAR_SIGNAL_LABELS_KO[sig.signal_kind]}
                            variant={
                              sig.signal_kind === "us_kr_spillover"
                                ? "info"
                                : "neutral"
                            }
                          />
                          {sig.is_stale && (
                            <Badge label="지연 데이터" variant="warning" />
                          )}
                        </HStack>
                        <Heading level={3}>{sig.name_ko}</Heading>
                        <Text type="supporting" color="secondary">
                          {sig.symbol.exchange}:{sig.symbol.ticker}
                          {sig.sector_ko ? ` · ${sig.sector_ko}` : ""}
                        </Text>
                      </VStack>
                      <span className="sl-tabular rounded-md border border-paper-border bg-paper-surface px-2 py-1 text-xs font-semibold text-paper">
                        {sig.score}점
                      </span>
                    </HStack>

                    <HStack align="center" justify="between" gap={2}>
                      <span className="sl-tabular text-base font-semibold text-foreground">
                        {formatMoney(sig.latest_close, currency)}
                      </span>
                      <span className={`sl-tabular text-sm font-semibold ${changeTone}`}>
                        {formatSignedPct(sig.change_1d_pct)}
                      </span>
                    </HStack>

                    <VStack gap={1}>
                      <Text size="sm" weight="semibold">
                        {sig.headline_ko}
                      </Text>
                      <Text type="supporting" color="secondary">
                        {sig.explanation_ko}
                      </Text>
                    </VStack>

                    <HStack align="center" justify="between" gap={2} wrap="wrap">
                      <Button
                        size="sm"
                        variant="primary"
                        href={studioHref}
                        label="스튜디오로 만들기"
                        icon={<Sparkles size={14} />}
                        endContent={<ArrowRight size={13} />}
                        data-testid={`radar-studio-link-${sig.symbol.ticker}`}
                      />
                      {onSelectSignal && (
                        <Button
                          size="sm"
                          variant="ghost"
                          label="근거 보기"
                          onClick={() => onSelectSignal(sig)}
                        />
                      )}
                    </HStack>
                  </VStack>
                </Card>
              );
            })}
          </Grid>
        )}
      </VStack>
    </section>
  );
}
