"""Typed domain exceptions for trading, risk, and broker boundaries."""

from __future__ import annotations

from collections.abc import Sequence

from pydantic import BaseModel, ConfigDict


class SignalLoomError(Exception):
    """Base domain exception."""

    code: str = "signalloom_error"


class LiveTradingDisabledError(SignalLoomError):
    """Raised when live trading is attempted without explicit dual opt-in."""

    code = "live_trading_disabled"


class KillSwitchActiveError(SignalLoomError):
    """Raised when an order submission is blocked by an active global Kill Switch."""

    code = "kill_switch_active"


class RiskRejectedError(SignalLoomError):
    """Raised when RiskManager rejects an OrderIntent."""

    code = "risk_rejected"

    def __init__(self, reasons: list[str]) -> None:
        self.reasons = reasons
        super().__init__("; ".join(reasons))


class BrokerError(SignalLoomError):
    """Base exception for broker adapter failures."""

    code = "broker_error"


class BrokerAuthError(BrokerError):
    """Raised on authentication or token failure."""

    code = "broker_auth_error"


class BrokerRateLimitError(BrokerError):
    """Raised when upstream broker rate limit persists after bounded retries."""

    code = "broker_rate_limit"


class BrokerRejectedError(BrokerError):
    """Raised when the broker explicitly rejects a request or order."""

    code = "broker_rejected"


class OrderResolutionError(SignalLoomError):
    """Raised when an UNKNOWN_SUBMIT order cannot be resolved as the operator asked."""

    def __init__(self, code: str, message: str, candidates: list[str] | None = None) -> None:
        self.code = code
        self.candidates = candidates
        super().__init__(message)


class BrokerUnavailableError(BrokerError):
    """Raised on transport timeouts, connection errors, or 5xx responses."""

    code = "broker_unavailable"


class WorkflowIssue(BaseModel):
    """One workflow defect, located by patch operation, node, and config field where known."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    op_index: int | None = None
    node_id: str | None = None
    field: str | None = None
    code: str
    message_ko: str
    message_en: str


class WorkflowValidationError(SignalLoomError):
    """Raised when a WorkflowGraph fails structural, DAG, or node-config validation."""

    code = "workflow_validation_error"

    def __init__(
        self,
        reasons: list[str] | None = None,
        *,
        issues: Sequence[WorkflowIssue] = (),
    ) -> None:
        self.issues = tuple(issues)
        self.reasons = reasons if reasons is not None else [i.message_en for i in self.issues]
        super().__init__("; ".join(self.reasons))


class WorkflowRevisionConflictError(SignalLoomError):
    """Raised when a conditional workflow save encounters a stale revision (optimistic concurrency)."""

    code = "workflow_revision_conflict"


class WorkflowDependencyConflictError(SignalLoomError):
    """Raised when deleting a workflow that still has active schedules referencing it."""

    code = "workflow_has_active_schedules"

    def __init__(self, message: str, schedule_ids: list[str]) -> None:
        self.schedule_ids = schedule_ids
        super().__init__(message)
