import type { OrderRecord } from "@/lib/schemas";

/** The broker may or may not hold this order, so a retry must reuse the same idempotency key. */
export function isUnresolvedOrderStatus(status: string): boolean {
  return status === "unknown_submit" || status === "pending_submit";
}

/** True when only the operator can say what happened: unconfirmed, and no broker number to look up. */
export function needsOperator(order: Pick<OrderRecord, "status" | "broker_order_id">): boolean {
  return order.status === "unknown_submit" && order.broker_order_id === null;
}

/**
 * Reason code when the order is over without being a plain fill, else null. Replaying a finished
 * order returns the stored record with a success status code, so the code alone proves nothing.
 */
export function endedOrderReason(record: Pick<OrderRecord, "status" | "filled_qty" | "rejection_reason">): string | null {
  if (record.status === "rejected") return record.rejection_reason ?? "order_previously_rejected";
  if (record.status === "cancelled") {
    return /[1-9]/.test(record.filled_qty)
      ? `order_partly_filled_then_cancelled:${record.filled_qty}`
      : "order_previously_cancelled";
  }
  return null;
}

export function canCancel(order: OrderRecord): boolean {
  return (order.status === "submitted" || order.status === "partially_filled") && order.broker_order_id !== null;
}

/** Planned, by hand, and to finish a sale (`engine/execution.py`). */
const STRATEGY_RUN = /^s[cfr]-/;

export type SaleReason = "stop_loss" | "trailing_stop" | "take_profit" | "rule";

/**
 * Why a strategy sells, or null for any other order. The server reads the same words
 * (`workflow/exit_signal.py`) to decide what may still sell after a person cancelled this one.
 */
export function strategySaleReason(order: Pick<OrderRecord, "side" | "run_id" | "rationale">): SaleReason | null {
  if (order.side !== "sell" || !STRATEGY_RUN.test(order.run_id)) return null;
  return (["stop_loss", "trailing_stop", "take_profit"] as const).find((trigger) => order.rationale.includes(`position_guard ${trigger} triggered`)) ?? "rule";
}

/** Why the order was sent. A strategy stores internal English words, a person their own. */
export function orderReason(order: Pick<OrderRecord, "side" | "run_id" | "rationale">, ko: boolean): string {
  if (!STRATEGY_RUN.test(order.run_id)) return order.rationale;
  if (order.side === "buy") return ko ? "사는 조건이 맞음" : "The strategy's buying rule was met.";
  switch (strategySaleReason(order)) {
    case "stop_loss": return ko ? "손절에 닿음" : "The stop-loss was reached.";
    case "trailing_stop": return ko ? "추적 손절에 닿음" : "The trailing stop was reached.";
    case "take_profit": return ko ? "익절에 닿음" : "The take-profit was reached.";
    default: return ko ? "파는 조건이 맞음" : "The strategy's selling rule was met.";
  }
}
