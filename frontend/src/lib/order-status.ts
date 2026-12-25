import { ApiRequestError } from "@/lib/api";
import type { OrderIntentRequest, OrderRecord } from "@/lib/schemas";

/** The broker may or may not hold this order, so a retry must reuse the same idempotency key. */
export function isUnresolvedOrderStatus(status: string): boolean {
  return status === "unknown_submit" || status === "pending_submit";
}

const REJECTION_CODES = new Set(["risk_rejected", "kill_switch_active", "broker_rejected"]);

/** True only when the ExecutionEngine refused the order. Any other failure says nothing about an earlier attempt. */
export function isDefiniteRejection(error: unknown): boolean {
  return error instanceof ApiRequestError && REJECTION_CODES.has(error.code);
}

/**
 * Reason codes when `record` is not a live or filled order, else null. Replaying a finished order
 * returns the stored record with a success status code, so the status code alone proves nothing.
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

export function unconfirmedOrderMessage(ko: boolean): string {
  return ko
    ? "증권사 접수 여부를 아직 확인하지 못했어요. 체결 동기화로 먼저 확인하세요."
    : "The broker has not confirmed this order yet. Sync fills first.";
}

// Module scope, so closing a drawer or switching tabs cannot lose an order that may already be placed.
const unresolvedIntents = new Map<string, OrderIntentRequest>();

/** Returns the intent already sent for this logical order while its outcome is unknown, else `fresh`. */
export function reuseUnresolvedIntent(orderSignature: string, fresh: OrderIntentRequest): OrderIntentRequest {
  const intent = unresolvedIntents.get(orderSignature) ?? fresh;
  unresolvedIntents.set(orderSignature, intent);
  return intent;
}

/** Call once the outcome is known. The next submit is then a new order. */
export function settleIntent(orderSignature: string): void {
  unresolvedIntents.delete(orderSignature);
}
