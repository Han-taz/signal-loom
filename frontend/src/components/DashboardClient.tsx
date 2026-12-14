"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { KillSwitchControl } from "@/components/KillSwitchControl";
import { OrderIntentForm } from "@/components/OrderIntentForm";
import { TradingModeBadge } from "@/components/TradingModeBadge";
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

  // Stale-polling guard (docs/defensive-patterns/frontend.md):
  // Out-of-order responses with a lower sequence number never overwrite newer state.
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
          err instanceof Error ? err.message : "Failed to load broker balances";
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
        err instanceof Error ? err.message : "Failed to reach SignalLoom API",
      );
    } finally {
      if (seq === requestSeqRef.current) {
        setRefreshing(false);
      }
    }
  }, [client]);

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
    // F.2: Commit state strictly from backend response, never optimistically.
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
        err instanceof Error ? err.message : "Order cancellation failed",
      );
    } finally {
      setCancellingKey(null);
    }
  }

  const krwBalance = account?.balances.KRW;
  const usdBalance = account?.balances.USD;

  return (
    <div className="mx-auto max-w-6xl space-y-6 px-4 py-6 sm:px-6">
      <header className="flex flex-wrap items-center justify-between gap-4 border-b border-slate-800 pb-4">
        <div>
          <div className="flex items-center gap-3">
            <h1 className="text-xl font-bold tracking-tight text-slate-100">
              SignalLoom
            </h1>
            <TradingModeBadge mode={systemStatus?.trading_mode ?? null} />
          </div>
          <p className="mt-1 text-xs text-slate-400">
            Broker: {systemStatus?.broker?.toUpperCase() ?? "—"} · Deterministic Risk &amp; Execution Core
          </p>
        </div>

        <button
          type="button"
          onClick={() => void refreshAll()}
          className="rounded-lg border border-slate-700 bg-slate-900 px-3 py-1.5 text-xs font-medium text-slate-200 transition-colors hover:bg-slate-800"
        >
          {refreshing ? "Refreshing..." : "Refresh Now"}
        </button>
      </header>

      {bannerError ? (
        <div
          role="alert"
          className="rounded-lg border border-amber-500/40 bg-amber-950/40 px-4 py-2.5 text-sm text-amber-200"
        >
          {bannerError}
        </div>
      ) : null}

      <KillSwitchControl
        state={systemStatus?.kill_switch ?? null}
        onToggle={handleKillSwitchToggle}
      />

      <section aria-label="Account Balances" className="sl-panel-container">
        <div className="sl-metrics-grid">
          <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-4">
            <p className="text-xs font-semibold tracking-wider text-slate-400 uppercase">
              Domestic Account (KRW)
            </p>
            <p
              data-testid="krw-equity"
              className="mt-2 text-2xl font-bold text-slate-100"
            >
              {krwBalance ? formatMoney(krwBalance.total_equity, "KRW") : "—"}
            </p>
            <p className="mt-1 text-xs text-slate-400">
              Cash Available:{" "}
              {krwBalance ? formatMoney(krwBalance.cash_available, "KRW") : "—"}
            </p>
          </div>

          <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-4">
            <p className="text-xs font-semibold tracking-wider text-slate-400 uppercase">
              US Account (USD)
            </p>
            <p
              data-testid="usd-equity"
              className="mt-2 text-2xl font-bold text-slate-100"
            >
              {usdBalance ? formatMoney(usdBalance.total_equity, "USD") : "—"}
            </p>
            <p className="mt-1 text-xs text-slate-400">
              Cash Available:{" "}
              {usdBalance ? formatMoney(usdBalance.cash_available, "USD") : "—"}
            </p>
          </div>
        </div>
      </section>

      <section
        aria-label="Open Positions"
        className="rounded-xl border border-slate-800 bg-slate-900/70 p-4"
      >
        <h2 className="mb-3 text-sm font-semibold tracking-wider text-slate-200 uppercase">
          Open Positions
        </h2>
        {account && account.positions.length > 0 ? (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead className="border-b border-slate-800 text-xs text-slate-400 uppercase">
                <tr>
                  <th className="py-2 pr-4">Symbol</th>
                  <th className="py-2 pr-4 text-right">Qty</th>
                  <th className="py-2 pr-4 text-right">Avg Cost</th>
                  <th className="py-2 pr-4 text-right">Last</th>
                  <th className="py-2 pr-4 text-right">Market Value</th>
                  <th className="py-2 text-right">Unrealized PnL</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/70">
                {account.positions.map((pos) => {
                  const metrics = computePositionMetrics(pos);
                  const key = `${pos.symbol.exchange}:${pos.symbol.ticker}`;
                  return (
                    <tr key={key}>
                      <td className="py-2.5 pr-4 font-mono font-semibold text-slate-100">
                        {key}
                      </td>
                      <td className="py-2.5 pr-4 text-right font-mono">{pos.quantity}</td>
                      <td className="py-2.5 pr-4 text-right font-mono">
                        {formatMoney(pos.avg_cost, pos.currency)}
                      </td>
                      <td className="py-2.5 pr-4 text-right font-mono">
                        {formatMoney(pos.last_price, pos.currency)}
                      </td>
                      <td className="py-2.5 pr-4 text-right font-mono">
                        {metrics.marketValue}
                      </td>
                      <td
                        className={`py-2.5 text-right font-mono font-semibold ${
                          metrics.isPositive
                            ? "text-emerald-400"
                            : metrics.isNegative
                              ? "text-rose-400"
                              : "text-slate-300"
                        }`}
                      >
                        {metrics.unrealizedPnl}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        ) : (
          <p className="text-sm text-slate-400">No open positions.</p>
        )}
      </section>

      <OrderIntentForm onSubmitIntent={handleSubmitIntent} />

      <section
        aria-label="Order Audit Log"
        className="rounded-xl border border-slate-800 bg-slate-900/70 p-4"
      >
        <h2 className="mb-3 text-sm font-semibold tracking-wider text-slate-200 uppercase">
          Order Audit Log
        </h2>
        {orders.length > 0 ? (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs sm:text-sm">
              <thead className="border-b border-slate-800 text-xs text-slate-400 uppercase">
                <tr>
                  <th className="py-2 pr-3">Symbol</th>
                  <th className="py-2 pr-3">Side / Type</th>
                  <th className="py-2 pr-3 text-right">Qty</th>
                  <th className="py-2 pr-3 text-right">Limit</th>
                  <th className="py-2 pr-3">Status</th>
                  <th className="py-2 pr-3">Broker ID / Reason</th>
                  <th className="py-2 text-right">Action</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/70">
                {orders.map((ord) => (
                  <tr key={ord.idempotency_key}>
                    <td className="py-2.5 pr-3 font-mono font-semibold text-slate-100">
                      {ord.symbol.exchange}:{ord.symbol.ticker}
                    </td>
                    <td className="py-2.5 pr-3 uppercase">
                      <span
                        className={
                          ord.side === "buy" ? "text-emerald-300" : "text-rose-300"
                        }
                      >
                        {ord.side}
                      </span>{" "}
                      <span className="text-slate-400">{ord.order_kind}</span>
                    </td>
                    <td className="py-2.5 pr-3 text-right font-mono">{ord.quantity}</td>
                    <td className="py-2.5 pr-3 text-right font-mono">
                      {ord.limit_price ?? "MKT"}
                    </td>
                    <td className="py-2.5 pr-3">
                      <span className="rounded bg-slate-800 px-2 py-0.5 font-mono text-xs uppercase text-slate-200">
                        {ord.status}
                      </span>
                    </td>
                    <td className="py-2.5 pr-3 font-mono text-xs text-slate-300">
                      {ord.broker_order_id ?? ord.rejection_reason ?? "—"}
                    </td>
                    <td className="py-2.5 text-right">
                      {ord.status === "submitted" && ord.broker_order_id ? (
                        <button
                          type="button"
                          disabled={cancellingKey === ord.idempotency_key}
                          onClick={() => void handleCancelOrder(ord.idempotency_key)}
                          className="rounded border border-slate-700 px-2.5 py-1 text-xs text-slate-200 hover:bg-slate-800 disabled:opacity-50"
                        >
                          {cancellingKey === ord.idempotency_key
                            ? "Cancelling..."
                            : "Cancel"}
                        </button>
                      ) : (
                        <span className="text-slate-600">—</span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <p className="text-sm text-slate-400">No orders recorded yet.</p>
        )}
      </section>
    </div>
  );
}
