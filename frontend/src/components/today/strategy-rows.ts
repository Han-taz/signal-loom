import type { MarketCalendar } from "@/lib/market-calendar";
import { isUnresolvedOrderStatus } from "@/lib/order-status";
import { formatOutcomeLabel } from "@/lib/plain-receipt";
import type { DecisionOutcome, DecisionReceiptView, ReasonCode } from "@/lib/receipt-schemas";
import { SymbolSchema, type OrderRecord, type SymbolId } from "@/lib/schemas";
import { isKoreanSymbol, parseSymbolKey, symbolKey } from "@/lib/symbols";
import type { StrategySchedule, WorkflowGraph } from "@/lib/workflow-schemas";

/** Every symbol a strategy reads or trades, each once. */
export function graphSymbols(graph: WorkflowGraph): SymbolId[] {
  const found = new Map<string, SymbolId>();
  for (const { type, config } of graph.nodes) {
    const symbols = type === "ohlcv_data" ? [SymbolSchema.safeParse(config.symbol).data]
      : type === "universe_rank" && Array.isArray(config.symbols) ? config.symbols.map((symbol) => SymbolSchema.safeParse(symbol).data)
      : type === "rebalance_allocator" ? Object.keys(config.target_weights ?? {}).map(parseSymbolKey) : [];
    for (const symbol of symbols) if (symbol) found.set(symbolKey(symbol), symbol);
  }
  return [...found.values()];
}

export type NextRun =
  | { kind: "paused" }
  | { kind: "at"; at: Date }
  /** Due after today's close, and the server only knows the current session. */
  | { kind: "next_session" }
  /** Runs only in market hours, and the market calendar could not be read. */
  | { kind: "unknown" };

/** When the server runs this next. It waits for the interval and, if asked to, for a session. */
export function nextRun(schedule: StrategySchedule, symbols: readonly SymbolId[], calendar: MarketCalendar | null, now: Date): NextRun {
  if (!schedule.enabled) return { kind: "paused" };
  const last = schedule.last_run_at_utc ? Date.parse(schedule.last_run_at_utc) : null;
  const due = Math.max(now.getTime(), last === null ? 0 : last + schedule.interval_seconds * 1000);
  if (!schedule.market_hours_only || symbols.length === 0) return { kind: "at", at: new Date(due) };
  if (!calendar) return { kind: "unknown" };
  const regions = new Set(symbols.map((symbol) => isKoreanSymbol(symbol) ? "kr" : "us"));
  const starts = calendar.markets.filter(({ market }) => regions.has(market)).flatMap((session) => {
    const opens = Date.parse(session.session_opens_at_utc);
    return due < Date.parse(session.session_closes_at_utc) ? [Math.max(due, opens)] : [];
  });
  return starts.length > 0 ? { kind: "at", at: new Date(Math.min(...starts)) } : { kind: "next_session" };
}

const sameDay = (iso: string, now: Date) => new Date(iso).toDateString() === now.toDateString();

export interface OrdersToday { filled: number; open: number; rejected: number }

export function ordersToday(orders: readonly OrderRecord[], workflowId: string, now: Date): OrdersToday {
  const mine = orders.filter((order) => order.strategy_id === workflowId && sameDay(order.created_at_utc, now));
  const count = (...statuses: OrderRecord["status"][]) => mine.filter(({ status }) => statuses.includes(status)).length;
  return {
    filled: count("filled"),
    open: count("submitted", "partially_filled", "pending_submit", "unknown_submit"),
    rejected: count("rejected"),
  };
}

/** One decision as the owner should read it: the strategy it belongs to and the order's real fate. */
export interface Decision {
  view: DecisionReceiptView;
  scheduleId: string | null;
  /** Set when the receipt says "submitted" or worse, but the order records say otherwise. */
  mismatch: "unconfirmed" | "not_sent" | null;
}

/**
 * The server writes two receipts for one automatic order: the scheduler's "submitted", written
 * before the outcome is known, and the order's own, which has the outcome but no schedule. This
 * keeps the second and gives it the first one's schedule. An order refused before it was recorded
 * leaves only the scheduler's "submitted", which is then wrong. `orders` is null while unknown.
 */
export function joinDecisions(views: readonly DecisionReceiptView[], orders: readonly OrderRecord[] | null): Decision[] {
  const scheduleOf = new Map<string, string>();
  const settledRuns = new Set<string>();
  for (const { receipt } of views) {
    if (!receipt.run_id) continue;
    if (receipt.schedule_id) scheduleOf.set(receipt.run_id, receipt.schedule_id);
    if (receipt.order_idempotency_key) settledRuns.add(receipt.run_id);
  }
  return views.flatMap((view) => {
    const { receipt } = view;
    if (receipt.outcome === "order_submitted" && !receipt.order_idempotency_key && receipt.run_id && settledRuns.has(receipt.run_id)) return [];
    const order = orders?.find(({ idempotency_key, run_id }) => receipt.order_idempotency_key ? idempotency_key === receipt.order_idempotency_key : run_id === receipt.run_id);
    const claimsOrder = receipt.outcome === "order_submitted" && !receipt.order_idempotency_key;
    return [{
      view,
      scheduleId: receipt.schedule_id ?? (receipt.run_id ? scheduleOf.get(receipt.run_id) ?? null : null),
      mismatch: order ? isUnresolvedOrderStatus(order.status) ? "unconfirmed" : null : orders && claimsOrder ? "not_sent" : null,
    }];
  });
}

export interface DecisionSummary {
  decisions: Decision[];
  /** Buy orders the broker has, or null while the orders are unknown. */
  bought: number | null;
  /** Latest answers that were not a trade, with how many strategies gave them, most common first. */
  reasons: { outcome: DecisionOutcome; reason: ReasonCode; strategies: number }[];
}

export function decisionsToday(all: readonly Decision[], orders: readonly OrderRecord[] | null, now: Date): DecisionSummary {
  const decisions = all.filter(({ view }) => sameDay(view.receipt.last_observed_at_utc, now));
  const reasons = new Map<string, DecisionSummary["reasons"][number]>();
  const answered = new Set<string>();
  // Newest first, so only the latest decision of each strategy counts as its answer.
  for (const { view: { receipt }, scheduleId, mismatch } of decisions) {
    if (!scheduleId || answered.has(scheduleId)) continue;
    answered.add(scheduleId);
    if (mismatch || receipt.outcome === "order_submitted" || receipt.outcome === "order_filled") continue;
    const { outcome, primary_reason_code: reason } = receipt;
    // Decisions that read the same are one group.
    const { label } = formatOutcomeLabel(outcome, "ko", reason);
    reasons.set(label, { outcome, reason, strategies: (reasons.get(label)?.strategies ?? 0) + 1 });
  }
  return {
    decisions,
    bought: orders && orders.filter(({ side, status, created_at_utc }) => side === "buy" && sameDay(created_at_utc, now)
      && (status === "submitted" || status === "partially_filled" || status === "filled")).length,
    reasons: [...reasons.values()].sort((a, b) => b.strategies - a.strategies),
  };
}
