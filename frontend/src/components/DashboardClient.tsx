"use client";

import { Button as Action } from "@astryxdesign/core/Button";
import { Card } from "@astryxdesign/core/Card";
import { Grid } from "@astryxdesign/core/Grid";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { Text } from "@astryxdesign/core/Text";
import { VStack } from "@astryxdesign/core/VStack";
import { ArrowRight, Briefcase, ChevronDown, CircleDollarSign, CirclePlus, ReceiptText, RefreshCw, Sparkles, Wallet } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import {
  COPILOT_FILL_ORDER_EVENT,
  publishCopilotContext,
} from "@/components/copilot/copilot-events";
import { AutopilotPanel } from "@/components/AutopilotPanel";
import { OrderIntentForm } from "@/components/OrderIntentForm";
import { PendingApprovalsPanel } from "@/components/PendingApprovalsPanel";
import { RadarBriefingStrip } from "@/components/radar/RadarBriefingStrip";
import { RadarDrawer } from "@/components/radar/RadarDrawer";
import { useRadarScan } from "@/components/radar/useRadarScan";
import { ResolveOrderDialog } from "@/components/ResolveOrderDialog";
import { DecisionReceiptDrawer } from "@/components/receipts/DecisionReceiptDrawer";
import { ParallelUniverseDialog } from "@/components/receipts/ParallelUniverseDialog";
import { SleepDigestCard } from "@/components/sleep/SleepDigestCard";
import { useTradingStatus, Workspace } from "@/components/Workspace";
import {
  Alert,
  Badge,
  Button,
  CardHeader,
  CardTitle,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui";
import { useI18n } from "@/design-system/i18n";
import { endedOrderReason, isUnresolvedOrderStatus } from "@/lib/order-status";
import { ApiRequestError, SignalLoomApiClient } from "@/lib/api";
import { computePositionMetrics, decimalSign, formatMoney } from "@/lib/format";
import { getRadarBriefing } from "@/lib/radar-api";
import type { RadarBriefingResponse } from "@/lib/radar-schemas";
import { humanizeRiskReasons, orderCurrency } from "@/lib/risk-reason";
import { getLatestSleepDigest } from "@/lib/sleep-api";
import type { SleepMorningDigest } from "@/lib/sleep-schemas";
import type {
  AccountSnapshot,
  OrderIntentRequest,
  OrderRecord,
  PendingApproval,
  ReconciliationSummary,
  Balance,
} from "@/lib/schemas";
import type { StrategySchedule, WorkflowGraph } from "@/lib/workflow-schemas";

interface DashboardClientProps {
  apiClient?: SignalLoomApiClient;
  pollIntervalMs?: number;
}

export function DashboardClient({
  apiClient,
  pollIntervalMs = 15_000,
}: DashboardClientProps) {
  const { messages, locale } = useI18n();
  const client = useMemo(
    () => apiClient ?? new SignalLoomApiClient(),
    [apiClient],
  );

  const [account, setAccount] = useState<AccountSnapshot | null>(null);
  const [orders, setOrders] = useState<OrderRecord[] | null>(null);
  const [schedules, setSchedules] = useState<StrategySchedule[] | null>();
  const [workflows, setWorkflows] = useState<WorkflowGraph[] | null>(null);
  const [approvals, setApprovals] = useState<PendingApproval[]>([]);
  const [cancellingKeys, setCancellingKeys] = useState<ReadonlySet<string>>(() => new Set());
  const cancellingKeysRef = useRef<Set<string>>(new Set());
  const [reconciling, setReconciling] = useState(false);
  const [syncSummary, setSyncSummary] = useState<ReconciliationSummary | null>(null);
  const [resolvingOrder, setResolvingOrder] = useState<OrderRecord | null>(null);
  const [bannerError, setBannerError] = useState<string | null>(null);
  const [radarBriefing, setRadarBriefing] = useState<RadarBriefingResponse | null>(null);
  const [radarDrawerOpen, setRadarDrawerOpen] = useState(false);
  const showRadarBriefing = useCallback((next: RadarBriefingResponse) => {
    // The scan poll and the dashboard poll overlap, so keep whichever briefing is newer.
    setRadarBriefing((shown) =>
      shown && Date.parse(shown.generated_at_utc) > Date.parse(next.generated_at_utc)
        ? shown
        : next,
    );
  }, []);
  const radarScan = useRadarScan({ briefing: radarBriefing, onBriefing: showRadarBriefing });
  const [sleepDigest, setSleepDigest] = useState<SleepMorningDigest | null>(null);
  const [receiptTarget, setReceiptTarget] = useState<{
    scheduleId?: string;
    orderKey?: string;
    selectedReceiptId?: string | null;
    title?: string;
  } | null>(null);
  const [parallelTarget, setParallelTarget] = useState<{
    scheduleId: string;
    scheduleName: string;
  } | null>(null);
  const refreshData = useCallback(async (signal: AbortSignal) => {
    // Fire optional secondary briefings without blocking core account/order refresh (P1-21)
    void getRadarBriefing({ signal })
      .then((res) => {
        if (!signal.aborted && res) showRadarBriefing(res);
      })
      .catch(() => {});
    void getLatestSleepDigest({ signal })
      .then((res) => {
        if (!signal.aborted) setSleepDigest(res);
      })
      .catch(() => {});

    const [balances, history, tasks, rules, pending] = await Promise.allSettled([
      client.getAccountSummary(signal), client.listOrders(50, signal),
      client.listSchedules(signal), client.listWorkflows(signal),
      client.listPendingApprovals(signal),
    ]);
    if (signal.aborted) return;
    setSchedules(tasks.status === "fulfilled" ? tasks.value : null);
    setWorkflows(rules.status === "fulfilled" ? rules.value : null);
    setAccount(balances.status === "fulfilled" ? balances.value : null);
    setOrders(history.status === "fulfilled" ? history.value : null);
    setApprovals(pending.status === "fulfilled" ? pending.value : []);
    const failed = [balances, history].find((response) => response.status === "rejected");
    setBannerError(failed ? String(failed.reason) : null);
  }, [client, showRadarBriefing]);
  const safety = useTradingStatus(client, pollIntervalMs, refreshData);
  const { refreshAll, refreshing, blocked } = safety;

  async function handleSubmitIntent(intent: OrderIntentRequest) {
    if (blocked) throw new Error(messages.workspace.blocked);
    await submitIntent(intent);
  }

  async function submitIntent(intent: OrderIntentRequest): Promise<OrderRecord> {
    let record: OrderRecord;
    try {
      record = await client.submitOrderIntent(intent);
      const reason = endedOrderReason(record);
      if (reason) throw new ApiRequestError(422, "risk_rejected", reason, [reason]);
      if (isUnresolvedOrderStatus(record.status)) {
        // A 5xx-class error makes the order form keep its key instead of reporting success.
        throw new ApiRequestError(
          503,
          record.status,
          locale === "ko"
            ? "증권사 접수 여부를 아직 확인하지 못했어요."
            : "The broker has not confirmed this order yet.",
        );
      }
    } catch (err) {
      // The server records rejected orders too, so show the new audit log row.
      void refreshAll();
      throw err;
    }
    await refreshAll();
    return record;
  }

  async function handleCancelOrder(idempotencyKey: string) {
    if (cancellingKeysRef.current.has(idempotencyKey)) return;
    cancellingKeysRef.current.add(idempotencyKey);
    setCancellingKeys(new Set(cancellingKeysRef.current));
    setBannerError(null);
    try {
      await client.cancelOrder(idempotencyKey);
      await refreshAll();
    } catch (err) {
      setBannerError(
        err instanceof Error ? err.message : messages.errors.orderCancelFailed,
      );
    } finally {
      cancellingKeysRef.current.delete(idempotencyKey);
      setCancellingKeys(new Set(cancellingKeysRef.current));
    }
  }

  async function handleReconcileOrders() {
    if (reconciling) return;
    setReconciling(true);
    setSyncSummary(null);
    setBannerError(null);
    try {
      setSyncSummary(await client.reconcileOrders());
      await refreshAll();
    } catch (err) {
      setBannerError(
        err instanceof Error ? err.message : messages.errors.apiReachFailed,
      );
    } finally {
      setReconciling(false);
    }
  }

  const error = safety.error ?? bannerError;
  const [orderSectionOpen, setOrderSectionOpen] = useState(false);
  const [draftFills, setDraftFills] = useState(0);
  const orderSectionRef = useRef<HTMLDetailsElement>(null);

  useEffect(() => {
    publishCopilotContext({ page: "/" });
    function onFillDraft() {
      setOrderSectionOpen(true);
      setDraftFills((count) => count + 1);
    }
    window.addEventListener(COPILOT_FILL_ORDER_EVENT, onFillDraft);
    return () => window.removeEventListener(COPILOT_FILL_ORDER_EVENT, onFillDraft);
  }, []);

  useEffect(() => {
    // Runs after the section has opened, so the scroll target has its full height.
    if (draftFills > 0) orderSectionRef.current?.scrollIntoView({ behavior: "smooth", block: "start" });
  }, [draftFills]);

  const mode = safety.status?.trading_mode;
  const title = mode === "paper" ? (locale === "ko" ? "내 모의투자 계좌" : "My paper account")
    : mode === "live" ? (locale === "ko" ? "내 실전매매 계좌" : "My live account") : (locale === "ko" ? "내 계좌" : "My account");
  return (
    <Workspace page="/" safety={safety}>
      {error && <Alert role="alert" tone="warning">{error}</Alert>}
      {safety.status?.kill_switch.active && (
        <Alert tone="error">{messages.killSwitch.statusActive} · {safety.status.kill_switch.reason}</Alert>
      )}
      <section className="sl-hero-card p-6 max-sm:p-4">
        <VStack gap={5}>
          <HStack wrap="wrap" align="center" justify="between" gap={3}>
            <VStack gap={2}>
              <HStack align="center" gap={2} wrap="wrap">
                <span className="inline-flex items-center gap-2 rounded-full border border-border-strong bg-canvas/70 px-3 py-1 text-xs font-medium text-muted-foreground">
                  <span className={`sl-live-dot size-2 rounded-full ${mode === "live" ? "bg-live" : "bg-success"}`} />
                  {mode === "paper"
                    ? (locale === "ko" ? "모의투자 안전 연습 중 · 실제 돈이 나가지 않아요" : "Safe paper mode · Zero real money at risk")
                    : `${messages.header.brokerLabel} · ${safety.status?.broker.toUpperCase() ?? "—"}`}
                </span>
              </HStack>
              <Heading level={1}>{title}</Heading>
              <Text size="sm" color="secondary">{messages.header.brokerLabel} · {safety.status?.broker.toUpperCase() ?? "—"}</Text>
            </VStack>
            <HStack gap={2} wrap="wrap" align="center">
              <Action href="/studio" variant="primary" icon={<Sparkles size={16} />} endContent={<ArrowRight size={15} />}
                label={locale === "ko" ? "자동매매 시작하기" : "Start autopilot"} />
              <Action label={refreshing ? messages.header.refreshing : messages.header.refreshNow}
                icon={<RefreshCw size={16} className={refreshing ? "animate-spin" : ""} />}
                data-testid="refresh-now" onClick={() => void refreshAll()} />
            </HStack>
          </HStack>
          <Grid columns={{ minWidth: 315, max: 2 }} gap={4} aria-label={messages.balances.sectionLabel}>
            <EquityCard currency="KRW" balance={account?.balances.KRW} />
            <EquityCard currency="USD" balance={account?.balances.USD} />
          </Grid>
        </VStack>
      </section>
      <PendingApprovalsPanel approvals={approvals} blocked={blocked} client={client} onUpdated={refreshAll} />
      {sleepDigest &&
        (sleepDigest.blocked_buy_count +
          sleepDigest.macro_blackout_block_count +
          sleepDigest.capped_buy_count +
          sleepDigest.protective_sell_count >
          0) && (
          <SleepDigestCard digest={sleepDigest} />
        )}
      {radarBriefing && (
        <RadarBriefingStrip
          briefing={radarBriefing}
          scanning={radarScan.scanning}
          error={radarScan.scanError}
          onOpenDrawer={() => setRadarDrawerOpen(true)}
          onSelectSignal={() => setRadarDrawerOpen(true)}
          onTriggerScan={() => void radarScan.startScan()}
        />
      )}
      <AutopilotPanel
        schedules={schedules}
        workflows={workflows}
        client={client}
        safety={safety}
        refresh={refreshAll}
        onInspectReceipts={(sched) =>
          setReceiptTarget({ scheduleId: sched.schedule_id, title: sched.name })
        }
        onOpenParallel={(sched) =>
          setParallelTarget({ scheduleId: sched.schedule_id, scheduleName: sched.name })
        }
      />
      <Card padding={0}>
        <details
          ref={orderSectionRef}
          className="group scroll-mt-20"
          open={orderSectionOpen}
          onToggle={(e) => setOrderSectionOpen(e.currentTarget.open)}
        >
          <summary className="flex items-center gap-3 px-5 py-4 text-sm font-semibold">
            <span className="sl-icon-pill bg-backtest-surface text-backtest"><CirclePlus size={18} /></span>
            <VStack gap={0}>
              <Text weight="semibold">{messages.orderForm.title}</Text>
              <Text color="secondary" size="sm">{locale === "ko" ? "종목을 고르고 현재가로 바로 사고팔아 보세요" : "Pick a stock and trade with live quote lookup"}</Text>
            </VStack>
            <ChevronDown size={16} className="ml-auto text-muted-foreground transition-transform group-open:rotate-180" />
          </summary>
          <OrderIntentForm client={client} mode={mode} blocked={blocked} onSubmitIntent={handleSubmitIntent} />
        </details>
      </Card>

      <Grid columns={{ minWidth: 340, max: (account?.positions.length || orders?.length) ? 1 : 2 }} gap={4}>
        <Card padding={5}>
          <section aria-label={messages.positions.title}>
            <CardHeader>
              <HStack align="center" gap={2}>
                <span className="sl-icon-pill bg-surface-elevated text-accent"><Briefcase size={17} /></span>
                <CardTitle>{messages.positions.title}</CardTitle>
              </HStack>
            </CardHeader>
            {account && account.positions.length > 0 ? (
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>{messages.positions.symbol}</TableHead>
                    <TableHead className="text-right">
                      {messages.positions.qty}
                    </TableHead>
                    <TableHead className="text-right">
                      {messages.positions.avgCost}
                    </TableHead>
                    <TableHead className="text-right">
                      {messages.positions.last}
                    </TableHead>
                    <TableHead className="text-right">
                      {messages.positions.marketValue}
                    </TableHead>
                    <TableHead className="pr-0 text-right">
                      {messages.positions.unrealizedPnl}
                    </TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {account.positions.map((pos) => {
                    const metrics = computePositionMetrics(pos);
                    const key = `${pos.symbol.exchange}:${pos.symbol.ticker}`;
                    return (
                      <TableRow key={key}>
                        <TableCell className="font-mono font-semibold text-foreground">
                          {key}
                        </TableCell>
                        <TableCell className="sl-tabular text-right font-mono">
                          {pos.quantity}
                        </TableCell>
                        <TableCell className="sl-tabular text-right font-mono">
                          {formatMoney(pos.avg_cost, pos.currency)}
                        </TableCell>
                        <TableCell className="sl-tabular text-right font-mono">
                          {formatMoney(pos.last_price, pos.currency)}
                        </TableCell>
                        <TableCell className="sl-tabular text-right font-mono">
                          {metrics.marketValue}
                        </TableCell>
                        <TableCell
                          className={`sl-tabular pr-0 text-right font-mono font-semibold ${
                            metrics.isPositive
                              ? "text-profit"
                              : metrics.isNegative
                                ? "text-loss"
                                : "text-muted-foreground"
                          }`}
                        >
                          {metrics.unrealizedPnl}
                        </TableCell>
                      </TableRow>
                    );
                  })}
                </TableBody>
              </Table>
            ) : (
              <div className="rounded-lg border border-dashed border-border-strong bg-canvas/50 p-5 text-center">
                <VStack gap={2} align="center">
                  <Text weight="medium">{account ? messages.positions.empty : messages.workspace.unavailable}</Text>
                  <Text size="sm" color="secondary">
                    {locale === "ko" ? "위 추천 전략을 따라하거나 간편 주문으로 1주 연습해 보세요." : "Follow a starter strategy above or place a 1-share practice order."}
                  </Text>
                </VStack>
              </div>
            )}
          </section>
        </Card>

        <Card padding={5}>
          <section aria-label={messages.orderLog.title}>
            <CardHeader className="flex flex-wrap items-center justify-between gap-2">
              <HStack align="center" gap={2}>
                <span className="sl-icon-pill bg-surface-elevated text-accent"><ReceiptText size={17} /></span>
                <CardTitle>{messages.orderLog.title}</CardTitle>
              </HStack>
              <Action
                size="sm"
                variant="secondary"
                data-testid="reconcile-orders-btn"
                isDisabled={reconciling}
                icon={<RefreshCw size={14} className={reconciling ? "animate-spin" : ""} />}
                label={reconciling
                  ? (locale === "ko" ? "동기화 중…" : "Syncing…")
                  : (locale === "ko" ? "체결 동기화" : "Sync fills")}
                onClick={() => void handleReconcileOrders()}
              />
            </CardHeader>
            {syncSummary && (
              <Alert role="status" tone="success" className="mb-3">
                {describeSync(syncSummary, locale === "ko")}
              </Alert>
            )}
            {orders && orders.length > 0 ? (
              <Table className="text-xs sm:text-sm">
                <TableHeader>
                  <TableRow>
                    <TableHead>{messages.orderLog.symbol}</TableHead>
                    <TableHead>{messages.orderLog.sideType}</TableHead>
                    <TableHead className="text-right">
                      {messages.orderLog.qty}
                    </TableHead>
                    <TableHead className="text-right">
                      {messages.orderLog.limit}
                    </TableHead>
                    <TableHead>{messages.orderLog.status}</TableHead>
                    <TableHead>{messages.orderLog.brokerIdReason}</TableHead>
                    <TableHead className="pr-0 text-right">
                      {messages.orderLog.action}
                    </TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {orders.map((ord) => {
                    const ordCurrency = orderCurrency(ord.symbol);
                    const hasFill = decimalSign(ord.filled_qty) > 0;
                    const badgeTone =
                      ord.status === "filled"
                        ? "success"
                        : ord.status === "partially_filled"
                          ? "paper"
                          : ord.status === "rejected"
                            ? "danger"
                            : "neutral";
                    const canCancel =
                      (ord.status === "submitted" || ord.status === "partially_filled") &&
                      Boolean(ord.broker_order_id);
                    return (
                      <TableRow key={ord.idempotency_key}>
                        <TableCell className="font-mono font-semibold text-foreground">
                          {ord.symbol.exchange}:{ord.symbol.ticker}
                        </TableCell>
                        <TableCell>
                          <span
                            className={
                              ord.side === "buy"
                                ? "font-semibold text-profit"
                                : "font-semibold text-loss"
                            }
                          >
                            {messages.orderSide[ord.side]}
                          </span>{" "}
                          <span className="text-muted-foreground">
                            {messages.orderKind[ord.order_kind]}
                          </span>
                        </TableCell>
                        <TableCell className="sl-tabular text-right font-mono">
                          {hasFill ? `${ord.filled_qty}/${ord.quantity}` : ord.quantity}
                        </TableCell>
                        <TableCell className="sl-tabular text-right font-mono">
                          {ord.avg_fill_price
                            ? formatMoney(ord.avg_fill_price, ordCurrency)
                            : (ord.limit_price ?? messages.orderLog.marketShort)}
                        </TableCell>
                        <TableCell>
                          <Badge tone={badgeTone}>
                            {messages.orderStatus[ord.status]}
                          </Badge>
                        </TableCell>
                        <TableCell className={`text-xs text-muted-foreground max-sm:col-span-full ${ord.broker_order_id ? "font-mono" : ""}`}>
                          {ord.broker_order_id ??
                            (ord.rejection_reason
                              ? humanizeRiskReasons(ord.rejection_reason, { locale, currency: ordCurrency }).join(" ")
                              : "—")}
                        </TableCell>
                        <TableCell className="pr-0 text-right">
                          <div className="inline-flex items-center justify-end gap-1.5">
                            <Button
                              type="button"
                              variant="outline"
                              size="sm"
                              onClick={() =>
                                setReceiptTarget({
                                  orderKey: ord.idempotency_key,
                                  title: `${ord.symbol.exchange}:${ord.symbol.ticker}`,
                                })
                              }
                            >
                              {locale === "ko" ? "영수증" : "Receipt"}
                            </Button>
                            {ord.status === "unknown_submit" && !ord.broker_order_id && (
                              <Button
                                type="button"
                                variant="outline"
                                size="sm"
                                data-testid="resolve-order-btn"
                                onClick={() => setResolvingOrder(ord)}
                              >
                                {locale === "ko" ? "접수 여부 정리" : "Resolve"}
                              </Button>
                            )}
                            {canCancel && (
                              <Button
                                type="button"
                                variant="outline"
                                size="sm"
                                disabled={cancellingKeys.has(ord.idempotency_key)}
                                onClick={() =>
                                  void handleCancelOrder(ord.idempotency_key)
                                }
                              >
                                {cancellingKeys.has(ord.idempotency_key)
                                  ? messages.orderLog.cancelling
                                  : messages.orderLog.cancel}
                              </Button>
                            )}
                          </div>
                        </TableCell>
                      </TableRow>
                    );
                  })}
                </TableBody>
              </Table>
            ) : (
              <div className="rounded-lg border border-dashed border-border-strong bg-canvas/50 p-5 text-center">
                <VStack gap={2} align="center">
                  <Text weight="medium">{orders ? messages.orderLog.empty : messages.workspace.unavailable}</Text>
                  <Text size="sm" color="secondary">
                    {locale === "ko" ? "모든 주문은 리스크 검사 후 이곳에 투명하게 기록돼요." : "Every order passes risk checks and is recorded transparently here."}
                  </Text>
                </VStack>
              </div>
            )}
          </section>
        </Card>
      </Grid>
      {resolvingOrder && (
        <ResolveOrderDialog order={resolvingOrder} client={client}
          onClose={() => setResolvingOrder(null)} onResolved={refreshAll} />
      )}
      <RadarDrawer
        isOpen={radarDrawerOpen}
        onOpenChange={setRadarDrawerOpen}
        briefing={radarBriefing}
        safetyBlocked={!safety.paperReady}
        safetyReason={safety.status?.kill_switch.reason}
        scanning={radarScan.scanning}
        apiClient={client}
        onTriggerScan={() => void radarScan.startScan()}
        onSubmitPracticeOrder={async (intent) => {
          const ok = await safety.verifyPaper();
          if (!ok) {
            throw new Error(
              locale === "ko"
                ? "1주 연습 주문은 모의투자(PAPER) 정상 상태에서만 실행할 수 있어요."
                : "1-share practice orders are restricted to verified PAPER mode.",
            );
          }
          return submitIntent(intent);
        }}
      />
      <DecisionReceiptDrawer
        isOpen={receiptTarget !== null}
        onOpenChange={(open) => {
          if (!open) setReceiptTarget(null);
        }}
        scheduleId={receiptTarget?.scheduleId}
        orderKey={receiptTarget?.orderKey}
        selectedReceiptId={receiptTarget?.selectedReceiptId}
        title={receiptTarget?.title}
        locale={locale}
      />
      {parallelTarget && (
        <ParallelUniverseDialog
          isOpen
          onOpenChange={(open) => {
            if (!open) setParallelTarget(null);
          }}
          scheduleId={parallelTarget.scheduleId}
          scheduleName={parallelTarget.scheduleName}
          locale={locale}
          onSelectReceipt={(receiptId) => {
            const schedId = parallelTarget.scheduleId;
            const schedName = parallelTarget.scheduleName;
            setParallelTarget(null);
            setReceiptTarget({
              scheduleId: schedId,
              selectedReceiptId: receiptId,
              title: schedName,
            });
          }}
        />
      )}
    </Workspace>
  );
}

function describeSync(summary: ReconciliationSummary, ko: boolean): string {
  const { checked, updated, filled, partially_filled: partial, cancelled, rejected } = summary;
  if (checked === 0) {
    return ko ? "동기화 완료 · 확인할 미체결 주문이 없어요." : "Synced · No open orders to check.";
  }
  if (updated === 0) {
    return ko
      ? `동기화 완료 · 미체결 주문 ${checked}건을 확인했고 바뀐 내용이 없어요.`
      : `Synced · Checked ${checked} open orders, nothing changed.`;
  }
  return ko
    ? `동기화 완료 · ${checked}건 확인, ${updated}건 변경 (체결 ${filled}, 부분 체결 ${partial}, 취소 ${cancelled}, 거절 ${rejected})`
    : `Synced · ${checked} checked, ${updated} updated (${filled} filled, ${partial} partial, ${cancelled} cancelled, ${rejected} rejected)`;
}

function EquityCard({ currency, balance }: { currency: "KRW" | "USD"; balance?: Balance }) {
  const { messages: { balances, workspace }, locale } = useI18n();
  const domestic = currency === "KRW";
  const sign = decimalSign(balance?.daily_pnl ?? "0");
  return (
    <div className="sl-wallet-tile p-5 max-sm:p-4">
      <div className="sl-tabular space-y-4">
        <div className="flex items-center justify-between gap-2">
          <HStack align="center" gap={2}>
            <span className={`sl-icon-pill ${domestic ? "bg-backtest-surface text-backtest" : "bg-success-surface text-success-text"}`}>
              {domestic ? <Wallet size={18} /> : <CircleDollarSign size={18} />}
            </span>
            <h2 className="text-sm font-semibold">{domestic ? balances.krwTitle : balances.usdTitle}</h2>
          </HStack>
          <span className="rounded-full bg-surface-elevated px-2.5 py-0.5 text-xs font-medium text-muted-foreground">
            {currency}
          </span>
        </div>
        <p data-testid={domestic ? "krw-equity" : "usd-equity"}
          className="text-3xl font-bold tracking-tight sm:text-4xl">
          {balance ? formatMoney(balance.total_equity, currency) : "—"}
        </p>
        <dl className="grid grid-cols-[auto_1fr] gap-2 border-t border-border pt-3 text-sm">
          <dt className="text-muted-foreground">{workspace.daily}</dt>
          <dd className={`text-right font-semibold ${sign > 0 ? "text-profit" : sign < 0 ? "text-loss" : ""}`}>
            {sign > 0 ? "+" : ""}{balance ? formatMoney(balance.daily_pnl, currency) : "—"}
          </dd>
          <dt className="text-muted-foreground">{balances.cashAvailable}</dt>
          <dd className="text-right font-medium">{balance ? formatMoney(balance.cash_available, currency) : "—"}</dd>
        </dl>
        {balance && <p className="text-xs text-muted-foreground">
          {workspace.asOf} · <time dateTime={balance.as_of_utc}>{new Date(balance.as_of_utc).toLocaleString(locale)}</time>
        </p>}
      </div>
    </div>
  );
}
