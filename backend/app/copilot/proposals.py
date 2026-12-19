"""HMAC-authenticated, single-use WorkflowPatchProposal lifecycle store (Phase 1)."""

from __future__ import annotations

import hashlib
import hmac
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from typing import Literal

from pydantic import BaseModel, ConfigDict

from app.domain.errors import WorkflowRevisionConflictError, WorkflowValidationError
from app.workflow.models import WorkflowGraph
from app.workflow.patch_ops import WorkflowGraphDiff, WorkflowPatchOp

PROPOSAL_TTL = timedelta(minutes=15)


class ProposalRecord(BaseModel):
    """Server-owned immutable workflow edit or delete proposal bound to a specific base hash."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    proposal_id: str
    kind: Literal["workflow_patch", "workflow_create", "workflow_delete"]
    workflow_id: str
    base_canvas_hash: str
    base_saved_revision: int | None = None
    candidate_graph: WorkflowGraph | None = None
    candidate_hash: str = ""
    diff: WorkflowGraphDiff | None = None
    operations: list[WorkflowPatchOp] = []
    created_at_utc: datetime
    expires_at_utc: datetime
    status: Literal["pending", "consumed", "discarded", "expired"] = "pending"
    signature: str


class WorkflowPatchProposalStore:
    """In-memory HMAC-signed proposal registry preventing tampered, stale, or replayed applies."""

    def __init__(self, *, secret_key: bytes | None = None, max_entries: int = 256) -> None:
        self._secret = secret_key or secrets.token_bytes(32)
        self._max_entries = max(16, max_entries)
        self._records: dict[str, ProposalRecord] = {}

    def _sign(
        self,
        *,
        proposal_id: str,
        kind: str,
        workflow_id: str,
        base_canvas_hash: str,
        candidate_hash: str,
        expires_iso: str,
    ) -> str:
        msg = "|".join(
            [proposal_id, kind, workflow_id, base_canvas_hash, candidate_hash, expires_iso]
        ).encode("utf-8")
        return hmac.new(self._secret, msg, hashlib.sha256).hexdigest()

    def _evict_if_needed(self) -> None:
        if len(self._records) <= self._max_entries:
            return
        oldest = sorted(self._records.values(), key=lambda r: r.created_at_utc)
        for rec in oldest[: len(self._records) - self._max_entries]:
            self._records.pop(rec.proposal_id, None)

    def create(
        self,
        *,
        kind: Literal["workflow_patch", "workflow_create", "workflow_delete"],
        workflow_id: str,
        base_canvas_hash: str,
        base_saved_revision: int | None = None,
        candidate_graph: WorkflowGraph | None = None,
        candidate_hash: str = "",
        diff: WorkflowGraphDiff | None = None,
        operations: list[WorkflowPatchOp] | None = None,
        now_utc: datetime | None = None,
    ) -> ProposalRecord:
        now = now_utc or datetime.now(UTC)
        expires = now + PROPOSAL_TTL
        pid = f"prop-{uuid.uuid4().hex[:16]}"
        sig = self._sign(
            proposal_id=pid,
            kind=kind,
            workflow_id=workflow_id,
            base_canvas_hash=base_canvas_hash,
            candidate_hash=candidate_hash,
            expires_iso=expires.isoformat(),
        )
        record = ProposalRecord(
            proposal_id=pid,
            kind=kind,
            workflow_id=workflow_id,
            base_canvas_hash=base_canvas_hash,
            base_saved_revision=base_saved_revision,
            candidate_graph=candidate_graph,
            candidate_hash=candidate_hash,
            diff=diff,
            operations=list(operations or []),
            created_at_utc=now,
            expires_at_utc=expires,
            status="pending",
            signature=sig,
        )
        self._records[pid] = record
        self._evict_if_needed()
        return record

    def get(self, proposal_id: str) -> ProposalRecord | None:
        return self._records.get(proposal_id)

    def is_active(
        self,
        proposal_id: str,
        *,
        now_utc: datetime | None = None,
    ) -> bool:
        """Return True iff `proposal_id` is still pending and within its TTL."""
        rec = self._records.get(proposal_id)
        if rec is None or rec.status != "pending":
            return False
        now = now_utc or datetime.now(UTC)
        return now <= rec.expires_at_utc

    def consume(
        self,
        *,
        proposal_id: str,
        signature: str,
        current_canvas_hash: str | None = None,
        now_utc: datetime | None = None,
    ) -> ProposalRecord:
        """Atomically validate HMAC signature, TTL, canvas hash freshness, and single-use status."""
        rec = self._records.get(proposal_id)
        if rec is None:
            raise WorkflowValidationError(["Proposal not found or already expired."])
        if rec.status != "pending":
            raise WorkflowValidationError([f"Proposal {proposal_id!r} is already {rec.status}."])

        expected_sig = self._sign(
            proposal_id=rec.proposal_id,
            kind=rec.kind,
            workflow_id=rec.workflow_id,
            base_canvas_hash=rec.base_canvas_hash,
            candidate_hash=rec.candidate_hash,
            expires_iso=rec.expires_at_utc.isoformat(),
        )
        if not hmac.compare_digest(expected_sig, signature):
            raise WorkflowValidationError(["Proposal signature verification failed."])

        now = now_utc or datetime.now(UTC)
        if now > rec.expires_at_utc:
            self._records[proposal_id] = rec.model_copy(update={"status": "expired"})
            raise WorkflowValidationError(["Proposal has expired. Ask Copilot to regenerate it."])

        if (
            rec.kind == "workflow_patch"
            and current_canvas_hash is not None
            and rec.base_canvas_hash
            and current_canvas_hash != rec.base_canvas_hash
        ):
            raise WorkflowRevisionConflictError(
                "The canvas changed after this proposal was generated. Re-preview against the current graph."
            )

        consumed = rec.model_copy(update={"status": "consumed"})
        self._records[proposal_id] = consumed
        return consumed

    def discard(self, proposal_id: str) -> bool:
        rec = self._records.get(proposal_id)
        if rec is None:
            return False
        if rec.status == "pending":
            self._records[proposal_id] = rec.model_copy(update={"status": "discarded"})
        return True
