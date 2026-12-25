"use client";

import { Badge as AstryxBadge } from "@astryxdesign/core/Badge";
import { Button } from "@astryxdesign/core/Button";
import { Card } from "@astryxdesign/core/Card";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { SegmentedControl, SegmentedControlItem } from "@astryxdesign/core/SegmentedControl";
import { SelectableCard } from "@astryxdesign/core/SelectableCard";
import { SelectableCardGroup } from "@astryxdesign/core/SelectableCardGroup";
import { Text } from "@astryxdesign/core/Text";
import { TextInput } from "@astryxdesign/core/TextInput";
import { VStack } from "@astryxdesign/core/VStack";
import {
  ArrowRight,
  CopyPlus,
  ExternalLink,
  Loader2,
  RefreshCw,
  ShoppingCart,
  Users,
  X,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { useTradingStatus, Workspace } from "@/components/Workspace";
import { CopyBuyDrawer, type CopyBuyTarget } from "@/components/gurus/CopyBuyDrawer";
import { DisclosureTimeMachinePanel } from "@/components/gurus/DisclosureTimeMachinePanel";
import { InsiderFeedTab } from "@/components/gurus/InsiderFeedTab";
import { SampleOrderNotice } from "@/components/gurus/SampleOrderNotice";
import { useRevealPanel } from "@/components/gurus/use-reveal-panel";
import {
  Alert,
  Badge,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui";
import { useI18n } from "@/design-system/i18n";
import {
  isDefiniteRejection,
  endedOrderReason,
  isUnresolvedOrderStatus,
  reuseUnresolvedIntent,
  settleIntent,
  unconfirmedOrderMessage,
} from "@/lib/order-status";
import { humanizeRiskReasons, orderCurrency, riskRejectionMessage } from "@/lib/risk-reason";
import { ApiRequestError, SignalLoomApiClient } from "@/lib/api";
import { decimalSign, parseScaled, productMoney } from "@/lib/format";
import { DecimalStringSchema, OrderIntentRequestSchema } from "@/lib/schemas";
import type { SmartMoneyEvent } from "@/lib/smart-money-schemas";
import {
  WorkflowGraphSchema,
  type GuruAction,
  type GuruHoldingChange,
  type GuruPortfolioSnapshot,
  type GuruProfile,
} from "@/lib/workflow-schemas";

interface GuruTrackerClientProps {
  apiClient?: SignalLoomApiClient;
}

type HoldingFilter = "all" | "bought" | "sold";
type SmartMoneyTab = "13f" | "form4" | "opendart";

function formatCompactUsd(raw: string, ko: boolean): string {
  const parsed = parseScaled(raw);
  const whole = parsed.value / 10n ** BigInt(parsed.scale);
  if (whole >= 1_000_000_000n) {
    const tenths = (whole * 10n) / 1_000_000_000n;
    const str = `${tenths / 10n}.${tenths % 10n}`;
    return ko ? `$${str}B (약 ${str}십억 달러)` : `$${str}B`;
  }
  if (whole >= 1_000_000n) {
    const tenths = (whole * 10n) / 1_000_000n;
    return `$${tenths / 10n}.${tenths % 10n}M`;
  }
  return `$${whole.toLocaleString("en-US")}`;
}

function actionTone(action: GuruAction): "profit" | "success" | "danger" | "neutral" {
  if (action === "NEW") return "profit";
  if (action === "ADD") return "success";
  if (action === "TRIM" || action === "EXIT") return "danger";
  return "neutral";
}

function actionLabel(action: GuruAction, changePct: string | null, ko: boolean): string {
  if (action === "NEW") return ko ? "신규 매수" : "NEW BUY";
  if (action === "EXIT") return ko ? "전량 매도" : "EXITED";
  if (action === "ADD") return `${ko ? "비중 확대" : "ADDED"}${changePct ? ` +${changePct}%` : ""}`;
  if (action === "TRIM") return `${ko ? "비중 축소" : "TRIMMED"}${changePct ? ` ${changePct}%` : ""}`;
  return ko ? "보유 유지" : "HOLD";
}

/** 10% of equity, inside the default per-symbol and per-buy risk limits. */
const MAX_COPY_WEIGHT_BP = 1000n;

function buildTopHoldingsWeights(holdings: readonly GuruHoldingChange[]): Record<string, string> {
  const tradable = holdings
    .filter((h) => h.symbol !== null && h.option_type === "" && h.action !== "EXIT")
    .slice(0, 5);
  if (!tradable.length) return {};

  // Exact BigInt basis points: each holding's share of 90%, capped at 10%. The rest stays cash.
  const scaled = tradable.map((h) => {
    const p = parseScaled(h.weight_pct);
    const scaleDiff = 2 - p.scale;
    const bp = scaleDiff >= 0 ? p.value * 10n ** BigInt(scaleDiff) : p.value / 10n ** BigInt(-scaleDiff);
    return { key: `${h.symbol!.exchange}:${h.symbol!.ticker}`, bp: bp > 0n ? bp : 100n };
  });
  const totalBp = scaled.reduce((sum, item) => sum + item.bp, 0n);

  const weights: Record<string, string> = {};
  for (const item of scaled) {
    const share = (item.bp * 9000n) / totalBp || 100n;
    const capped = share < MAX_COPY_WEIGHT_BP ? share : MAX_COPY_WEIGHT_BP;
    weights[item.key] = `0.${String(capped).padStart(4, "0")}`;
  }
  return weights;
}

export function GuruTrackerClient({ apiClient }: GuruTrackerClientProps) {
  const { locale } = useI18n();
  const ko = locale === "ko";
  const client = useMemo(() => apiClient ?? new SignalLoomApiClient(), [apiClient]);
  const safety = useTradingStatus(client);

  const [gurus, setGurus] = useState<GuruProfile[]>([]);
  const [selectedGuruId, setSelectedGuruId] = useState<string>("buffett");
  const [snapshot, setSnapshot] = useState<GuruPortfolioSnapshot | null>(null);
  const [loadingGurus, setLoadingGurus] = useState(true);
  const [loadingHoldings, setLoadingHoldings] = useState(false);
  const [filter, setFilter] = useState<HoldingFilter>("all");
  const [activeTab, setActiveTab] = useState<SmartMoneyTab>("13f");
  const [timeMachineEvents, setTimeMachineEvents] = useState<SmartMoneyEvent[]>([]);
  const [timeMachineTitle, setTimeMachineTitle] = useState<string | undefined>(undefined);
  const [drawerCopyTarget, setDrawerCopyTarget] = useState<CopyBuyTarget | null>(null);
  const [error, setError] = useState<string | null>(null);

  // Copy-buy inline panel state
  const [copyTarget, setCopyTarget] = useState<GuruHoldingChange | null>(null);
  const [copyQty, setCopyQty] = useState("1");
  const [copyPrice, setCopyPrice] = useState("");
  const [loadingQuote, setLoadingQuote] = useState(false);
  const [submittingOrder, setSubmittingOrder] = useState(false);
  const [copyOrderResult, setCopyOrderResult] = useState<string | null>(null);
  const [copyOrderError, setCopyOrderError] = useState<string | null>(null);

  // Copy-portfolio state
  const [savingPortfolio, setSavingPortfolio] = useState(false);
  const [savedPortfolioId, setSavedPortfolioId] = useState<string | null>(null);

  const copyPanelRef = useRevealPanel(copyTarget);
  const timeMachineRef = useRevealPanel(timeMachineEvents);
  const sampleHoldings = snapshot?.source === "curated_snapshot";

  const holdingsAbort = useRef<AbortController | null>(null);
  const quoteAbort = useRef<AbortController | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    setLoadingGurus(true);
    client
      .listGurus(controller.signal)
      .then((list) => {
        if (controller.signal.aborted) return;
        setGurus(list);
        if (list.length > 0 && !list.some((g) => g.id === selectedGuruId)) {
          setSelectedGuruId(list[0]!.id);
        }
      })
      .catch((err) => {
        if (!controller.signal.aborted) {
          setError(err instanceof Error ? err.message : String(err));
        }
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoadingGurus(false);
      });
    return () => controller.abort();
  }, [client, selectedGuruId]);

  const loadHoldings = useCallback(
    async (guruId: string, refresh = false) => {
      holdingsAbort.current?.abort();
      const controller = new AbortController();
      holdingsAbort.current = controller;
      setLoadingHoldings(true);
      setError(null);
      setSavedPortfolioId(null);
      try {
        const res = await client.getGuruHoldings(guruId, {
          refresh,
          limit: 40,
          signal: controller.signal,
        });
        if (!controller.signal.aborted) {
          setSnapshot(res);
        }
      } catch (err) {
        if (!controller.signal.aborted) {
          setError(err instanceof Error ? err.message : String(err));
        }
      } finally {
        if (!controller.signal.aborted) setLoadingHoldings(false);
      }
    },
    [client],
  );

  useEffect(() => {
    if (selectedGuruId) {
      setCopyTarget(null);
      setCopyOrderResult(null);
      setCopyOrderError(null);
      void loadHoldings(selectedGuruId, false);
    }
    return () => {
      holdingsAbort.current?.abort();
      quoteAbort.current?.abort();
    };
  }, [selectedGuruId, loadHoldings]);

  async function openCopyBuy(holding: GuruHoldingChange) {
    if (!holding.symbol) return;
    quoteAbort.current?.abort();
    const controller = new AbortController();
    quoteAbort.current = controller;
    setCopyTarget({ ...holding });
    setCopyQty("1");
    setCopyPrice("");
    setCopyOrderResult(null);
    setCopyOrderError(null);
    setLoadingQuote(true);
    try {
      const q = await client.getQuote(
        holding.symbol.exchange,
        holding.symbol.ticker,
        controller.signal,
      );
      if (!controller.signal.aborted && decimalSign(q.last_price) > 0) {
        setCopyPrice(q.last_price);
      }
    } catch {
      // User can still type limit price manually if quote lookup fails.
    } finally {
      if (!controller.signal.aborted) setLoadingQuote(false);
    }
  }

  async function submitCopyBuy() {
    if (!copyTarget?.symbol || !snapshot || sampleHoldings || safety.blocked || submittingOrder) return;
    setCopyOrderError(null);
    setCopyOrderResult(null);

    // One key per logical order, so retrying after a timeout cannot buy twice.
    const orderSignature = `${snapshot.guru.id}:${copyTarget.symbol.exchange}:${copyTarget.symbol.ticker}:${copyQty.trim()}:${copyPrice.trim()}`;
    const parsed = OrderIntentRequestSchema.safeParse({
      strategy_id: `guru-copy-${snapshot.guru.id}`,
      run_id: `guru-${snapshot.guru.id}-${Date.now()}`,
      symbol: copyTarget.symbol,
      side: "buy",
      quantity: copyQty.trim(),
      spec: { kind: "limit", limit_price: copyPrice.trim() },
      reference_price: copyPrice.trim(),
      rationale: ko
        ? `유명인 따라 사기: ${snapshot.guru.name_ko} (${copyTarget.action})`
        : `Guru copy buy: ${snapshot.guru.name_en} (${copyTarget.action})`,
    });
    if (!parsed.success) {
      setCopyOrderError(
        ko
          ? "수량과 지정가(양수 숫자)를 정확히 입력해 주세요."
          : "Enter a valid positive quantity and limit price.",
      );
      return;
    }

    const reasonContext = { locale, currency: orderCurrency(copyTarget.symbol) };
    setSubmittingOrder(true);
    try {
      const order = await client.submitOrderIntent(reuseUnresolvedIntent(orderSignature, parsed.data));
      if (isUnresolvedOrderStatus(order.status)) {
        setCopyOrderError(unconfirmedOrderMessage(ko));
        return;
      }
      settleIntent(orderSignature);
      const ended = endedOrderReason(order);
      if (ended) {
        setCopyOrderError(humanizeRiskReasons(ended, reasonContext).join(" "));
        return;
      }
      setCopyOrderResult(
        ko
          ? `주문 접수 완료! (${order.symbol.exchange}:${order.symbol.ticker} · ${order.quantity}주 · 상태: ${order.status})`
          : `Order submitted! (${order.symbol.exchange}:${order.symbol.ticker} · ${order.quantity} sh · ${order.status})`,
      );
    } catch (err) {
      if (isDefiniteRejection(err)) settleIntent(orderSignature);
      const rejection = riskRejectionMessage(err, reasonContext);
      if (rejection) {
        setCopyOrderError(rejection);
      } else if (err instanceof ApiRequestError) {
        const detail = Array.isArray(err.detail) ? err.detail.join("; ") : err.detail;
        setCopyOrderError(detail ? `${err.code}: ${detail}` : `${err.code}: ${err.message}`);
      } else {
        setCopyOrderError(err instanceof Error ? err.message : String(err));
      }
    } finally {
      setSubmittingOrder(false);
    }
  }

  async function copyTopPortfolioToStudio() {
    if (!snapshot || savingPortfolio || sampleHoldings) return;
    const targetWeights = buildTopHoldingsWeights(snapshot.holdings);
    if (!Object.keys(targetWeights).length) return;
    setSavingPortfolio(true);
    setError(null);
    setSavedPortfolioId(null);
    try {
      const wfId = `guru-${snapshot.guru.id}-top5`;
      const graph = WorkflowGraphSchema.parse({
        schema_version: 1,
        id: wfId,
        name: ko
          ? `${snapshot.guru.name_ko} 상위 ${Object.keys(targetWeights).length}종목 따라하기`
          : `${snapshot.guru.name_en} Top ${Object.keys(targetWeights).length} Portfolio`,
        description: `SEC 13F (${snapshot.report_date}) 기반 상위 종목 리밸런싱 (종목당 최대 10%, 나머지는 현금)`,
        execution_policy: "APPROVAL_REQUIRED",
        nodes: [
          {
            id: "rebalance",
            type: "rebalance_allocator",
            config: {
              target_weights: targetWeights,
              drift_threshold: "0.02",
              order_kind: "limit",
            },
            ui_position: { x: 320, y: 120 },
          },
        ],
        edges: [],
      });
      const saved = await client.saveWorkflow(graph);
      setSavedPortfolioId(saved.id);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setSavingPortfolio(false);
    }
  }

  const filteredHoldings = useMemo(() => {
    const rows = snapshot?.holdings ?? [];
    if (filter === "bought") return rows.filter((h) => h.action === "NEW" || h.action === "ADD");
    if (filter === "sold") return rows.filter((h) => h.action === "TRIM" || h.action === "EXIT");
    return rows;
  }, [snapshot, filter]);

  const copyEstimate =
    copyPrice.trim() &&
    copyQty.trim() &&
    DecimalStringSchema.safeParse(copyPrice.trim()).success &&
    DecimalStringSchema.safeParse(copyQty.trim()).success &&
    decimalSign(copyPrice.trim()) > 0 &&
    decimalSign(copyQty.trim()) > 0
      ? productMoney(copyPrice.trim(), copyQty.trim(), "USD")
      : null;

  return (
    <Workspace page="/gurus" safety={safety}>
      <HStack wrap="wrap" justify="between" align="center" gap={3}>
        <VStack gap={1}>
          <HStack align="center" gap={2} wrap="wrap">
            <Heading level={1}>{ko ? "유명인 포트폴리오 추적" : "Famous Investor Tracker"}</Heading>
            <AstryxBadge label="13F · Form 4 · DART" variant="info" />
          </HStack>
          <Text color="secondary">
            {ko
              ? "워런 버핏·국민연금 13F, 미국 임원 장내매수(Form 4), 국내 OpenDART 공시를 확인하고 공시 다음 날 타임머신 검증 후 안전하게 따라 사보세요."
              : "Track SEC 13F-HR, US Form 4 insider buys, and Korean OpenDART filings with T+1 Time Machine backtesting."}
          </Text>
        </VStack>
        {activeTab === "13f" && (
          <Button
            variant="secondary"
            icon={<RefreshCw size={15} className={loadingHoldings ? "animate-spin" : ""} />}
            isDisabled={loadingHoldings}
            label={ko ? "최신 공시 새로고침" : "Refresh filing"}
            onClick={() => void loadHoldings(selectedGuruId, true)}
          />
        )}
      </HStack>

      <SegmentedControl
        label={ko ? "스마트 머니 출처" : "Smart money source"}
        value={activeTab}
        onChange={(next) =>
          setActiveTab(next === "form4" || next === "opendart" ? next : "13f")
        }
      >
        <SegmentedControlItem value="13f" label={ko ? "유명인 13F" : "Famous 13F"} />
        <SegmentedControlItem value="form4" label={ko ? "미국 내부자 (Form 4)" : "US Insiders (Form 4)"} />
        <SegmentedControlItem value="opendart" label={ko ? "국내 공시 (OpenDART)" : "KR Filings (OpenDART)"} />
      </SegmentedControl>

      {timeMachineEvents.length > 0 && (
        <div
          ref={timeMachineRef}
          tabIndex={-1}
          role="region"
          aria-label={ko ? "타임머신 검증 결과" : "Time Machine result"}
          className="scroll-mt-20"
        >
          <DisclosureTimeMachinePanel
            events={timeMachineEvents}
            title={timeMachineTitle}
            safetyBlocked={safety.blocked}
            onCopyBuy={(ev) =>
              setDrawerCopyTarget({
                symbol: ev.symbol,
                nameKo: ev.name_ko,
                nameEn: ev.name_en,
                currency: ev.currency,
                strategyId: `${ev.source}-copy-${ev.symbol.ticker.toLowerCase()}`,
                defaultRationale: ev.note || ev.actor_name,
              })
            }
          />
        </div>
      )}

      {activeTab === "form4" ? (
        <InsiderFeedTab
          mode="sec_form4"
          safetyBlocked={safety.blocked}
          safetyReason={safety.status?.kill_switch.reason}
          apiClient={client}
          onSelectTimeMachine={(ev) => {
            setTimeMachineEvents([ev]);
            setTimeMachineTitle(`${ev.name_ko} (${ev.symbol.ticker}) · Form 4 타임머신`);
          }}
          onSelectCopyBuy={(ev) =>
            setDrawerCopyTarget({
              symbol: ev.symbol,
              nameKo: ev.name_ko,
              nameEn: ev.name_en,
              currency: ev.currency,
              strategyId: `form4-copy-${ev.symbol.ticker.toLowerCase()}`,
              defaultRationale: ev.note || ev.actor_name,
            })
          }
        />
      ) : activeTab === "opendart" ? (
        <InsiderFeedTab
          mode="opendart"
          safetyBlocked={safety.blocked}
          safetyReason={safety.status?.kill_switch.reason}
          apiClient={client}
          onSelectTimeMachine={(ev) => {
            setTimeMachineEvents([ev]);
            setTimeMachineTitle(`${ev.name_ko} (${ev.symbol.ticker}) · OpenDART 타임머신`);
          }}
          onSelectCopyBuy={(ev) =>
            setDrawerCopyTarget({
              symbol: ev.symbol,
              nameKo: ev.name_ko,
              nameEn: ev.name_en,
              currency: ev.currency,
              strategyId: `opendart-copy-${ev.symbol.ticker.toLowerCase()}`,
              defaultRationale: ev.note || ev.actor_name,
            })
          }
        />
      ) : (
      <>
      <Alert tone="info">
        {ko
          ? "SEC 13F-HR 공시는 분기 마감 후 최대 45일 시차가 있으며 미국 상장주식 기준입니다. 모든 '따라 사기' 주문은 리스크 한도와 긴급 정지(Kill Switch)를 통과해 실행됩니다."
          : "SEC Form 13F-HR filings report US equity holdings quarterly with up to a 45-day lag. All copy orders pass through RiskManager and Kill Switch."}
      </Alert>

      {error && <Alert role="alert" tone="error">{error}</Alert>}

      <Card padding={5}>
        <VStack gap={3}>
          <HStack align="center" gap={2}>
            <Users size={18} className="text-accent" />
            <Heading level={2}>{ko ? "추적할 투자자 선택" : "Select an investor"}</Heading>
          </HStack>
          {loadingGurus && gurus.length === 0 ? (
            <div className="flex items-center gap-2 py-4 text-sm text-muted-foreground">
              <Loader2 size={16} className="animate-spin" />
              <span>{ko ? "투자자 목록을 불러오는 중…" : "Loading investors…"}</span>
            </div>
          ) : (
            <SelectableCardGroup
              value={selectedGuruId}
              label={ko ? "유명 투자자" : "Famous investors"}
              isLabelHidden
              onChange={(val) => setSelectedGuruId(String(val))}
            >
              {gurus.map((g) => (
                <SelectableCard
                  key={g.id}
                  value={g.id}
                  label={`${ko ? g.name_ko : g.name_en} · ${ko ? g.fund_ko : g.fund_en}`}
                  padding={3}
                  className="flex-1 basis-32 sm:basis-48"
                >
                  <VStack gap={1}>
                    <Text weight="semibold">{ko ? g.name_ko : g.name_en}</Text>
                    <Text size="sm" color="secondary">{ko ? g.fund_ko : g.fund_en}</Text>
                    <Text size="sm" color="secondary">{ko ? g.style_ko : g.style_en}</Text>
                  </VStack>
                </SelectableCard>
              ))}
            </SelectableCardGroup>
          )}
        </VStack>
      </Card>

      {snapshot && (
        <Card padding={5}>
          <VStack gap={4}>
            <HStack wrap="wrap" justify="between" align="center" gap={3}>
              <VStack gap={1}>
                <HStack wrap="wrap" align="center" gap={2}>
                  <Heading level={2}>
                    {ko ? `${snapshot.guru.name_ko} (${snapshot.guru.fund_ko})` : `${snapshot.guru.name_en} (${snapshot.guru.fund_en})`}
                  </Heading>
                  <Badge tone={snapshot.source === "sec_edgar_live" ? "success" : "neutral"}>
                    {snapshot.source === "sec_edgar_live"
                      ? (ko ? "SEC EDGAR 실시간" : "SEC EDGAR Live")
                      : (ko ? "스냅샷 데이터" : "Snapshot")}
                  </Badge>
                </HStack>
                <Text size="sm" color="secondary">
                  {ko
                    ? `기준 분기: ${snapshot.report_date} (직전 ${snapshot.prev_report_date ?? "—"}) · 공시일: ${snapshot.filing_date} · 운용액 ${formatCompactUsd(snapshot.total_value_usd, true)}`
                    : `Quarter: ${snapshot.report_date} (prev ${snapshot.prev_report_date ?? "—"}) · Filed: ${snapshot.filing_date} · AUM ${formatCompactUsd(snapshot.total_value_usd, false)}`}
                </Text>
              </VStack>
              <HStack wrap="wrap" gap={2}>
                <a
                  href={snapshot.filing_url}
                  target="_blank"
                  rel="noreferrer"
                  className="inline-flex items-center gap-1.5 rounded-md border border-border-strong bg-surface px-3 py-2 text-xs font-semibold text-foreground max-sm:min-h-10 hover:bg-surface-elevated"
                >
                  <ExternalLink size={14} />
                  {ko ? "SEC 공시 원문" : "SEC Filing"}
                </a>
                <Button
                  variant="primary"
                  size="sm"
                  data-testid="copy-guru-portfolio-btn"
                  icon={<CopyPlus size={15} />}
                  isDisabled={savingPortfolio || sampleHoldings}
                  label={
                    savingPortfolio
                      ? (ko ? "전략 저장 중…" : "Saving strategy…")
                      : (ko ? "상위 5종목 리밸런싱 전략 만들기" : "Copy Top 5 as Rebalance Strategy")
                  }
                  onClick={() => void copyTopPortfolioToStudio()}
                />
              </HStack>
            </HStack>

            <HStack wrap="wrap" gap={2}>
              <Badge tone="neutral">{ko ? `보유 ${snapshot.holdings_count}종목` : `${snapshot.holdings_count} holdings`}</Badge>
              <Badge tone="profit">{ko ? `신규 매수 ${snapshot.new_count}` : `New ${snapshot.new_count}`}</Badge>
              <Badge tone="success">{ko ? `비중 확대 ${snapshot.add_count}` : `Added ${snapshot.add_count}`}</Badge>
              <Badge tone="danger">{ko ? `비중 축소 ${snapshot.trim_count}` : `Trimmed ${snapshot.trim_count}`}</Badge>
              <Badge tone="danger">{ko ? `전량 매도 ${snapshot.exit_count}` : `Exited ${snapshot.exit_count}`}</Badge>
            </HStack>

            {savedPortfolioId && (
              <Alert tone="success" role="status" data-testid="guru-portfolio-saved">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span>
                    {ko
                      ? `전략 '${savedPortfolioId}'을(를) 저장했어요! 승인 대기(APPROVAL_REQUIRED) 정책으로 안전하게 생성되었습니다.`
                      : `Saved rebalancing strategy '${savedPortfolioId}' with APPROVAL_REQUIRED policy.`}
                  </span>
                  <Button
                    href="/studio"
                    size="sm"
                    variant="secondary"
                    endContent={<ArrowRight size={14} />}
                    label={ko ? "스튜디오에서 열기" : "Open in Studio"}
                  />
                </div>
              </Alert>
            )}

            {copyTarget?.symbol && (
              <div
                ref={copyPanelRef}
                tabIndex={-1}
                role="region"
                aria-label={ko ? `${copyTarget.name_ko} 따라 사기` : `Copy buy ${copyTarget.name_ko}`}
                data-testid="copy-buy-panel"
                className="scroll-mt-20 rounded-lg border border-border-strong bg-canvas p-4"
              >
                <VStack gap={3}>
                  <HStack justify="between" align="center" gap={2}>
                    <VStack gap={0}>
                      <Text weight="semibold">
                        {ko
                          ? `${copyTarget.name_ko} (${copyTarget.symbol.exchange}:${copyTarget.symbol.ticker}) 따라 사기`
                          : `Copy Buy ${copyTarget.name_ko} (${copyTarget.symbol.exchange}:${copyTarget.symbol.ticker})`}
                      </Text>
                      <Text size="sm" color="secondary">
                        {ko
                          ? `${snapshot.guru.name_ko} 비중 ${copyTarget.weight_pct}% · ${actionLabel(copyTarget.action, copyTarget.change_pct, true)}`
                          : `${snapshot.guru.name_en} weight ${copyTarget.weight_pct}% · ${actionLabel(copyTarget.action, copyTarget.change_pct, false)}`}
                      </Text>
                    </VStack>
                    <Button
                      isIconOnly
                      variant="ghost"
                      size="sm"
                      icon={<X size={16} />}
                      label={ko ? "닫기" : "Close"}
                      onClick={() => setCopyTarget(null)}
                    />
                  </HStack>

                  <HStack wrap="wrap" align="end" gap={3}>
                    <div className="w-32">
                      <TextInput
                        id="copy-buy-qty"
                        inputMode="decimal"
                        label={ko ? "수량 (주)" : "Shares"}
                        value={copyQty}
                        onChange={setCopyQty}
                      />
                    </div>
                    <HStack gap={1}>
                      {["1", "3", "5", "10"].map((q) => (
                        <Button
                          key={q}
                          size="sm"
                          variant={copyQty === q ? "primary" : "secondary"}
                          label={ko ? `${q}주` : `${q} sh`}
                          onClick={() => setCopyQty(q)}
                        />
                      ))}
                    </HStack>
                    <div className="w-44">
                      <TextInput
                        id="copy-buy-price"
                        inputMode="decimal"
                        label={
                          loadingQuote
                            ? (ko ? "현재가 조회 중…" : "Fetching price…")
                            : (ko ? "지정가 (USD)" : "Limit price (USD)")
                        }
                        value={copyPrice}
                        onChange={setCopyPrice}
                      />
                    </div>
                    <Button
                      variant="primary"
                      data-testid="confirm-copy-buy-btn"
                      icon={<ShoppingCart size={15} />}
                      isDisabled={safety.blocked || sampleHoldings || submittingOrder || !copyPrice.trim()}
                      label={
                        submittingOrder
                          ? (ko ? "주문 중…" : "Submitting…")
                          : (ko ? "지정가로 따라 사기" : "Submit copy buy")
                      }
                      onClick={() => void submitCopyBuy()}
                    />
                  </HStack>

                  {copyEstimate && (
                    <Text size="sm" color="secondary" className="sl-tabular">
                      {ko ? `예상 주문 금액: ${copyEstimate} (비용 제외)` : `Estimated order value: ${copyEstimate}`}
                    </Text>
                  )}
                  {copyOrderError && <Alert role="alert" tone="error">{copyOrderError}</Alert>}
                  {copyOrderResult && (
                    <Alert role="status" tone="success" data-testid="copy-buy-success">
                      {copyOrderResult}
                    </Alert>
                  )}
                </VStack>
              </div>
            )}

            <HStack wrap="wrap" justify="between" align="center" gap={3}>
              <SegmentedControl
                label={ko ? "보유 변동 필터" : "Holding filter"}
                value={filter}
                onChange={(val) => setFilter(val as HoldingFilter)}
              >
                <SegmentedControlItem value="all" label={ko ? "전체 보유" : "All holdings"} />
                <SegmentedControlItem value="bought" label={ko ? "산 종목 (신규·확대)" : "Buys (New/Add)"} />
                <SegmentedControlItem value="sold" label={ko ? "판 종목 (축소·매도)" : "Sells (Trim/Exit)"} />
              </SegmentedControl>
              {loadingHoldings && (
                <span className="inline-flex items-center gap-1.5 text-xs text-muted-foreground">
                  <Loader2 size={13} className="animate-spin" />
                  {ko ? "SEC 13F 공시 불러오는 중…" : "Loading SEC 13F…"}
                </span>
              )}
            </HStack>

            {filteredHoldings.length > 0 ? (
              <Table className="text-xs sm:text-sm">
                <TableHeader>
                  <TableRow>
                    <TableHead>{ko ? "종목" : "Stock"}</TableHead>
                    <TableHead>{ko ? "분기 변동" : "QoQ Change"}</TableHead>
                    <TableHead className="text-right">{ko ? "비중" : "Weight"}</TableHead>
                    <TableHead className="text-right">{ko ? "평가액 (USD)" : "Value (USD)"}</TableHead>
                    <TableHead className="text-right">{ko ? "보유 수량" : "Shares"}</TableHead>
                    <TableHead className="pr-0 text-right">{ko ? "따라하기" : "Action"}</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {filteredHoldings.map((item) => {
                    const rowKey = `${item.cusip}-${item.option_type || "EQ"}`;
                    const canCopy = item.symbol !== null && item.option_type === "" && item.action !== "EXIT";
                    return (
                      <TableRow key={rowKey}>
                        <TableCell>
                          <div className="font-semibold text-foreground">{item.name_ko}</div>
                          <div className="font-mono text-[11px] text-muted-foreground">
                            {item.symbol
                              ? `${item.symbol.exchange}:${item.symbol.ticker}`
                              : item.issuer_name}
                            {item.option_type ? ` (${item.option_type})` : ""}
                          </div>
                        </TableCell>
                        <TableCell>
                          <Badge tone={actionTone(item.action)}>
                            {actionLabel(item.action, item.change_pct, ko)}
                          </Badge>
                        </TableCell>
                        <TableCell className="sl-tabular text-right font-mono font-semibold">
                          {item.weight_pct}%
                        </TableCell>
                        <TableCell className="sl-tabular text-right font-mono">
                          {formatCompactUsd(item.value_usd, false)}
                        </TableCell>
                        <TableCell className="sl-tabular text-right font-mono text-muted-foreground">
                          {item.shares.toLocaleString("en-US")}
                        </TableCell>
                        <TableCell className="pr-0 text-right">
                          {canCopy ? (
                            <Button
                              size="sm"
                              variant="secondary"
                              data-testid={`copy-buy-${item.symbol!.ticker}`}
                              icon={<ShoppingCart size={13} />}
                              isDisabled={sampleHoldings}
                              label={ko ? "따라 사기" : "Copy buy"}
                              onClick={() => void openCopyBuy(item)}
                            />
                          ) : (
                            <span className="text-xs text-muted-foreground">—</span>
                          )}
                          {canCopy && sampleHoldings && <SampleOrderNotice ko={ko} />}
                        </TableCell>
                      </TableRow>
                    );
                  })}
                </TableBody>
              </Table>
            ) : (
              <div className="rounded-lg border border-dashed border-border-strong bg-canvas/50 p-6 text-center text-sm text-muted-foreground">
                {ko ? "해당 조건의 종목이 없습니다." : "No holdings match this filter."}
              </div>
            )}
          </VStack>
        </Card>
      )}
      </>
      )}
      <CopyBuyDrawer
        target={drawerCopyTarget}
        onClose={() => setDrawerCopyTarget(null)}
        safetyBlocked={safety.blocked}
        safetyReason={safety.status?.kill_switch.reason}
        apiClient={client}
      />
    </Workspace>
  );
}
