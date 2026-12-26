"use client";

import { Badge } from "@astryxdesign/core/Badge";
import { Card } from "@astryxdesign/core/Card";
import { Drawer, DrawerHeader } from "@astryxdesign/core/Drawer";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { Layout, LayoutContent } from "@astryxdesign/core/Layout";
import { SegmentedControl, SegmentedControlItem } from "@astryxdesign/core/SegmentedControl";
import { Text } from "@astryxdesign/core/Text";
import { VStack } from "@astryxdesign/core/VStack";
import { useEffect, useState } from "react";

import { MESSAGES } from "@/design-system/i18n";
import type { FetchLike } from "@/lib/api";
import { compactDecimal, formatAmount, percent, roundDecimal } from "@/lib/format";
import { describeFailure } from "@/lib/plain-error";
import {
  conditionLabel,
  formatConditionSummary,
  formatOutcomeLabel,
  formatReceiptHeadline,
  formatRiskCheck,
  type ReceiptLocale,
} from "@/lib/plain-receipt";
import { getReceiptDetail, listReceipts } from "@/lib/receipt-api";
import type {
  AIEvaluation,
  DecisionReceiptView,
  EvidenceSnapshot,
  OutcomeGroup,
} from "@/lib/receipt-schemas";

export interface DecisionReceiptDrawerProps {
  isOpen: boolean;
  onOpenChange: (isOpen: boolean) => void;
  scheduleId?: string;
  workflowId?: string;
  symbol?: string;
  orderKey?: string;
  selectedReceiptId?: string | null;
  title?: string;
  locale?: ReceiptLocale;
  baseUrl?: string;
  fetchImpl?: FetchLike;
  initialItems?: readonly DecisionReceiptView[];
}

const GUARD_OUTCOMES: Record<AIEvaluation["guard_outcome"], Record<"ko" | "en", string>> = {
  confirmed: { ko: "동의", en: "Agreed" },
  vetoed_low_confidence: { ko: "확신도가 낮아 보류", en: "Held: low confidence" },
  vetoed_non_inverting: { ko: "반대 의견이라 보류", en: "Held: disagreed" },
  vetoed_fail_closed: { ko: "답이 없어 보류", en: "Held: no answer" },
  skipped_upstream: { ko: "조건이 안 맞아 묻지 않음", en: "Not asked" },
  backtest_deterministic: { ko: "과거 시험이라 통과로 봄", en: "Counted as agreed in a test" },
};

function EvidencePipeline({
  view,
  locale,
}: {
  view: DecisionReceiptView;
  locale: ReceiptLocale;
}) {
  const { receipt, evidence } = view;
  const currency =
    evidence?.portfolio_state?.currency ??
    (receipt.symbol && ["KRX", "NXT"].includes(receipt.symbol.exchange) ? "KRW" : "USD");

  const copy =
    locale === "ko"
      ? {
          step1: "1. 지표와 조건",
          step2: "2. AI 검토",
          step3: "3. 수량과 권한",
          step4: "4. 위험 한도",
          noIndicators: "기록된 기술 지표가 없습니다.",
          noAi: "이 전략에는 AI 검토가 없습니다.",
          aiConfidence: "확신도",
          policy: "주문 권한",
          qty: "수량",
          refPrice: "기준가",
          cash: "주문 가능 현금",
          noRisk: "주문을 만들기 전에 끝나 위험 한도를 볼 일이 없었습니다.",
          techTitle: "기록 번호 (문의하거나 로그에서 찾을 때 씁니다)",
        }
      : {
          step1: "1. Indicators",
          step2: "2. AI 검토",
          step3: "3. Sizing & Policy",
          step4: "4. Risk Checks",
          noIndicators: "No indicator readings recorded.",
          noAi: "No AI evaluation step in this strategy.",
          aiConfidence: "Confidence",
          policy: "Policy",
          qty: "Quantity",
          refPrice: "Ref Price",
          cash: "Available Cash",
          noRisk: "Decision ended prior to order risk evaluation.",
          techTitle: "Technical audit details (Receipt ID & hash)",
        };

  return (
    <VStack gap={3} data-testid="receipt-evidence-pipeline">
      {/* Step 1: Indicators & Conditions */}
      <Card padding={3}>
        <VStack gap={2}>
          <Heading level={4}>{copy.step1}</Heading>
          {evidence && (evidence.indicators.length > 0 || evidence.conditions.length > 0) ? (
            <div className="space-y-1.5 text-xs">
              {evidence.indicators.map((ind) => (
                <div
                  key={ind.node_id}
                  className="sl-tabular flex items-center justify-between gap-2 rounded-md bg-surface-elevated px-2.5 py-1.5"
                >
                  <span className="font-medium text-foreground">
                    {conditionLabel(`${ind.indicator.toUpperCase()}(${ind.period})`, locale)}
                  </span>
                  <span className="text-muted-foreground">
                    {ind.value !== null ? roundDecimal(ind.value, 4) : "—"}
                  </span>
                </div>
              ))}
              {evidence.conditions.map((cond) => (
                <div
                  key={cond.node_id}
                  className="flex items-center justify-between gap-2 rounded-md border border-border px-2.5 py-1.5"
                >
                  <span className="text-foreground">
                    {formatConditionSummary(cond, locale)}
                  </span>
                  <Badge
                    variant={cond.passed ? "success" : "neutral"}
                    label={cond.passed ? (locale === "ko" ? "충족" : "Pass") : (locale === "ko" ? "미달" : "Wait")}
                  />
                </div>
              ))}
            </div>
          ) : (
            <Text size="sm" color="secondary">
              {copy.noIndicators}
            </Text>
          )}
        </VStack>
      </Card>

      {/* Step 2: AI Evaluation */}
      <Card padding={3}>
        <VStack gap={2}>
          <Heading level={4}>{copy.step2}</Heading>
          {evidence?.ai_evaluation ? (
            <div className="space-y-1.5 text-xs">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="font-medium text-foreground">
                  <span data-original>{evidence.ai_evaluation.model || (locale === "ko" ? "AI 검토" : "AI review")}</span>
                </span>
                <Badge
                  variant={
                    evidence.ai_evaluation.guard_outcome === "confirmed"
                      ? "success"
                      : evidence.ai_evaluation.guard_outcome.startsWith("vetoed")
                        ? "warning"
                        : "neutral"
                  }
                  label={GUARD_OUTCOMES[evidence.ai_evaluation.guard_outcome][locale]}
                />
              </div>
              <div className="sl-tabular text-muted-foreground">
                {copy.aiConfidence}: {percent(evidence.ai_evaluation.confidence, 2)} /{" "}
                {percent(evidence.ai_evaluation.min_confidence, 2)}
              </div>
              {evidence.ai_evaluation.rationale && (
                <p data-original className="rounded-md bg-surface-elevated p-2 text-foreground">
                  {evidence.ai_evaluation.rationale}
                </p>
              )}
            </div>
          ) : (
            <Text size="sm" color="secondary">
              {copy.noAi}
            </Text>
          )}
        </VStack>
      </Card>

      {/* Step 3: Sizing & Policy */}
      <Card padding={3}>
        <VStack gap={2}>
          <Heading level={4}>{copy.step3}</Heading>
          <div className="sl-tabular grid grid-cols-2 gap-2 text-xs">
            <div className="rounded-md bg-surface-elevated p-2">
              <div className="text-muted-foreground">{copy.policy}</div>
              <div className="mt-0.5 font-semibold text-foreground">
                {receipt.execution_policy ? MESSAGES[locale].autopilot.policies[receipt.execution_policy] : locale === "ko" ? "직접 낸 주문" : "Placed by you"}
              </div>
            </div>
            <div className="rounded-md bg-surface-elevated p-2">
              <div className="text-muted-foreground">{copy.qty}</div>
              <div className="mt-0.5 font-semibold text-foreground">
                {receipt.quantity !== null
                  ? `${compactDecimal(receipt.quantity)} (${receipt.side ? MESSAGES[locale].orderSide[receipt.side] : "—"})`
                  : evidence?.sizing_target_qty !== null && evidence?.sizing_target_qty !== undefined
                    ? `${compactDecimal(evidence.sizing_target_qty)}`
                    : "—"}
              </div>
            </div>
            <div className="rounded-md bg-surface-elevated p-2">
              <div className="text-muted-foreground">{copy.refPrice}</div>
              <div className="mt-0.5 font-semibold text-foreground">
                {receipt.reference_price !== null
                  ? formatAmount(receipt.reference_price, currency, locale)
                  : "—"}
              </div>
            </div>
            <div className="rounded-md bg-surface-elevated p-2">
              <div className="text-muted-foreground">{copy.cash}</div>
              <div className="mt-0.5 font-semibold text-foreground">
                {evidence?.portfolio_state
                  ? formatAmount(evidence.portfolio_state.cash_available, evidence.portfolio_state.currency, locale)
                  : "—"}
              </div>
            </div>
          </div>
        </VStack>
      </Card>

      {/* Step 4: Risk Checks */}
      <Card padding={3}>
        <VStack gap={2}>
          <Heading level={4}>{copy.step4}</Heading>
          {evidence && evidence.risk_checks.length > 0 ? (
            <div className="space-y-1.5 text-xs">
              {evidence.risk_checks.map((chk, idx) => {
                const formatted = formatRiskCheck(chk, locale);
                return (
                  <div
                    key={`${chk.rule_code}-${idx}`}
                    className="sl-tabular flex items-center justify-between gap-2 rounded-md border border-border px-2.5 py-1.5"
                  >
                    <div className="min-w-0">
                      <div className="font-medium text-foreground">{formatted.label}</div>
                      {formatted.summary ? (
                        <div className="text-muted-foreground">{formatted.summary}</div>
                      ) : null}
                    </div>
                    <Badge
                      variant={formatted.passed ? "success" : "error"}
                      label={
                        formatted.passed
                          ? locale === "ko"
                            ? "통과"
                            : "Pass"
                          : locale === "ko"
                            ? "차단"
                            : "Block"
                      }
                    />
                  </div>
                );
              })}
            </div>
          ) : (
            <Text size="sm" color="secondary">
              {copy.noRisk}
            </Text>
          )}
        </VStack>
      </Card>

      {/* Collapsed Technical Footer */}
      <details
        className="rounded-md border border-border bg-surface-elevated p-3 text-xs text-muted-foreground"
        data-testid="receipt-technical-footer"
      >
        <summary className="font-medium text-foreground">{copy.techTitle}</summary>
        <dl data-code className="sl-tabular mt-2 grid grid-cols-1 gap-1 font-mono">
          <div>receipt_id: {receipt.receipt_id}</div>
          {receipt.run_id && <div>run_id: {receipt.run_id}</div>}
          {receipt.evidence_hash && <div>evidence_hash: {receipt.evidence_hash}</div>}
          {receipt.order_idempotency_key && (
            <div>order_key: {receipt.order_idempotency_key}</div>
          )}
          <div>decided_at_utc: {receipt.decided_at_utc}</div>
          <div>last_observed_at_utc: {receipt.last_observed_at_utc}</div>
        </dl>
      </details>
    </VStack>
  );
}

export function DecisionReceiptDrawer({
  isOpen,
  onOpenChange,
  scheduleId,
  workflowId,
  symbol,
  orderKey,
  selectedReceiptId = null,
  title,
  locale = "ko",
  baseUrl,
  fetchImpl,
  initialItems,
}: DecisionReceiptDrawerProps) {
  const [outcomeGroup, setOutcomeGroup] = useState<OutcomeGroup>("all");
  const [items, setItems] = useState<DecisionReceiptView[]>(
    initialItems ? [...initialItems] : [],
  );
  const [activeId, setActiveId] = useState<string | null>(selectedReceiptId);
  const [detailEvidence, setDetailEvidence] = useState<Record<string, EvidenceSnapshot | null>>({});
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (selectedReceiptId) {
      setActiveId(selectedReceiptId);
    }
  }, [selectedReceiptId]);

  useEffect(() => {
    if (!isOpen) return;
    if (initialItems && !fetchImpl && outcomeGroup === "all") {
      setItems([...initialItems]);
      setActiveId((prev) => prev ?? selectedReceiptId ?? initialItems[0]?.receipt.receipt_id ?? null);
      return;
    }

    const controller = new AbortController();
    setLoading(true);
    setError(null);
    listReceipts({
      scheduleId,
      workflowId,
      symbol,
      orderKey,
      outcomeGroup,
      limit: 50,
      baseUrl,
      fetchImpl,
      signal: controller.signal,
    })
      .then((rows) => {
        setItems(rows);
        setActiveId((prev) => {
          if (selectedReceiptId && rows.some((r) => r.receipt.receipt_id === selectedReceiptId)) {
            return selectedReceiptId;
          }
          if (prev && rows.some((r) => r.receipt.receipt_id === prev)) {
            return prev;
          }
          return rows[0]?.receipt.receipt_id ?? null;
        });
      })
      .catch((err: unknown) => {
        if (controller.signal.aborted) return;
        setError(describeFailure(err));
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });

    return () => controller.abort();
  }, [
    isOpen,
    scheduleId,
    workflowId,
    symbol,
    orderKey,
    outcomeGroup,
    selectedReceiptId,
    baseUrl,
    fetchImpl,
    initialItems,
  ]);

  // Fetch full detail if selected receipt isn't in the list or lacks evidence
  useEffect(() => {
    if (!isOpen || !activeId) return;
    const match = items.find((i) => i.receipt.receipt_id === activeId);
    if (match?.evidence) return;
    if (activeId in detailEvidence) return;
    if (initialItems && !fetchImpl) return;

    const controller = new AbortController();
    getReceiptDetail(activeId, { baseUrl, fetchImpl, signal: controller.signal })
      .then((detail) => {
        setDetailEvidence((prev) => ({ ...prev, [activeId]: detail.evidence }));
        setItems((prev) =>
          prev.some((i) => i.receipt.receipt_id === detail.receipt.receipt_id)
            ? prev
            : [detail, ...prev],
        );
      })
      .catch(() => {
        // Detail lookup is best-effort when list already has receipt summary
      });
    return () => controller.abort();
  }, [isOpen, activeId, items, detailEvidence, baseUrl, fetchImpl, initialItems]);

  const activeView = items.find((item) => item.receipt.receipt_id === activeId) ?? items[0] ?? null;
  const resolvedView: DecisionReceiptView | null = activeView
    ? {
        receipt: activeView.receipt,
        evidence: activeView.evidence ?? detailEvidence[activeView.receipt.receipt_id] ?? null,
      }
    : null;

  const drawerTitle =
    title ?? (locale === "ko" ? "판단 기록" : "Decision Receipts");
  const filterLabels =
    locale === "ko"
      ? {
          aria: "판단 기록 거르기",
          all: "전체",
          non_trade: "안 산 이유",
          trade: "주문·체결",
          intervention: "내 개입",
          empty: "이 조건에 맞는 기록이 없습니다.",
          loading: "판단 기록을 불러오는 중",
        }
      : {
          aria: "Decision receipt outcome filter",
          all: "All",
          non_trade: "Why No Trade",
          trade: "Orders & Fills",
          intervention: "Interventions",
          empty: "No decision receipts match this filter yet.",
          loading: "Loading decision receipts...",
        };

  return (
    <Drawer
      isOpen={isOpen}
      onOpenChange={onOpenChange}
      label={drawerTitle}
      width={560}
      data-testid="decision-receipt-drawer"
    >
      <Layout
        header={
          <DrawerHeader
            title={drawerTitle}
            subtitle={
              locale === "ko"
                ? "산 이유와 사지 않은 이유를 근거와 함께 봅니다."
                : "Inspect why every trade happened — and why non-trades were skipped."
            }
            onOpenChange={onOpenChange}
          />
        }
        content={
          <LayoutContent>
            <VStack gap={4}>
              <SegmentedControl
                size="sm"
                label={filterLabels.aria}
                value={outcomeGroup}
                onChange={(val) => setOutcomeGroup(val as OutcomeGroup)}
              >
                <SegmentedControlItem value="all" label={filterLabels.all} />
                <SegmentedControlItem value="non_trade" label={filterLabels.non_trade} />
                <SegmentedControlItem value="trade" label={filterLabels.trade} />
                <SegmentedControlItem value="intervention" label={filterLabels.intervention} />
              </SegmentedControl>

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
                  {filterLabels.loading}
                </Text>
              )}

              {!loading && items.length === 0 && (
                <div className="rounded-lg border border-border bg-surface-elevated p-4 text-center text-sm text-muted-foreground">
                  {filterLabels.empty}
                </div>
              )}

              {items.length > 0 && (
                <div className="space-y-2" data-testid="receipt-list">
                  {items.map((item) => {
                    const { receipt, evidence } = item;
                    const outcomeInfo = formatOutcomeLabel(receipt.outcome, locale, receipt.primary_reason_code);
                    const headline = formatReceiptHeadline(receipt, evidence, locale);
                    const isSelected = resolvedView?.receipt.receipt_id === receipt.receipt_id;
                    return (
                      <button
                        key={receipt.receipt_id}
                        type="button"
                        data-testid={`receipt-item-${receipt.receipt_id}`}
                        onClick={() => setActiveId(receipt.receipt_id)}
                        className={`w-full rounded-lg border p-3 text-left transition-colors ${
                          isSelected
                            ? "border-accent bg-surface-elevated"
                            : "border-border bg-surface hover:bg-surface-elevated"
                        }`}
                      >
                        <HStack gap={2} align="center" justify="between" wrap="wrap">
                          <HStack gap={1.5} align="center" wrap="wrap">
                            <Badge variant={outcomeInfo.variant} label={outcomeInfo.label} />
                            {receipt.symbol && (
                              <span className="text-xs font-semibold text-foreground">
                                {receipt.symbol.ticker}
                              </span>
                            )}
                            {receipt.repeat_count > 1 && (
                              <span data-testid={`repeat-badge-${receipt.receipt_id}`}>
                                <Badge
                                  variant="neutral"
                                  label={
                                    locale === "ko"
                                      ? `${receipt.repeat_count}회 연속`
                                      : `${receipt.repeat_count}x repeated`
                                  }
                                />
                              </span>
                            )}
                          </HStack>
                          <span className="sl-tabular text-xs text-muted-foreground">
                            {new Date(receipt.last_observed_at_utc).toLocaleString(locale, { month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hourCycle: "h23" })}
                          </span>
                        </HStack>
                        <p className="mt-1.5 text-sm font-medium text-foreground">{headline}</p>
                      </button>
                    );
                  })}
                </div>
              )}

              {resolvedView && <EvidencePipeline view={resolvedView} locale={locale} />}
            </VStack>
          </LayoutContent>
        }
      />
    </Drawer>
  );
}
