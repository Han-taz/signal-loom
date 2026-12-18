"use client";

import { Badge } from "@astryxdesign/core/Badge";
import { Button } from "@astryxdesign/core/Button";
import { Card } from "@astryxdesign/core/Card";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { Text } from "@astryxdesign/core/Text";
import { VStack } from "@astryxdesign/core/VStack";
import {
  ChevronDown,
  ChevronUp,
  Moon,
  RefreshCw,
  ShieldCheck,
  X,
} from "lucide-react";
import { useState } from "react";

import type { SleepDigestReceiptRow, SleepMorningDigest } from "@/lib/sleep-schemas";

function formatSignedCurrency(value: string, currency: "USD" | "KRW"): string {
  const isNegative = value.startsWith("-");
  const unsigned = isNegative ? value.slice(1) : value;
  const sign = isNegative ? "-" : "+";
  if (currency === "USD") {
    return `${sign}$${unsigned}`;
  }
  return `${sign}₩${unsigned}`;
}

function outcomeLabel(outcome: string): { label: string; variant: "error" | "warning" | "info" } {
  if (outcome === "macro_blackout_blocked") {
    return { label: "매크로 블랙아웃", variant: "error" };
  }
  if (outcome === "sleep_mode_blocked") {
    return { label: "야간 매수 차단", variant: "warning" };
  }
  return { label: "야간 수량 축소", variant: "info" };
}

function renderDeltaSummary(digest: SleepMorningDigest): {
  headline: string;
  caption: string;
  toneClass: string;
} {
  if (digest.valuation_status === "no_activity") {
    return {
      headline: "차단·축소 없음",
      caption: "간밤 수면 방패에 걸린 신규 매수가 없었어요.",
      toneClass: "text-muted-foreground",
    };
  }
  if (digest.valuation_status === "pending_quote") {
    return {
      headline: "아침 시세 대기 중",
      caption: "실시간 시세를 받아오면 방어한 손실·놓친 상승분을 계산해 드려요.",
      toneClass: "text-warning-text",
    };
  }

  const parts: string[] = [];
  if (digest.estimated_delta_usd !== null) {
    parts.push(formatSignedCurrency(digest.estimated_delta_usd, "USD"));
  }
  if (digest.estimated_delta_krw !== null) {
    parts.push(formatSignedCurrency(digest.estimated_delta_krw, "KRW"));
  }

  const primaryRaw = digest.estimated_delta_usd ?? digest.estimated_delta_krw ?? "0";
  const isNegative = primaryRaw.startsWith("-");
  return {
    headline: parts.join(" / ") || "$0",
    caption: isNegative
      ? "놓친 추정 상승분 (아침 시세 기준 참고치)"
      : "방어한 추정 손실 (아침 시세 기준 참고치)",
    toneClass: isNegative ? "text-loss" : "text-success-text",
  };
}

export interface SleepDigestCardProps {
  digest: SleepMorningDigest;
  onDismiss?: () => void;
  onRefresh?: () => Promise<void>;
}

/**
 * Dismissible morning comparison card (`간밤 야간 방패 요약`).
 * Displays honest counterfactual valuation and expandable overnight receipt rows (F.3).
 */
export function SleepDigestCard({
  digest,
  onDismiss,
  onRefresh,
}: SleepDigestCardProps) {
  const [dismissed, setDismissed] = useState(false);
  const [expanded, setExpanded] = useState(false);
  const [refreshing, setRefreshing] = useState(false);

  if (dismissed) {
    return null;
  }

  const totalBlocked = digest.blocked_buy_count + digest.macro_blackout_block_count;
  const deltaSummary = renderDeltaSummary(digest);

  async function handleRefresh() {
    if (!onRefresh) return;
    setRefreshing(true);
    try {
      await onRefresh();
    } finally {
      setRefreshing(false);
    }
  }

  function handleDismiss() {
    setDismissed(true);
    onDismiss?.();
  }

  return (
    <Card padding={4} data-testid="sleep-digest-card">
      <VStack gap={4}>
        <HStack justify="between" align="center" gap={2}>
          <HStack gap={2} align="center">
            <span className="inline-flex h-8 w-8 items-center justify-center rounded-lg border border-backtest-border bg-backtest-surface text-backtest">
              <Moon size={16} aria-hidden="true" />
            </span>
            <VStack gap={0.5}>
              <HStack gap={2} align="center">
                <Heading level={3}>간밤 야간 방패 요약</Heading>
                <Badge variant="info" label={`${digest.kst_date} KST`} />
              </HStack>
              <Text type="supporting">
                수면 방패가 간밤 막아낸 신규 매수와 정상 실행된 보호 매도를 한눈에 비교해요.
              </Text>
            </VStack>
          </HStack>

          <HStack gap={1} align="center">
            {onRefresh ? (
              <Button
                size="sm"
                variant="ghost"
                label="새로고침"
                isIconOnly
                icon={<RefreshCw size={14} />}
                isLoading={refreshing}
                isDisabled={refreshing}
                onClick={() => void handleRefresh()}
              />
            ) : null}
            <Button
              size="sm"
              variant="ghost"
              label="요약 카드 닫기"
              isIconOnly
              icon={<X size={14} />}
              onClick={handleDismiss}
            />
          </HStack>
        </HStack>

        {/* Summary Metrics Grid */}
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
          <div className="rounded-lg border border-border bg-surface-elevated p-3">
            <Text type="supporting">차단된 매수</Text>
            <div className="sl-tabular mt-1 text-lg font-bold text-foreground">
              {totalBlocked}건
            </div>
            {digest.macro_blackout_block_count > 0 ? (
              <Text type="supporting">매크로 {digest.macro_blackout_block_count}건 포함</Text>
            ) : null}
          </div>

          <div className="rounded-lg border border-border bg-surface-elevated p-3">
            <Text type="supporting">수량 축소 매수</Text>
            <div className="sl-tabular mt-1 text-lg font-bold text-backtest">
              {digest.capped_buy_count}건
            </div>
          </div>

          <div className="rounded-lg border border-success-border bg-success-surface p-3">
            <HStack gap={1} align="center">
              <ShieldCheck size={14} className="text-success-text" aria-hidden="true" />
              <Text type="supporting">허용된 보호 매도</Text>
            </HStack>
            <div className="sl-tabular mt-1 text-lg font-bold text-success-text">
              {digest.protective_sell_count}건
            </div>
          </div>

          <div className="rounded-lg border border-border bg-surface-elevated p-3">
            <Text type="supporting">아침 비교 추정치</Text>
            <div
              data-testid="sleep-digest-delta"
              className={`sl-tabular mt-1 text-lg font-bold ${deltaSummary.toneClass}`}
            >
              {deltaSummary.headline}
            </div>
            <Text type="supporting">{deltaSummary.caption}</Text>
          </div>
        </div>

        {/* Expandable Receipt Rows */}
        {digest.rows.length > 0 ? (
          <VStack gap={2}>
            <HStack justify="between" align="center">
              <Text type="supporting">상세 내역 ({digest.rows.length}건)</Text>
              <Button
                size="sm"
                variant="ghost"
                label={expanded ? "상세 접기" : "상세 영수증 보기"}
                icon={expanded ? <ChevronUp size={14} /> : <ChevronDown size={14} />}
                onClick={() => setExpanded((prev) => !prev)}
              />
            </HStack>

            {expanded ? (
              <VStack gap={2} data-testid="sleep-digest-rows">
                {digest.rows.map((row: SleepDigestReceiptRow) => {
                  const badge = outcomeLabel(row.outcome);
                  return (
                    <div
                      key={row.receipt_id}
                      className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-border bg-surface p-2.5 text-xs"
                    >
                      <HStack gap={2} align="center">
                        <Badge variant={badge.variant} label={badge.label} />
                        <span className="font-semibold text-foreground">
                          {row.symbol.exchange}:{row.symbol.ticker}
                        </span>
                        <span className="sl-tabular text-muted-foreground">
                          {row.original_quantity}주 → {row.executed_quantity}주
                        </span>
                      </HStack>

                      <HStack gap={3} align="center" className="sl-tabular">
                        {row.reference_price && row.morning_price ? (
                          <span className="text-muted-foreground">
                            기준 {row.reference_price} → 아침 {row.morning_price}
                          </span>
                        ) : (
                          <span className="text-warning-text">시세 대기 중</span>
                        )}
                        {row.estimated_delta !== null ? (
                          <span
                            className={`font-semibold ${
                              row.estimated_delta.startsWith("-")
                                ? "text-loss"
                                : "text-success-text"
                            }`}
                          >
                            {formatSignedCurrency(row.estimated_delta, row.currency)}
                          </span>
                        ) : null}
                      </HStack>
                    </div>
                  );
                })}
              </VStack>
            ) : null}
          </VStack>
        ) : null}
      </VStack>
    </Card>
  );
}
