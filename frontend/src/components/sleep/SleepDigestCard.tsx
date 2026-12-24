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

import { SLEEP_DIGEST_COPY, type SleepDigestCopy } from "@/components/sleep/sleep-copy";
import { useI18n } from "@/design-system/i18n";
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

function outcomeLabel(outcome: string, t: SleepDigestCopy): { label: string; variant: "error" | "warning" | "info" } {
  if (outcome === "macro_blackout_blocked") {
    return { label: t.outcomeBlackout, variant: "error" };
  }
  if (outcome === "sleep_mode_blocked") {
    return { label: t.outcomeBlocked, variant: "warning" };
  }
  return { label: t.outcomeCapped, variant: "info" };
}

function renderDeltaSummary(digest: SleepMorningDigest, t: SleepDigestCopy): {
  headline: string;
  caption: string;
  toneClass: string;
} {
  if (digest.valuation_status === "no_activity") {
    return {
      headline: t.noneHeadline,
      caption: t.noneCaption,
      toneClass: "text-muted-foreground",
    };
  }
  if (digest.valuation_status === "pending_quote") {
    return {
      headline: t.pendingHeadline,
      caption: t.pendingCaption,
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
      ? t.missedCaption
      : t.avoidedCaption,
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
  const t = SLEEP_DIGEST_COPY[useI18n().locale];
  const [dismissed, setDismissed] = useState(false);
  const [expanded, setExpanded] = useState(false);
  const [refreshing, setRefreshing] = useState(false);

  if (dismissed) {
    return null;
  }

  const totalBlocked = digest.blocked_buy_count + digest.macro_blackout_block_count;
  const deltaSummary = renderDeltaSummary(digest, t);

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
            <span className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-backtest-border bg-backtest-surface text-backtest">
              <Moon size={16} aria-hidden="true" />
            </span>
            <VStack gap={0.5}>
              <HStack gap={2} align="center" wrap="wrap">
                <Heading level={3}>{t.heading}</Heading>
                <Badge variant="info" label={`${digest.kst_date} KST`} />
              </HStack>
              <Text type="supporting">
                {t.intro}
              </Text>
            </VStack>
          </HStack>

          <HStack gap={1} align="center">
            {onRefresh ? (
              <Button
                size="sm"
                variant="ghost"
                label={t.refresh}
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
              label={t.dismiss}
              isIconOnly
              icon={<X size={14} />}
              onClick={handleDismiss}
            />
          </HStack>
        </HStack>

        {/* Summary Metrics Grid */}
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
          <div className="rounded-lg border border-border bg-surface-elevated p-3">
            <Text type="supporting">{t.blockedBuys}</Text>
            <div className="sl-tabular mt-1 text-lg font-bold text-foreground">
              {t.count(totalBlocked)}
            </div>
            {digest.macro_blackout_block_count > 0 ? (
              <Text type="supporting">{t.includesMacro(digest.macro_blackout_block_count)}</Text>
            ) : null}
          </div>

          <div className="rounded-lg border border-border bg-surface-elevated p-3">
            <Text type="supporting">{t.cappedBuys}</Text>
            <div className="sl-tabular mt-1 text-lg font-bold text-backtest">
              {t.count(digest.capped_buy_count)}
            </div>
          </div>

          <div className="rounded-lg border border-success-border bg-success-surface p-3">
            <HStack gap={1} align="center">
              <ShieldCheck size={14} className="text-success-text" aria-hidden="true" />
              <Text type="supporting">{t.protectiveSells}</Text>
            </HStack>
            <div className="sl-tabular mt-1 text-lg font-bold text-success-text">
              {t.count(digest.protective_sell_count)}
            </div>
          </div>

          <div className="rounded-lg border border-border bg-surface-elevated p-3">
            <Text type="supporting">{t.estimate}</Text>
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
              <Text type="supporting">{t.details} ({t.count(digest.rows.length)})</Text>
              <Button
                size="sm"
                variant="ghost"
                label={expanded ? t.collapse : t.expand}
                icon={expanded ? <ChevronUp size={14} /> : <ChevronDown size={14} />}
                onClick={() => setExpanded((prev) => !prev)}
              />
            </HStack>

            {expanded ? (
              <VStack gap={2} data-testid="sleep-digest-rows">
                {digest.rows.map((row: SleepDigestReceiptRow) => {
                  const badge = outcomeLabel(row.outcome, t);
                  return (
                    <div
                      key={row.receipt_id}
                      className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-border bg-surface p-2.5 text-xs"
                    >
                      <HStack gap={2} align="center" wrap="wrap">
                        <Badge variant={badge.variant} label={badge.label} />
                        <span className="font-semibold text-foreground">
                          {row.symbol.exchange}:{row.symbol.ticker}
                        </span>
                        <span className="sl-tabular text-muted-foreground">
                          {t.shares(row.original_quantity)} → {t.shares(row.executed_quantity)}
                        </span>
                      </HStack>

                      <HStack gap={3} align="center" wrap="wrap" className="sl-tabular">
                        {row.reference_price && row.morning_price ? (
                          <span className="text-muted-foreground">
                            {t.reference} {row.reference_price} → {t.morning} {row.morning_price}
                          </span>
                        ) : (
                          <span className="text-warning-text">{t.quotePending}</span>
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
