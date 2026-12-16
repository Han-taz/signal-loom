"use client";

import { Button as Action } from "@astryxdesign/core/Button";
import { Card } from "@astryxdesign/core/Card";
import { Grid } from "@astryxdesign/core/Grid";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { Text } from "@astryxdesign/core/Text";
import { VStack } from "@astryxdesign/core/VStack";
import { ChevronDown, CircleDollarSign, CirclePlus, RefreshCw, Wallet } from "lucide-react";
import { useCallback, useMemo, useState } from "react";

import { AutopilotPanel } from "@/components/AutopilotPanel";
import { OrderIntentForm } from "@/components/OrderIntentForm";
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
import { SignalLoomApiClient } from "@/lib/api";
import { computePositionMetrics, decimalSign, formatMoney } from "@/lib/format";
import type {
  AccountSnapshot,
  OrderIntentRequest,
  OrderRecord,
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
  const [cancellingKey, setCancellingKey] = useState<string | null>(null);
  const [bannerError, setBannerError] = useState<string | null>(null);
  const refreshData = useCallback(async (signal: AbortSignal) => {
    const [balances, history, tasks, rules] = await Promise.allSettled([
      client.getAccountSummary(signal), client.listOrders(50, signal),
      client.listSchedules(signal), client.listWorkflows(signal),
    ]);
    if (signal.aborted) return;
    setSchedules(tasks.status === "fulfilled" ? tasks.value : null);
    setWorkflows(rules.status === "fulfilled" ? rules.value : null);
    setAccount(balances.status === "fulfilled" ? balances.value : null);
    setOrders(history.status === "fulfilled" ? history.value : null);
    const failed = [balances, history].find((response) => response.status === "rejected");
    setBannerError(failed ? String(failed.reason) : null);
  }, [client]);
  const safety = useTradingStatus(client, pollIntervalMs, refreshData);
  const { refreshAll, refreshing, blocked } = safety;

  async function handleSubmitIntent(intent: OrderIntentRequest) {
    if (blocked) throw new Error(messages.workspace.blocked);
    await client.submitOrderIntent(intent);
    await refreshAll();
  }

  async function handleCancelOrder(idempotencyKey: string) {
    setCancellingKey(idempotencyKey);
    setBannerError(null);
    try {
      await client.cancelOrder(idempotencyKey);
      await refreshAll();
    } catch (err) {
      setBannerError(
        err instanceof Error ? err.message : messages.errors.orderCancelFailed,
      );
    } finally {
      setCancellingKey(null);
    }
  }

  const error = safety.error ?? bannerError;
  const mode = safety.status?.trading_mode;
  const title = mode === "paper" ? (locale === "ko" ? "내 모의투자 계좌" : "My paper account")
    : mode === "live" ? (locale === "ko" ? "내 실전매매 계좌" : "My live account") : (locale === "ko" ? "내 계좌" : "My account");
  return (
    <Workspace page="/" safety={safety}>
      {error && <Alert role="alert" tone="warning">{error}</Alert>}
      {safety.status?.kill_switch.active && (
        <Alert tone="error">{messages.killSwitch.statusActive} · {safety.status.kill_switch.reason}</Alert>
      )}
      <Card padding={5}>
        <VStack gap={4}>
          <HStack wrap="wrap" align="center" justify="between" gap={3}>
            <VStack gap={1}>
              <Heading level={1}>{title}</Heading>
              <Text size="sm" color="secondary">{messages.header.brokerLabel} · {safety.status?.broker.toUpperCase() ?? "—"}</Text>
            </VStack>
            <Action label={refreshing ? messages.header.refreshing : messages.header.refreshNow}
              icon={<RefreshCw size={16} className={refreshing ? "animate-spin" : ""} />}
              data-testid="refresh-now" onClick={() => void refreshAll()} />
          </HStack>
          <Grid columns={{ minWidth: 315, max: 2 }} gap={4} aria-label={messages.balances.sectionLabel}>
            <EquityCard currency="KRW" balance={account?.balances.KRW} />
            <EquityCard currency="USD" balance={account?.balances.USD} />
          </Grid>
        </VStack>
      </Card>
      <AutopilotPanel schedules={schedules} workflows={workflows} client={client} safety={safety} refresh={refreshAll} />
      <Card padding={0}>
        <details className="group">
          <summary className="flex items-center gap-2 px-5 py-4 text-sm font-semibold">
            <CirclePlus size={18} /> <Text weight="semibold">{messages.orderForm.title}</Text>
            <Text color="secondary" size="sm">{locale === "ko" ? "바로 사고팔기" : "Quick buy & sell"}</Text>
            <ChevronDown size={16} className="ml-auto group-open:rotate-180" />
          </summary>
          <OrderIntentForm client={client} mode={mode} blocked={blocked} onSubmitIntent={handleSubmitIntent} />
        </details>
      </Card>

      <section aria-label={messages.positions.title}>
        <CardHeader>
          <CardTitle>{messages.positions.title}</CardTitle>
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
          <p className="text-sm text-muted-foreground">
            {account ? messages.positions.empty : messages.workspace.unavailable}
          </p>
        )}
      </section>

      <section aria-label={messages.orderLog.title}>
        <CardHeader>
          <CardTitle>{messages.orderLog.title}</CardTitle>
        </CardHeader>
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
              {orders.map((ord) => (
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
                    {ord.quantity}
                  </TableCell>
                  <TableCell className="sl-tabular text-right font-mono">
                    {ord.limit_price ?? messages.orderLog.marketShort}
                  </TableCell>
                  <TableCell>
                    <Badge tone={ord.status === "rejected" ? "danger" : "neutral"}>
                      {messages.orderStatus[ord.status]}
                    </Badge>
                  </TableCell>
                  <TableCell className="font-mono text-xs text-muted-foreground">
                    {ord.broker_order_id ?? ord.rejection_reason ?? "—"}
                  </TableCell>
                  <TableCell className="pr-0 text-right">
                    {ord.status === "submitted" && ord.broker_order_id ? (
                      <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        disabled={cancellingKey === ord.idempotency_key}
                        onClick={() =>
                          void handleCancelOrder(ord.idempotency_key)
                        }
                      >
                        {cancellingKey === ord.idempotency_key
                          ? messages.orderLog.cancelling
                          : messages.orderLog.cancel}
                      </Button>
                    ) : (
                      <span className="text-muted-foreground">—</span>
                    )}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        ) : (
          <p className="text-sm text-muted-foreground">
            {orders ? messages.orderLog.empty : messages.workspace.unavailable}
          </p>
        )}
      </section>
    </Workspace>
  );
}

function EquityCard({ currency, balance }: { currency: "KRW" | "USD"; balance?: Balance }) {
  const { messages: { balances, workspace }, locale } = useI18n();
  const domestic = currency === "KRW";
  const sign = decimalSign(balance?.daily_pnl ?? "0");
  return (
    <Card padding={5}>
      <div className="sl-tabular space-y-4">
        <div className="flex items-center justify-between gap-2">
          <h2 className="text-sm font-semibold">{domestic ? balances.krwTitle : balances.usdTitle}</h2>
          {domestic ? <Wallet size={19} /> : <CircleDollarSign size={19} />}
        </div>
        <p data-testid={domestic ? "krw-equity" : "usd-equity"}
          className="text-3xl font-semibold tracking-tight">
          {balance ? formatMoney(balance.total_equity, currency) : "—"}
        </p>
        <dl className="grid grid-cols-[auto_1fr] gap-1.5 text-sm">
          <dt className="text-muted-foreground">{workspace.daily}</dt>
          <dd className={`text-right font-semibold ${sign > 0 ? "text-profit" : sign < 0 ? "text-loss" : ""}`}>
            {sign > 0 ? "+" : ""}{balance ? formatMoney(balance.daily_pnl, currency) : "—"}
          </dd>
          <dt className="text-muted-foreground">{balances.cashAvailable}</dt>
          <dd className="text-right">{balance ? formatMoney(balance.cash_available, currency) : "—"}</dd>
        </dl>
        {balance && <p className="text-xs text-muted-foreground">
          {workspace.asOf} · <time dateTime={balance.as_of_utc}>{new Date(balance.as_of_utc).toLocaleString(locale)}</time>
        </p>}
      </div>
    </Card>
  );
}
