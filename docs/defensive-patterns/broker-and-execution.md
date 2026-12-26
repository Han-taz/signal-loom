# Broker and Execution Defensive Patterns

High-severity checks for `backend/app/brokers/` and `backend/app/engine/`.

## Protect KIS OAuth token issuance against daily ban limits

- **Defect prevented:** Re-issuing tokens on every process restart or concurrent worker startup triggers KIS's daily token issuance limit and locks out the bot for the day.
- **Review check:**
  - Tokens are persisted to storage with `expires_at` (UTC) and loaded before requesting a new token.
  - Token refresh acquires an async lock (and file/DB lock across processes) so concurrent requests cannot trigger parallel token calls.
  - Refresh runs only when within the renewal buffer (e.g., < 1 hour left) or on explicit `EGW00123` token-expired response.

## Enforce strict Paper / Live isolation

- **Defect prevented:** Accidentally routing a development or test order to a real-money KIS account.
- **Review check:**
  - `KISAdapter` selects base URL, credentials, and `tr_id` table solely from `TradingMode`.
  - `TradingMode.LIVE` raises at startup unless `LIVE_TRADING_ENABLED=true` is explicitly set.
  - Paper and live token caches use separate keys/rows so a paper token is never sent to `openapi:9443` or vice versa.

## Enforce Rate Limiting inside the adapter, not callers

- **Defect prevented:** Burst queries during multi-symbol scans or rebalance waves fail with KIS `EGW00201` (Paper 2 TPS / Live 20 TPS limit).
- **Review check:**
  - Every KIS REST call acquires a token from an async Token-Bucket limiter sized below the official cap (e.g., Paper <= 1.8 TPS, Live <= 18 TPS).
  - `EGW00201` triggers bounded exponential backoff retry for idempotent reads; order submissions never blindly retry without checking existing broker order status first.

## Prevent duplicate orders on timeout or retry

- **Defect prevented:** A network timeout after KIS accepted an order causes a retry to double the position.
- **Review check:**
  - `ExecutionEngine` persists `OrderRecord(status=PENDING_SUBMIT, idempotency_key=...)` **before** invoking `BrokerAdapter.submit_order`.
  - On transport timeout, order status transitions to `UNKNOWN_SUBMIT` and triggers broker open-order reconciliation before allowing any retry.
  - Code never treats a failed, partial, or single empty broker answer as proof that an order was not placed. For a purchase only an operator statement with a reason closes it, and for a sale two complete lists that the account does not contradict ([order state machine](../subsystems/risk-and-execution.md#order-state-machine)).
  - Replaying an existing `idempotency_key` returns the existing record without hitting the broker.

## Reconcile KR/US exchange codes, tick sizes, and lot rules

- **Defect prevented:** Rejected orders from sending `NAS` instead of `NASD` on US order endpoints, fractional shares where unsupported, or invalid KRX price ticks.
- **Review check:**
  - US quote endpoints map `NASDAQ -> NAS`, `NYSE -> NYS`, `AMEX -> AMS`.
  - US order/balance endpoints map `NASDAQ -> NASD`, `NYSE -> NYSE`, `AMEX -> AMEX`.
  - Quantity and limit price pass market-specific precision validation before submission.

## Check Kill Switch immediately before broker submission

- **Defect prevented:** A slow AI node finishes minutes after the user pressed Kill Switch and still submits a live order.
- **Review check:** `ExecutionEngine` re-reads persisted Kill Switch state right before calling `BrokerAdapter.submit_order`, not only when the workflow starts.
