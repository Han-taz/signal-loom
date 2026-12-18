# Agent Note: Human-in-the-loop pending approval queue for APPROVAL_REQUIRED strategies

Status: implemented

## Problem

Previously, strategies configured with `ExecutionPolicy.APPROVAL_REQUIRED` emitted intents and sent a Mattermost notification without persisting the proposed `OrderIntent` or giving operators a way to approve or reject it. Users had to manually re-enter the order in the dashboard form, which was error-prone and broke audit traceability back to the originating workflow run.

## Decision

1. **Persistent `pending_approvals` queue (`backend/app/domain/models.py`, `backend/app/db/store.py`):**
   - Persist each proposed `OrderIntent` as a `PendingApproval` record (`PENDING` -> `APPROVED` | `REJECTED` | `EXPIRED`) keyed by `approval_id = compute_idempotency_key(intent)[:24]` with a bounded 30-minute UTC expiry (`expires_at_utc`).
   - Use conditional atomic SQL updates (`WHERE approval_id = ? AND status = 'pending'`) to prevent duplicate approvals under concurrent clicks.
2. **Mandatory re-evaluation through `ExecutionEngine` (`backend/app/engine/execution.py`):**
   - `ExecutionEngine.approve_pending_order()` rejects expired or already-decided approvals fail-closed and submits approved intents strictly through `ExecutionEngine.process_intent()` so current Kill Switch state, fresh account balances, `RiskManager` caps, and order idempotency are always enforced at execution time (`B.1`).
   - `ExecutionEngine.reject_pending_order()` marks the approval `REJECTED` and emits an audit alert without touching the broker.
3. **REST API & Dashboard one-click approval card (`backend/app/api/routes.py`, `frontend/src/components/PendingApprovalsPanel.tsx`):**
   - Expose `GET /api/v1/approvals`, `POST /api/v1/approvals/{approval_id}/approve`, and `POST /api/v1/approvals/{approval_id}/reject`.
   - Render a prominent `승인 대기 중인 주문` panel on the Home dashboard whenever pending approvals exist, displaying symbol, side, quantity, estimated notional, rationale, expiry countdown, and `승인하고 주문하기` (disabled when Kill Switch is active or status is unverified) / `건너뛰기` buttons.

## Alternatives considered

- **Pre-approving risk at signal generation time and bypassing `RiskManager` when the user clicks Approve:** Rejected because account equity, positions, market hours, or Kill Switch state may change between signal emission and operator approval. Re-running `ExecutionEngine.process_intent()` at approval time guarantees fail-closed safety.
- **No expiry TTL on pending approvals:** Rejected because approving a stale morning signal hours later at a materially different price can execute unintended exposure. A 30-minute default TTL bounds staleness cleanly.
- **Interactive Mattermost webhook callbacks as the primary approval path:** Deferred because Mattermost interactive buttons require an inbound callback server and signed token verification; the authenticated Tailscale-only web dashboard provides immediate, safe one-click approval with full live balance and Kill Switch context, while Mattermost continues to alert operators immediately.

## Consequences

- **Bought:** Complete semi-automated (`APPROVAL_REQUIRED`) workflow loop from scheduled signal detection to one-click audited execution with zero bypass of `RiskManager` or Kill Switch.
- **Cost:** Operators must approve within the 30-minute expiry window; expired proposals remain visible in history as `expired` and require a fresh strategy run to re-propose.
