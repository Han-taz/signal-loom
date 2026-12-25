"use client";

import { Badge } from "@astryxdesign/core/Badge";
import { Button } from "@astryxdesign/core/Button";
import { Card } from "@astryxdesign/core/Card";
import { Drawer, DrawerHeader } from "@astryxdesign/core/Drawer";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import {
  SegmentedControl,
  SegmentedControlItem,
} from "@astryxdesign/core/SegmentedControl";
import { Text } from "@astryxdesign/core/Text";
import { VStack } from "@astryxdesign/core/VStack";
import {
  ArrowRight,
  ChevronDown,
  ChevronUp,
  RefreshCw,
  ShieldAlert,
  ShoppingCart,
  Sparkles,
} from "lucide-react";
import { useCallback, useMemo, useState } from "react";

import {
  buildStudioHandoffUrl,
  formatSignedPct,
  RADAR_SIGNAL_LABELS,
} from "@/components/radar/RadarBriefingStrip";
import {
  Alert,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui";
import { useI18n } from "@/design-system/i18n";
import { SignalLoomApiClient, type FetchLike } from "@/lib/api";
import { decimalSign, formatMoney } from "@/lib/format";
import { getEvidenceSnapshot } from "@/lib/radar-api";
import type {
  ConditionEvaluation,
  EvidenceSnapshot,
  RadarBriefingResponse,
  RadarMarketFilter,
  RadarSignal,
  RadarSignalKind,
} from "@/lib/radar-schemas";
import {
  isDefiniteRejection,
  endedOrderReason,
  isUnresolvedOrderStatus,
  reuseUnresolvedIntent,
  settleIntent,
  unconfirmedOrderMessage,
} from "@/lib/order-status";
import { humanizeRiskReasons, orderCurrency, riskRejectionMessage } from "@/lib/risk-reason";
import type { OrderIntentRequest, OrderRecord } from "@/lib/schemas";

const ALL_SIGNAL_KINDS: readonly RadarSignalKind[] = [
  "us_kr_spillover",
  "rsi_oversold",
  "dip_pullback",
  "turtle_breakout",
  "bollinger_bounce",
  "disparity_oversold",
  "macd_turn",
];

const OPERATOR_LABELS: Record<
  ConditionEvaluation["operator"],
  Record<"ko" | "en", string>
> = {
  gt: { ko: ">", en: ">" },
  gte: { ko: "≥", en: "≥" },
  lt: { ko: "<", en: "<" },
  lte: { ko: "≤", en: "≤" },
  crosses_above: { ko: "상향 돌파", en: "crosses above" },
  crosses_below: { ko: "하향 돌파", en: "crosses below" },
};

export interface RadarDrawerProps {
  isOpen: boolean;
  onOpenChange: (isOpen: boolean) => void;
  briefing: RadarBriefingResponse | null;
  safetyBlocked: boolean;
  safetyReason?: string;
  scanning?: boolean;
  onTriggerScan?: () => void;
  onSubmitPracticeOrder?: (intent: OrderIntentRequest) => Promise<OrderRecord>;
  fetchImpl?: FetchLike;
  baseUrl?: string;
  apiClient?: SignalLoomApiClient;
}

export function RadarDrawer({
  isOpen,
  onOpenChange,
  briefing,
  safetyBlocked,
  safetyReason,
  scanning = false,
  onTriggerScan,
  onSubmitPracticeOrder,
  fetchImpl,
  baseUrl,
  apiClient,
}: RadarDrawerProps) {
  const { locale } = useI18n();
  const ko = locale === "ko";
  const [marketFilter, setMarketFilter] = useState<RadarMarketFilter>("all");
  const [kindFilter, setKindFilter] = useState<RadarSignalKind | "all">("all");

  const [expandedEvidenceHash, setExpandedEvidenceHash] = useState<string | null>(
    null,
  );
  const [evidenceCache, setEvidenceCache] = useState<
    Record<string, EvidenceSnapshot>
  >({});
  const [loadingEvidenceHash, setLoadingEvidenceHash] = useState<string | null>(
    null,
  );
  const [evidenceError, setEvidenceError] = useState<string | null>(null);

  const [practiceTargetHash, setPracticeTargetHash] = useState<string | null>(
    null,
  );
  const [submittingOrder, setSubmittingOrder] = useState(false);
  const [orderResult, setOrderResult] = useState<{
    hash: string;
    record: OrderRecord;
  } | null>(null);
  const [orderError, setOrderError] = useState<string | null>(null);

  const filteredSignals = useMemo(() => {
    const raw = briefing?.signals ?? [];
    return raw.filter((sig) => {
      if (marketFilter === "kr" && sig.market !== "kr") return false;
      if (marketFilter === "us" && sig.market !== "us") return false;
      if (
        marketFilter === "spillover" &&
        sig.signal_kind !== "us_kr_spillover"
      ) {
        return false;
      }
      if (kindFilter !== "all" && sig.signal_kind !== kindFilter) return false;
      return true;
    });
  }, [briefing, kindFilter, marketFilter]);

  const handleToggleEvidence = useCallback(
    async (signal: RadarSignal) => {
      if (expandedEvidenceHash === signal.evidence_hash) {
        setExpandedEvidenceHash(null);
        return;
      }
      setExpandedEvidenceHash(signal.evidence_hash);
      setEvidenceError(null);
      if (evidenceCache[signal.evidence_hash]) {
        return;
      }
      setLoadingEvidenceHash(signal.evidence_hash);
      try {
        const snapshot = await getEvidenceSnapshot(signal.evidence_hash, {
          fetchImpl,
          baseUrl,
        });
        setEvidenceCache((prev) => ({
          ...prev,
          [signal.evidence_hash]: snapshot,
        }));
      } catch (err) {
        setEvidenceError(
          err instanceof Error
            ? err.message
            : ko
              ? "근거 스냅샷을 불러오지 못했습니다."
              : "Could not load the evidence snapshot.",
        );
      } finally {
        setLoadingEvidenceHash(null);
      }
    },
    [baseUrl, evidenceCache, expandedEvidenceHash, fetchImpl, ko],
  );

  const handlePracticeOrderSubmit = useCallback(
    async (signal: RadarSignal) => {
      // F.2 fail-closed guard: never submit when safetyBlocked is active
      if (safetyBlocked || submittingOrder) return;
      setSubmittingOrder(true);
      setOrderError(null);
      setOrderResult(null);

      const isKr = signal.symbol.exchange === "KRX" || signal.symbol.exchange === "NXT";
      const reasonContext = { locale, currency: orderCurrency(signal.symbol) };
      // One share of one stock is the logical order. A rescan changes the price and evidence hash.
      const orderSignature = `radar-practice:${signal.symbol.exchange}:${signal.symbol.ticker}`;
      const intent = reuseUnresolvedIntent(orderSignature, {
        strategy_id: "radar-practice-1share",
        run_id: `radar-${signal.evidence_hash.slice(0, 16)}-${Date.now()}`,
        symbol: signal.symbol,
        side: "buy",
        quantity: "1",
        spec: isKr
          ? { kind: "market" }
          : { kind: "limit", limit_price: signal.latest_close },
        reference_price: signal.latest_close,
        rationale: ko
          ? `Market Radar 1주 연습 주문 (${RADAR_SIGNAL_LABELS.ko[signal.signal_kind]})`
          : `Market Radar 1-share practice order (${RADAR_SIGNAL_LABELS.en[signal.signal_kind]})`,
      });

      try {
        let record: OrderRecord;
        if (onSubmitPracticeOrder) {
          record = await onSubmitPracticeOrder(intent);
        } else {
          const client =
            apiClient ?? new SignalLoomApiClient(baseUrl, fetchImpl);
          record = await client.submitOrderIntent(intent);
        }
        if (isUnresolvedOrderStatus(record.status)) {
          setOrderError(unconfirmedOrderMessage(ko));
          return;
        }
        settleIntent(orderSignature);
        const ended = endedOrderReason(record);
        if (ended) {
          setOrderError(humanizeRiskReasons(ended, reasonContext).join(" "));
          return;
        }
        setOrderResult({ hash: signal.evidence_hash, record });
      } catch (err) {
        if (isDefiniteRejection(err)) settleIntent(orderSignature);
        setOrderError(
          riskRejectionMessage(err, reasonContext) ??
            (err instanceof Error
              ? err.message
              : ko
                ? "연습 주문 제출에 실패했습니다."
                : "The practice order could not be submitted."),
        );
      } finally {
        setSubmittingOrder(false);
      }
    },
    [
      apiClient,
      baseUrl,
      fetchImpl,
      ko,
      locale,
      onSubmitPracticeOrder,
      safetyBlocked,
      submittingOrder,
    ],
  );

  const scanSubtitle = briefing?.scan
    ? ko
      ? `총 ${briefing.total_signals}개 신호 · ${briefing.scan.symbols_scored}개 종목 분석 완료`
      : `${briefing.total_signals} signals · ${briefing.scan.symbols_scored} stocks analyzed`
    : ko
      ? "스캔을 실행하면 오늘의 기회 종목이 정리됩니다"
      : "Run a scan to list today's opportunities";

  return (
    <Drawer
      isOpen={isOpen}
      onOpenChange={onOpenChange}
      side="end"
      width={640}
      label={ko ? "오늘의 기회 레이더" : "Today's opportunity radar"}
      data-testid="radar-drawer"
    >
      <VStack gap={4}>
        <DrawerHeader
          title={ko ? "오늘의 기회 레이더" : "Today's opportunity radar"}
          subtitle={scanSubtitle}
          onOpenChange={onOpenChange}
          endContent={
            onTriggerScan ? (
              <Button
                size="sm"
                variant="secondary"
                label={scanning ? (ko ? "스캔 중..." : "Scanning...") : ko ? "재스캔" : "Rescan"}
                isDisabled={scanning}
                icon={
                  <RefreshCw
                    size={14}
                    className={scanning ? "animate-spin" : ""}
                  />
                }
                onClick={onTriggerScan}
              />
            ) : undefined
          }
        />

        {safetyBlocked && (
          <Alert role="alert" tone="error" data-testid="radar-safety-blocked-banner">
            {safetyReason ||
              (ko
                ? "긴급 정지(Kill Switch)가 켜져 있거나 안전 상태를 확인할 수 없어 연습 주문이 잠겨 있습니다."
                : "Practice orders are locked because the Kill Switch is on or the safety status could not be verified.")}
          </Alert>
        )}

        <VStack gap={3}>
          <SegmentedControl
            value={marketFilter}
            onChange={(next) => setMarketFilter(next as RadarMarketFilter)}
            label={ko ? "시장 필터" : "Market filter"}
          >
            <SegmentedControlItem value="all" label={ko ? "전체" : "All"} />
            <SegmentedControlItem value="kr" label={ko ? "국내" : "Korea"} />
            <SegmentedControlItem value="us" label={ko ? "미국" : "US"} />
            <SegmentedControlItem value="spillover" label={ko ? "미국→한국 연동" : "US→Korea spillover"} />
          </SegmentedControl>

          <HStack gap={2} wrap="wrap" align="center" aria-label={ko ? "신호 유형 필터" : "Signal type filter"}>
            <Button
              size="sm"
              variant={kindFilter === "all" ? "primary" : "secondary"}
              label={ko ? "전체 신호" : "All signals"}
              aria-pressed={kindFilter === "all"}
              data-testid="radar-filter-chip-all"
              onClick={() => setKindFilter("all")}
            />
            {ALL_SIGNAL_KINDS.map((kind) => (
              <Button
                key={kind}
                size="sm"
                variant={kindFilter === kind ? "primary" : "secondary"}
                label={RADAR_SIGNAL_LABELS[locale][kind]}
                aria-pressed={kindFilter === kind}
                data-testid={`radar-filter-chip-${kind}`}
                onClick={() => setKindFilter(kind)}
              />
            ))}
          </HStack>
        </VStack>

        {filteredSignals.length === 0 ? (
          <div
            data-testid="radar-drawer-empty"
            className="rounded-lg border border-border bg-surface-elevated p-6 text-center"
          >
            <Text size="sm" color="secondary">
              {ko ? "선택한 필터 조건에 해당하는 신호가 없습니다." : "No signals match the selected filters."}
            </Text>
          </div>
        ) : (
          <VStack gap={3}>
            {filteredSignals.map((sig) => {
              const currency = sig.market === "kr" ? "KRW" : "USD";
              const sign = decimalSign(sig.change_1d_pct);
              const changeTone =
                sign > 0
                  ? "text-profit"
                  : sign < 0
                    ? "text-loss"
                    : "text-muted-foreground";
              const studioHref = buildStudioHandoffUrl(sig);
              const isEvidenceOpen = expandedEvidenceHash === sig.evidence_hash;
              const evidence = evidenceCache[sig.evidence_hash];
              const isPracticeOpen = practiceTargetHash === sig.evidence_hash;
              const isKr =
                sig.symbol.exchange === "KRX" || sig.symbol.exchange === "NXT";

              return (
                <Card
                  key={`${sig.symbol.exchange}:${sig.symbol.ticker}:${sig.signal_kind}:${sig.evidence_hash}`}
                  padding={4}
                  data-testid={`radar-drawer-item-${sig.symbol.ticker}-${sig.signal_kind}`}
                >
                  <VStack gap={3}>
                    <HStack align="start" justify="between" gap={2}>
                      <VStack gap={1} className="min-w-0">
                        <HStack align="center" gap={2} wrap="wrap">
                          <Badge
                            label={RADAR_SIGNAL_LABELS[locale][sig.signal_kind]}
                            variant={
                              sig.signal_kind === "us_kr_spillover"
                                ? "info"
                                : "neutral"
                            }
                          />
                          <Badge
                            label={sig.market === "kr" ? (ko ? "국내" : "Korea") : ko ? "미국" : "US"}
                            variant="neutral"
                          />
                          {sig.is_stale && (
                            <Badge label={ko ? "지연 데이터" : "Delayed data"} variant="warning" />
                          )}
                        </HStack>
                        <Heading level={3}>{ko ? sig.name_ko : sig.name_en}</Heading>
                        <Text type="supporting" color="secondary">
                          {sig.symbol.exchange}:{sig.symbol.ticker}
                          {sig.sector_ko ? ` · ${sig.sector_ko}` : ""}
                          {sig.latest_bar_date ? ` · ${ko ? "기준일" : "As of"} ${sig.latest_bar_date}` : ""}
                        </Text>
                      </VStack>

                      <VStack gap={1} align="end" className="shrink-0">
                        <span className="sl-tabular rounded-md border border-paper-border bg-paper-surface px-2 py-0.5 text-xs font-semibold text-paper">
                          {ko ? `${sig.score}점` : `Score ${sig.score}`}
                        </span>
                        <span className="sl-tabular text-sm font-semibold text-foreground">
                          {formatMoney(sig.latest_close, currency)}
                        </span>
                        <span className={`sl-tabular text-xs font-semibold ${changeTone}`}>
                          {formatSignedPct(sig.change_1d_pct)}
                        </span>
                      </VStack>
                    </HStack>

                    <VStack gap={1}>
                      <Text size="sm" weight="semibold">
                        {sig.headline_ko}
                      </Text>
                      <Text type="supporting" color="secondary">
                        {sig.explanation_ko}
                      </Text>
                    </VStack>

                    <HStack gap={2} wrap="wrap" align="center">
                      <Button
                        size="sm"
                        variant="primary"
                        href={studioHref}
                        label={ko ? "스튜디오로 만들기" : "Build in Studio"}
                        icon={<Sparkles size={14} />}
                        endContent={<ArrowRight size={13} />}
                        data-testid={`radar-drawer-studio-${sig.symbol.ticker}`}
                      />
                      <Button
                        size="sm"
                        variant="secondary"
                        label={ko ? "1주 연습 주문" : "1-share practice order"}
                        icon={<ShoppingCart size={14} />}
                        data-testid={`radar-practice-toggle-${sig.symbol.ticker}`}
                        onClick={() => {
                          setOrderError(null);
                          setPracticeTargetHash(
                            isPracticeOpen ? null : sig.evidence_hash,
                          );
                        }}
                      />
                      <Button
                        size="sm"
                        variant="ghost"
                        label={isEvidenceOpen ? (ko ? "근거 접기" : "Hide evidence") : ko ? "근거 보기" : "View evidence"}
                        endContent={
                          isEvidenceOpen ? (
                            <ChevronUp size={14} />
                          ) : (
                            <ChevronDown size={14} />
                          )
                        }
                        data-testid={`radar-evidence-toggle-${sig.symbol.ticker}`}
                        onClick={() => void handleToggleEvidence(sig)}
                      />
                    </HStack>

                    {isPracticeOpen && (
                      <div
                        data-testid={`radar-practice-panel-${sig.symbol.ticker}`}
                        className="rounded-lg border border-border-strong bg-surface-elevated p-3"
                      >
                        <VStack gap={2}>
                          <HStack align="center" justify="between" gap={2} wrap="wrap">
                            <Text size="sm" weight="semibold">
                              {ko ? `1주 연습 주문 (${sig.name_ko})` : `1-share practice order (${sig.name_en})`}
                            </Text>
                            <Badge
                              label={isKr ? (ko ? "시장가 · 1주" : "Market · 1 share") : ko ? "지정가 · 1주" : "Limit · 1 share"}
                              variant="neutral"
                            />
                          </HStack>
                          <Text type="supporting" color="secondary">
                            {ko ? "예상 주문 금액:" : "Estimated order value:"}{" "}
                            <span className="sl-tabular font-semibold text-foreground">
                              {formatMoney(sig.latest_close, currency)}
                            </span>
                            {" · "}
                            {ko
                              ? "모든 주문은 RiskManager와 ExecutionEngine을 거쳐 처리됩니다."
                              : "Every order goes through RiskManager and ExecutionEngine."}
                          </Text>

                          {safetyBlocked && (
                            <div className="flex items-center gap-2 rounded-md border border-danger-border bg-danger-surface px-3 py-2 text-xs text-danger-text">
                              <ShieldAlert size={14} />
                              <span>
                                {safetyReason ||
                                  (ko
                                    ? "Kill Switch 활성화 상태에서는 주문을 제출할 수 없습니다."
                                    : "Orders cannot be submitted while the Kill Switch is on.")}
                              </span>
                            </div>
                          )}

                          {orderError && (
                            <Alert role="alert" tone="error">
                              {orderError}
                            </Alert>
                          )}

                          {orderResult &&
                            orderResult.hash === sig.evidence_hash && (
                              <Alert
                                tone="success"
                                data-testid="radar-practice-order-result"
                              >
                                {ko ? "서버 접수 완료 · 상태:" : "Received by server · Status:"}{" "}
                                {orderResult.record.status} (
                                {orderResult.record.symbol.exchange}:
                                {orderResult.record.symbol.ticker})
                              </Alert>
                            )}

                          <HStack gap={2} justify="end">
                            <Button
                              size="sm"
                              variant="ghost"
                              label={ko ? "닫기" : "Close"}
                              onClick={() => setPracticeTargetHash(null)}
                            />
                            <Button
                              size="sm"
                              variant="primary"
                              label={
                                submittingOrder
                                  ? ko
                                    ? "주문 전송 중..."
                                    : "Submitting..."
                                  : ko
                                    ? "1주 매수 제출"
                                    : "Buy 1 share"
                              }
                              isDisabled={safetyBlocked || submittingOrder}
                              data-testid="radar-practice-order-submit"
                              onClick={() =>
                                void handlePracticeOrderSubmit(sig)
                              }
                            />
                          </HStack>
                        </VStack>
                      </div>
                    )}

                    {isEvidenceOpen && (
                      <div
                        data-testid={`radar-evidence-detail-${sig.symbol.ticker}`}
                        className="rounded-lg border border-border bg-canvas p-3"
                      >
                        {loadingEvidenceHash === sig.evidence_hash ? (
                          <Text type="supporting" color="secondary">
                            {ko ? "근거 스냅샷을 불러오는 중입니다..." : "Loading the evidence snapshot..."}
                          </Text>
                        ) : evidenceError ? (
                          <Alert role="alert" tone="warning">
                            {evidenceError}
                          </Alert>
                        ) : evidence ? (
                          <VStack gap={2}>
                            <HStack
                              align="center"
                              justify="between"
                              wrap="wrap"
                              gap={2}
                            >
                              <Text type="supporting" weight="semibold">
                                {ko ? "계산 근거 스냅샷 (기준일" : "Evidence snapshot (as of"}{" "}
                                {evidence.latest_bar_date || "—"})
                              </Text>
                              <Text
                                type="supporting"
                                color="secondary"
                                hasTabularNumbers
                              >
                                ID {evidence.evidence_hash.slice(0, 12)}
                              </Text>
                            </HStack>
                            {evidence.is_stale && evidence.stale_reason && (
                              <div className="rounded-md border border-warning-border bg-warning-surface px-2.5 py-1.5 text-xs text-warning-text">
                                {evidence.stale_reason}
                              </div>
                            )}
                            {evidence.conditions.length > 0 && (
                              <Table>
                                <TableHeader>
                                  <TableRow>
                                    <TableHead>{ko ? "조건 항목" : "Condition"}</TableHead>
                                    <TableHead>{ko ? "측정값" : "Measured"}</TableHead>
                                    <TableHead>{ko ? "기준" : "Threshold"}</TableHead>
                                    <TableHead>{ko ? "판정" : "Result"}</TableHead>
                                  </TableRow>
                                </TableHeader>
                                <TableBody>
                                  {evidence.conditions.map((cond) => (
                                    <TableRow key={cond.node_id}>
                                      <TableCell>{cond.left_label}</TableCell>
                                      <TableCell className="sl-tabular">
                                        {cond.left_value ?? "—"}
                                      </TableCell>
                                      <TableCell className="sl-tabular">
                                        {OPERATOR_LABELS[cond.operator][locale]}{" "}
                                        {cond.right_label}
                                      </TableCell>
                                      <TableCell>
                                        <Badge
                                          label={cond.passed ? (ko ? "충족" : "Met") : ko ? "미충족" : "Not met"}
                                          variant={
                                            cond.passed ? "success" : "neutral"
                                          }
                                        />
                                      </TableCell>
                                    </TableRow>
                                  ))}
                                </TableBody>
                              </Table>
                            )}
                            {evidence.indicators.length > 0 && (
                              <Table>
                                <TableHeader>
                                  <TableRow>
                                    <TableHead>{ko ? "지표" : "Indicator"}</TableHead>
                                    <TableHead>{ko ? "기간" : "Period"}</TableHead>
                                    <TableHead>{ko ? "현재값" : "Current"}</TableHead>
                                    <TableHead>{ko ? "직전값" : "Previous"}</TableHead>
                                  </TableRow>
                                </TableHeader>
                                <TableBody>
                                  {evidence.indicators.map((ind) => (
                                    <TableRow key={ind.node_id}>
                                      <TableCell>{ind.indicator}</TableCell>
                                      <TableCell className="sl-tabular">
                                        {ind.period}
                                      </TableCell>
                                      <TableCell className="sl-tabular">
                                        {ind.value ?? "—"}
                                      </TableCell>
                                      <TableCell className="sl-tabular">
                                        {ind.previous_value ?? "—"}
                                      </TableCell>
                                    </TableRow>
                                  ))}
                                </TableBody>
                              </Table>
                            )}
                          </VStack>
                        ) : null}
                      </div>
                    )}
                  </VStack>
                </Card>
              );
            })}
          </VStack>
        )}
      </VStack>
    </Drawer>
  );
}
