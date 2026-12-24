# Agent Note: A2UI v1.0 Copilot Surface Protocol & Deterministic Expert Workflow CRUD

Status: implemented

## Problem

SignalLoom users needed conversational AI assistance that renders context-aware interactive input/output cards (following `https://a2ui.org/` v1.0) and lets them create, edit, inspect, and delete Expert Mode React Flow workflows by conversation without breaking trading safety invariants (`B.1`, `G.6`, `F.2`, `F.3`) or risking arbitrary code execution, dangling node references, or orphaned active schedules.

## Decision

Adopt a restricted, wire-compatible **A2UI v1.0 profile (`signalloom.v1`)** paired with a **deterministic workflow patch engine** where LLMs emit small typed domain intents and trusted Python code validates graphs and constructs A2UI surfaces:

- **Phase 0 safety foundations (`backend/app/workflow/semantic_validator.py`, `backend/app/db/store.py`, `backend/app/api/routes.py`):**
  - Cross-node semantic validation verifying explicit upstream references (`source_node_id`, `left_node_id`, `right_node_id`, `signal_node_id`, `source_node_ids`, `primary_node_id`) match actual incoming edges, plus rejecting JSON `float` values in financial config keys (`G.6`).
  - Monotonic `workflows.revision` column with compare-and-swap (`expected_revision` returning HTTP `409 Conflict` on stale saves) and full-document SHA-256 hashing (`full_document_hash`).
  - Dependency-guarded `DELETE /api/v1/workflows/{id}` rejecting deletion (`409 Conflict`) when enabled schedules reference the workflow, plus `GET /api/v1/workflows/{id}/dependencies`.
- **Phase 1 deterministic patch algebra & A2UI backend (`backend/app/workflow/patch_ops.py`, `backend/app/copilot/`):**
  - Discriminated `WorkflowPatchOp` union preserving untouched node IDs and coordinates. The operations, their connection rules, and the model tools that emit them are described in [Typed Input Ports and LLM Workflow Editing Tools](2026-12-24-workflow-editor-agent-tools.md).
  - HMAC-signed single-use `WorkflowPatchProposalStore` binding `(proposal_id, kind, workflow_id, base_canvas_hash, candidate_hash, expires_at_utc)` and rejecting tampered, expired, stale, or replayed confirmations.
  - Official A2UI v1.0 envelopes (`createSurface` with `sendDataModel: false`, `updateComponents`, `updateDataModel`, `deleteSurface`), RFC 6901 JSON Pointer validation restricted to `/view/*` and `/form/*`, and endpoints `/api/v1/copilot/turn`, `/api/v1/copilot/stream` (JSONL), and `/api/v1/copilot/action`.
  - Static AST gate in `scripts/verify_invariants.py` forbidding `backend/app/copilot/` from importing `app.brokers`, `app.engine.execution`, or `app.scheduler`.
- **Phase 2 & 3 frontend A2UI renderer & Split Studio (`frontend/src/components/copilot/`, `Workspace.tsx`, `OrderIntentForm.tsx`, `StudioClient.tsx`):**
  - Allow-listed Astryx `A2UISurfaceRenderer` (unknown components ignored safely, stale diff lock, blocked active-schedule delete button, Korean financial diff styling without red/green profit/loss confusion).
  - Global TopNav `AI 도우미` (`Cmd+K`) right-side drawer across all 3 SideNav destinations plus Expert Mode docked Split Studio with an Undo stack and Dashboard `OrderIntentForm` draft fill (never auto-submitting orders).

## Alternatives considered

1. **Let the LLM directly output full `WorkflowGraph` JSON or arbitrary JSX/HTML cards:** Rejected because full-graph regeneration drops untouched Expert nodes/positions and arbitrary UI code violates SignalLoom's zero-arbitrary-execution safety boundary.
2. **Add a 4th dedicated "AI Chat" SideNav page:** Rejected because leaving the Studio canvas breaks spatial context for Expert editing and confuses beginners about where to build strategies.
3. **Allow conversational `AUTO` policy escalation or direct order submission from chat cards:** Rejected under `B.1` and `P.1`; Copilot can only prepare drafts and tighten execution policy.

## Consequences

- `workflows` table gains an idempotently migrated `revision` column; existing databases migrate automatically on `StateStore.open()`.
- Deleting a workflow with enabled schedules now returns `409 Conflict` across both direct UI and conversational paths until referencing schedules are paused or deleted.
- Copilot works across all 9 configured AI providers in `MultiProviderLLMHub` and falls back to an all-or-nothing Korean/English rule parser when no model answers.
