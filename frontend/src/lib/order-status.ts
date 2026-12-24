/** The broker may or may not hold this order, so a retry must reuse the same idempotency key. */
export function isUnresolvedOrderStatus(status: string): boolean {
  return status === "unknown_submit" || status === "pending_submit";
}
