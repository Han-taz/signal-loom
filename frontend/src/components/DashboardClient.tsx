"use client";

import { RefreshCw } from "lucide-react";
import Link from "next/link";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { KillSwitchControl } from "@/components/KillSwitchControl";
import { OrderIntentForm } from "@/components/OrderIntentForm";
import { TradingModeBadge } from "@/components/TradingModeBadge";
import {
  Alert,
  Badge,
  Button,
  Card,
  CardHeader,
  CardTitle,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
  ThemeControls,
} from "@/components/ui";
import { useI18n } from "@/design-system/i18n";
import { SignalLoomApiClient } from "@/lib/api";
import { computePositionMetrics, formatMoney } from "@/lib/format";
import type {
  AccountSnapshot,
  OrderIntentRequest,
  OrderRecord,
  SystemStatus,
} from "@/lib/schemas";

interface DashboardClientProps {
  apiClient?: SignalLoomApiClient;
  pollIntervalMs?: number;
}

export function DashboardClient({
  apiClient,
  pollIntervalMs = 15_000,
}: DashboardClientProps) {
  const { messages } = useI18n();
  const client = useMemo(
    () => apiClient ?? new SignalLoomApiClient(),
    [apiClient],
  );

  const [systemStatus, setSystemStatus] = useState<SystemStatus | null>(null);
  const [account, setAccount] = useState<AccountSnapshot | null>(null);
  const [orders, setOrders] = useState<OrderRecord[]>([]);
  const [refreshing, setRefreshing] = useState(false);
  const [cancellingKey, setCancellingKey] = useState<string | null>(null);
  const [bannerError, setBannerError] = useState<string | null>(null);

  // Stale-polling guard (docs/defensive-patterns/frontend.md)
  const requestSeqRef = useRef(0);
  const abortRef = useRef<AbortController | null>(null);

  const refreshAll = useCallback(async () => {
    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;
    const seq = ++requestSeqRef.current;

    setRefreshing(true);
    try {
      const [statusRes, ordersRes] = await Promise.all([
        client.getSystemStatus(controller.signal),
        client.listOrders(50, controller.signal),
      ]);

      let accountRes: AccountSnapshot | null = null;
      let accountErr: string | null = null;
      try {
        accountRes = await client.getAccountSummary(controller.signal);
      } catch (err) {
        accountErr =
          err instanceof Error ? err.message : messages.errors.balancesLoadFailed;
      }

      if (seq !== requestSeqRef.current || controller.signal.aborted) {
        return;
      }

      setSystemStatus(statusRes);
      setOrders(ordersRes);
      if (accountRes !== null) {
        setAccount(accountRes);
      }
      setBannerError(accountErr);
    } catch (err) {
      if (controller.signal.aborted || seq !== requestSeqRef.current) {
        return;
      }
      setBannerError(
        err instanceof Error ? err.message : messages.errors.apiReachFailed,
      );
    } finally {
      if (seq === requestSeqRef.current) {
        setRefreshing(false);
      }
    }
  }, [client, messages.errors.apiReachFailed, messages.errors.balancesLoadFailed]);

  useEffect(() => {
    void refreshAll();
    if (pollIntervalMs <= 0) {
      return () => {
        abortRef.current?.abort();
      };
    }
    const timer = window.setInterval(() => {
      void refreshAll();
    }, pollIntervalMs);
    return () => {
      window.clearInterval(timer);
      abortRef.current?.abort();
    };
  }, [refreshAll, pollIntervalMs]);

  async function handleKillSwitchToggle(nextActive: boolean, reason: string) {
    const confirmed = await client.setKillSwitch(nextActive, reason);
    setSystemStatus((prev) =>
      prev ? { ...prev, kill_switch: confirmed } : prev,
    );
  }

  async function handleSubmitIntent(intent: OrderIntentRequest) {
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

  const krwBalance = account?.balances.KRW;
  const usdBalance = account?.balances.USD;

  return (
    <div className="mx-auto max-w-6xl space-y-6 px-4 py-6 sm:px-6">
      <header className="flex flex-wrap items-center justify-between gap-4 border-b border-border pb-4">
        <div>
          <div className="flex items-center gap-3">
            <h1 className="text-xl font-bold tracking-tight text-foreground">
              SignalLoom
            </h1>
            <TradingModeBadge mode={systemStatus?.trading_mode ?? null} />
          </div>
          <p className="mt-1 text-xs text-muted-foreground">
            {messages.header.brokerLabel}:{" "}
            {systemStatus?.broker?.toUpperCase() ?? "—"} ·{" "}
            {messages.header.subtitle}
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <Button variant="secondary" size="sm" asChild>
            <Link href="/studio">{messages.header.studioLink}</Link>
          </Button>
          <Button variant="ghost" size="sm" asChild>
            <Link href="/design-system">{messages.header.designSystemLink}</Link>
          </Button>
          <ThemeControls />
          <Button
            type="button"
            variant="outline"
            size="sm"
            data-testid="refresh-now"
            onClick={() => void refreshAll()}
          >
            <RefreshCw className="h-3.5 w-3.5" />
            <span>
              {refreshing
                ? messages.header.refreshing
                : messages.header.refreshNow}
            </span>
          </Button>
        </div>
      </header>

      {bannerError ? (
        <Alert role="alert" tone="warning">
          {bannerError}
        </Alert>
      ) : null}

      <KillSwitchControl
        state={systemStatus?.kill_switch ?? null}
        onToggle={handleKillSwitchToggle}
      />

      <section
        aria-label={messages.balances.sectionLabel}
        className="sl-panel-container"
      >
        <div className="sl-metrics-grid">
          <Card>
            <CardTitle>{messages.balances.krwTitle}</CardTitle>
            <p
              data-testid="krw-equity"
              className="sl-tabular mt-2 text-2xl font-bold text-foreground"
            >
              {krwBalance ? formatMoney(krwBalance.total_equity, "KRW") : "—"}
            </p>
            <p className="sl-tabular mt-1 text-xs text-muted-foreground">
              {messages.balances.cashAvailable}:{" "}
              {krwBalance ? formatMoney(krwBalance.cash_available, "KRW") : "—"}
            </p>
          </Card>

          <Card>
            <CardTitle>{messages.balances.usdTitle}</CardTitle>
            <p
              data-testid="usd-equity"
              className="sl-tabular mt-2 text-2xl font-bold text-foreground"
            >
              {usdBalance ? formatMoney(usdBalance.total_equity, "USD") : "—"}
            </p>
            <p className="sl-tabular mt-1 text-xs text-muted-foreground">
              {messages.balances.cashAvailable}:{" "}
              {usdBalance ? formatMoney(usdBalance.cash_available, "USD") : "—"}
            </p>
          </Card>
        </div>
      </section>

      <Card aria-label={messages.positions.title}>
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
            {messages.positions.empty}
          </p>
        )}
      </Card>

      <OrderIntentForm onSubmitIntent={handleSubmitIntent} />

      <Card aria-label={messages.orderLog.title}>
        <CardHeader>
          <CardTitle>{messages.orderLog.title}</CardTitle>
        </CardHeader>
        {orders.length > 0 ? (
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
            {messages.orderLog.empty}
          </p>
        )}
      </Card>
    </div>
  );
}
