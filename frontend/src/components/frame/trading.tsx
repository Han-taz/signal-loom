"use client";

import {
  createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, useSyncExternalStore,
  type ReactNode,
} from "react";

import { useTradingStatus, type TradingStatus } from "@/components/frame/use-trading-status";
import { useCopy } from "@/design-system/i18n";
import { SignalLoomApiClient } from "@/lib/api";
import type { AccountSnapshot, OrderRecord, PendingApproval, Quote, SymbolId } from "@/lib/schemas";
import {
  browserAttemptStore, OrderDesk, type OrderRequest, type PendingAttempt, type SubmitOutcome,
} from "@/lib/trading/order-desk";
import { getMarketCalendar, type MarketCalendar } from "@/lib/trading/market-calendar";
import { atNewestPrices, newestQuote, withQuote, type PriceBook } from "@/lib/trading/price-book";
import { resourceData, usePolledResource, type Resource } from "@/lib/trading/resource";
import type { StrategySchedule } from "@/lib/workflow-schemas";

const ORDER_PAGE = 200;
/** A session starts at most a few times a day, and the clock covers the time between reads. */
const CALENDAR_EVERY = 40;

export interface Trading {
  client: SignalLoomApiClient;
  safety: TradingStatus;
  account: Resource<AccountSnapshot>;
  /** Reads a quote, and lets every price of that symbol on the page follow it. */
  getQuote: (symbol: SymbolId, signal?: AbortSignal) => Promise<Quote>;
  /** The one current price of a symbol, with its time. Null when neither a quote nor the account has one. */
  priceOf: (symbol: SymbolId) => { price: string; asOf: string } | null;
  /** Newest orders first, at most `orderPage`. */
  orders: Resource<OrderRecord[]>;
  orderPage: number;
  approvals: Resource<PendingApproval[]>;
  /** Every schedule, with the shares its strategy owns and what its stops cannot do. */
  schedules: Resource<StrategySchedule[]>;
  /** Sessions and holidays. Read it with `marketState`. */
  calendar: Resource<MarketCalendar>;
  refreshing: boolean;
  /** Re-reads the account, the orders, the approvals and the schedules. Never touches the halt state. */
  refreshBook: () => Promise<void>;
  /** The one way to place an order. Risk checks run on the server for every call. */
  submitOrder: (order: OrderRequest) => Promise<SubmitOutcome>;
  retryAttempt: (attempt: PendingAttempt) => Promise<SubmitOutcome>;
  dismissAttempt: (attempt: PendingAttempt) => void;
  /** Orders sent from this browser whose result is unknown. */
  attempts: readonly PendingAttempt[];
  /** The newest attempt that the order list resolved, for the ticket to report. */
  lastSettled: OrderRecord | null;
}

const TradingContext = createContext<Trading | null>(null);
const NO_ATTEMPTS: readonly PendingAttempt[] = [];

export function useTrading(): Trading {
  const value = useContext(TradingContext);
  if (!value) throw new Error("useTrading must be used inside TradingProvider");
  return value;
}

interface TradingProviderProps {
  children: ReactNode;
  apiClient?: SignalLoomApiClient;
  /** 0 loads once, which tests use. */
  pollIntervalMs?: number;
}

export function TradingProvider({ children, apiClient, pollIntervalMs = 15_000 }: TradingProviderProps) {
  const t = useCopy();
  const client = useMemo(() => apiClient ?? new SignalLoomApiClient(), [apiClient]);
  const safety = useTradingStatus(client, pollIntervalMs);

  const loadAccount = useCallback((signal: AbortSignal) => client.getAccountSummary(signal), [client]);
  const loadOrders = useCallback((signal: AbortSignal) => client.listOrders(ORDER_PAGE, signal), [client]);
  const loadApprovals = useCallback((signal: AbortSignal) => client.listPendingApprovals(signal), [client]);
  const account = usePolledResource(loadAccount, pollIntervalMs);
  const orders = usePolledResource(loadOrders, pollIntervalMs);
  const approvals = usePolledResource(loadApprovals, pollIntervalMs);
  const loadSchedules = useCallback((signal: AbortSignal) => client.listSchedules(signal), [client]);
  const schedules = usePolledResource(loadSchedules, pollIntervalMs);

  const [quotes, setQuotes] = useState<PriceBook>(() => new Map());
  const getQuote = useCallback(async (symbol: SymbolId, signal?: AbortSignal) => {
    const quote = await client.getQuote(symbol.exchange, symbol.ticker, signal);
    setQuotes((book) => withQuote(book, quote));
    return quote;
  }, [client]);
  const priced = useMemo(() => atNewestPrices(account.resource, quotes), [account.resource, quotes]);
  const priceOf = useCallback((symbol: SymbolId) => newestQuote(symbol, resourceData(priced), quotes), [priced, quotes]);

  const loadCalendar = useCallback((signal: AbortSignal) => getMarketCalendar(client, signal), [client]);
  const calendar = usePolledResource(loadCalendar, pollIntervalMs * CALENDAR_EVERY);

  const { refresh: refreshAccount } = account;
  const { refresh: refreshOrders } = orders;
  const { refresh: refreshApprovals } = approvals;
  const { refresh: refreshSchedules } = schedules;
  const refreshBook = useCallback(async () => {
    await Promise.all([refreshAccount(), refreshOrders(), refreshApprovals(), refreshSchedules()]);
  }, [refreshAccount, refreshApprovals, refreshOrders, refreshSchedules]);

  const blockedReason = useRef<string | null>(null);
  blockedReason.current = safety.unverified
    ? t("거래 상태를 확인하지 못해 주문을 막았습니다.", "Trading status is unknown, so orders are blocked.")
    : safety.blocked
      ? t("거래가 정지되어 있어 주문할 수 없습니다.", "Trading is halted, so orders are blocked.")
      : null;
  const desk = useMemo(
    () => new OrderDesk({ client, store: browserAttemptStore, blockedReason: () => blockedReason.current }),
    [client],
  );
  useEffect(() => desk.restore(), [desk]);
  const attempts = useSyncExternalStore(desk.subscribe, desk.getAttempts, () => NO_ATTEMPTS);

  const [lastSettled, setLastSettled] = useState<OrderRecord | null>(null);
  const orderList = resourceData(orders.resource);
  useEffect(() => {
    const settled = orderList ? desk.settleFrom(orderList) : [];
    if (settled[0]) setLastSettled(settled[0]);
  }, [attempts, desk, orderList]);

  const report = useCallback(async (sending: Promise<SubmitOutcome>) => {
    setLastSettled(null);
    const outcome = await sending;
    // The server records rejected orders too, so the list has something new in most cases.
    if (outcome.kind !== "refused") void refreshBook();
    return outcome;
  }, [refreshBook]);
  const submitOrder = useCallback((order: OrderRequest) => report(desk.submit(order)), [desk, report]);
  const retryAttempt = useCallback((attempt: PendingAttempt) => report(desk.retry(attempt)), [desk, report]);
  const dismissAttempt = useCallback((attempt: PendingAttempt) => desk.dismiss(attempt), [desk]);

  const value: Trading = {
    client,
    safety,
    account: priced,
    getQuote,
    priceOf,
    orders: orders.resource,
    orderPage: ORDER_PAGE,
    approvals: approvals.resource,
    schedules: schedules.resource,
    calendar: calendar.resource,
    refreshing: safety.refreshing || account.refreshing || orders.refreshing,
    refreshBook,
    submitOrder,
    retryAttempt,
    dismissAttempt,
    attempts,
    lastSettled,
  };
  return <TradingContext.Provider value={value}>{children}</TradingContext.Provider>;
}
