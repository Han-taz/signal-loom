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

import { useRadarScan } from "@/components/radar/useRadarScan";
import { Alert } from "@/components/ui";
import { useI18n } from "@/design-system/i18n";
import type { FetchLike } from "@/lib/api";
import { decimalSign, formatMoney, productMoney } from "@/lib/format";
import { getRadarBriefing } from "@/lib/radar-api";
import type {
  RadarBriefingResponse,
  RadarSignal,
  RadarSignalKind,
} from "@/lib/radar-schemas";

export const RADAR_SIGNAL_LABELS: Record<
  "ko" | "en",
  Record<RadarSignalKind, string>
> = {
  ko: {
    rsi_oversold: "RSI 과매도",
    dip_pullback: "눌림목 조정",
    turtle_breakout: "20일 신고가 돌파",
    bollinger_bounce: "볼린저 하단 반등",
    disparity_oversold: "이격도 과매도",
    macd_turn: "MACD 양전환",
    us_kr_spillover: "미국→한국 연동",
  },
  en: {
    rsi_oversold: "RSI oversold",
    dip_pullback: "Pullback",
    turtle_breakout: "20-day high breakout",
    bollinger_bounce: "Lower Bollinger bounce",
    disparity_oversold: "Below moving average",
    macd_turn: "MACD turned positive",
    us_kr_spillover: "US→Korea spillover",
  },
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
  // USD formatting is the exact half-up rounding to 2 decimals.
  const formatted = `${productMoney(fraction, "100", "USD").replace("$", "")}%`;
  return decimalSign(formatted) > 0 ? `+${formatted}` : formatted;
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
  ko: boolean,
): { label: string; variant: "info" | "success" | "warning" | "neutral" } {
  if (scanning || briefing?.is_scanning) {
    return { label: ko ? "스캔 중" : "Scanning", variant: "info" };
  }
  const scan = briefing?.scan;
  if (!scan) {
    return { label: ko ? "스캔 전" : "Not scanned yet", variant: "neutral" };
  }
  if (scan.status === "degraded_rate_limit") {
    return { label: ko ? "속도 제한 · 캐시 사용" : "Rate limited · cached data", variant: "warning" };
  }
  if (scan.status === "degraded_error") {
    return { label: ko ? "일부 조회 지연" : "Some lookups failed", variant: "warning" };
  }
  if (briefing.signals.some((sig) => sig.is_stale)) {
    return { label: ko ? "일부 지연 데이터" : "Some data delayed", variant: "warning" };
  }
  return { label: ko ? "최신 스캔 완료" : "Scan up to date", variant: "success" };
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
  const { locale } = useI18n();
  const ko = locale === "ko";
  const isControlled = controlledBriefing !== undefined;
  const [internalBriefing, setInternalBriefing] =
    useState<RadarBriefingResponse | null>(null);
  const [internalLoading, setInternalLoading] = useState(!isControlled);
  const [loadFailure, setLoadFailure] = useState<{ detail: string | null } | null>(null);
  const showBriefing = useCallback((next: RadarBriefingResponse) => {
    setInternalBriefing(next);
    setLoadFailure(null);
  }, []);
  const scan = useRadarScan({
    briefing: internalBriefing,
    onBriefing: showBriefing,
    limit: 30,
    fetchImpl,
    baseUrl,
  });

  const loadBriefing = useCallback(
    async (signal?: AbortSignal) => {
      if (isControlled) return;
      setInternalLoading(true);
      setLoadFailure(null);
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
          setLoadFailure({ detail: err instanceof Error ? err.message : null });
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

  const handleScanClick = onTriggerScan ?? (() => void scan.startScan());

  const briefing = isControlled ? controlledBriefing : internalBriefing;
  const loading = controlledLoading ?? internalLoading;
  const loadError = loadFailure
    ? (loadFailure.detail ??
      (ko ? "레이더 브리핑을 불러오지 못했습니다." : "Could not load the radar briefing."))
    : null;
  const error = controlledError ?? scan.scanError ?? loadError;
  const scanning = controlledScanning ?? scan.scanning;

  const topSignals = useMemo(
    () => pickTopDistinctSignals(briefing?.signals ?? [], 3),
    [briefing],
  );
  const freshness = freshnessBadge(briefing, scanning, ko);

  return (
    <section
      aria-label={ko ? "오늘의 기회 레이더" : "Today's opportunity radar"}
      data-testid="radar-briefing-strip"
      className="rounded-xl border border-border-strong bg-surface p-5 max-sm:p-4"
    >
      <VStack gap={4}>
        <HStack align="center" justify="between" wrap="wrap" gap={3}>
          <HStack align="center" gap={2} wrap="wrap">
            <span className="sl-icon-pill bg-surface-elevated text-foreground max-sm:hidden!">
              <Radar size={18} />
            </span>
            <VStack gap={1}>
              <HStack align="center" gap={2} wrap="wrap">
                <Heading level={2}>{ko ? "오늘의 기회 레이더" : "Today's opportunity radar"}</Heading>
                <Badge
                  label={freshness.label}
                  variant={freshness.variant}
                  data-testid="radar-freshness-badge"
                />
                {briefing && briefing.total_signals > 0 && (
                  <Badge
                    label={ko ? `${briefing.total_signals}개 포착` : `${briefing.total_signals} found`}
                    variant="neutral"
                  />
                )}
              </HStack>
              <Text size="sm" color="secondary">
                {ko
                  ? "간밤 미국 증시 연동과 국내·미국 핵심 기술적 신호를 자동으로 추려 드립니다."
                  : "Overnight US market spillover and key technical signals in Korea and the US, picked automatically."}
              </Text>
            </VStack>
          </HStack>

          <HStack align="center" gap={2} wrap="wrap">
            <Button
              size="sm"
              variant="secondary"
              label={scanning ? (ko ? "스캔 중..." : "Scanning...") : ko ? "지금 스캔" : "Scan now"}
              isDisabled={scanning}
              icon={
                <RefreshCw
                  size={14}
                  className={scanning ? "animate-spin" : ""}
                />
              }
              data-testid="radar-trigger-scan-btn"
              onClick={handleScanClick}
            />
            {onOpenDrawer && (
              <Button
                size="sm"
                variant="primary"
                label={ko ? "전체 보기" : "View all"}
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
              {ko ? "미국 주도주" : "US leaders"}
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
                    {ko ? bw.name_ko : bw.name_en}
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
              {ko ? "시장 기회 레이더를 불러오는 중입니다..." : "Loading the opportunity radar..."}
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
                  {ko
                    ? "오늘은 조용한 장이에요 · 기준을 통과한 신호가 아직 없습니다"
                    : "Quiet market today · No signal has met the criteria yet"}
                </Text>
                <Text size="sm" color="secondary">
                  {ko
                    ? "무리한 매매보다 확실한 구간을 기다리는 것이 안전합니다. 최신 시세로 다시 스캔해 볼 수 있어요."
                    : "Waiting for a clear setup is safer than forcing a trade. You can scan again with the latest prices."}
                </Text>
              </VStack>
              <Button
                size="sm"
                variant="secondary"
                label={ko ? "최신 시세 스캔" : "Scan latest prices"}
                isDisabled={scanning}
                icon={<RefreshCw size={14} />}
                onClick={handleScanClick}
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
                            label={RADAR_SIGNAL_LABELS[locale][sig.signal_kind]}
                            variant={
                              sig.signal_kind === "us_kr_spillover"
                                ? "info"
                                : "neutral"
                            }
                          />
                          {sig.is_stale && (
                            <Badge label={ko ? "지연 데이터" : "Delayed data"} variant="warning" />
                          )}
                        </HStack>
                        <Heading level={3}>{ko ? sig.name_ko : sig.name_en}</Heading>
                        <Text type="supporting" color="secondary">
                          {sig.symbol.exchange}:{sig.symbol.ticker}
                          {sig.sector_ko ? ` · ${sig.sector_ko}` : ""}
                        </Text>
                      </VStack>
                      <span className="sl-tabular shrink-0 rounded-md border border-paper-border bg-paper-surface px-2 py-1 text-xs font-semibold text-paper">
                        {ko ? `${sig.score}점` : `Score ${sig.score}`}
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
                        label={ko ? "스튜디오로 만들기" : "Build in Studio"}
                        icon={<Sparkles size={14} />}
                        endContent={<ArrowRight size={13} />}
                        data-testid={`radar-studio-link-${sig.symbol.ticker}`}
                      />
                      {onSelectSignal && (
                        <Button
                          size="sm"
                          variant="ghost"
                          label={ko ? "근거 보기" : "View evidence"}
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
