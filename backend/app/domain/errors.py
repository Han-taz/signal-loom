"""Typed domain exceptions for trading, risk, and broker boundaries."""

from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal
from typing import TYPE_CHECKING

from pydantic import BaseModel, ConfigDict

if TYPE_CHECKING:
    from app.domain.models import BrokerOrderFill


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


class OutsideTradingUnconfirmedError(SignalLoomError):
    """Raised when a strategy would start on a stock that is traded outside the app, unconfirmed."""

    code = "outside_trading_unconfirmed"

    def __init__(self, message_ko: str, stocks: list[dict[str, object]]) -> None:
        self.stocks = stocks
        super().__init__(message_ko)


class PauseBeforeChangeError(SignalLoomError):
    """Raised when a change to a running rule would be a start on a stock that others trade too."""

    code = "pause_before_change"


class OrderResolutionError(SignalLoomError):
    """Raised when the operator's word about an order or a holding cannot be taken."""

    def __init__(self, code: str, message: str, candidates: list[str] | None = None) -> None:
        self.code = code
        self.candidates = candidates
        super().__init__(message)


class BrokerUnavailableError(BrokerError):
    """Raised on transport timeouts, connection errors, or 5xx responses."""

    code = "broker_unavailable"


class OrderListTooLongError(BrokerUnavailableError):
    """Raised when an order list has more pages than one call may read. Ask for fewer days.

    `fills` holds the rows that were read, in the order of the list.
    """

    code = "order_list_too_long"

    def __init__(self, message: str, fills: Sequence[BrokerOrderFill] = ()) -> None:
        super().__init__(message)
        self.fills = tuple(fills)


class PriceHistoryUnavailableError(BrokerUnavailableError):
    """Raised when the live price is known but the daily bars are missing or may be out of date."""

    code = "price_history_unavailable"

    def __init__(self, message: str, *, last_price: Decimal) -> None:
        self.last_price = last_price
        super().__init__(message)


class HistoryNotLoadedError(SignalLoomError):
    """Raised when a range needs more broker requests than one HTTP call may make."""

    code = "history_not_loaded"

    def __init__(self, symbols: Sequence[str], *, requests_needed: int) -> None:
        self.symbols = list(symbols)
        super().__init__(
            f"Loading this price history needs about {requests_needed} broker requests. "
            "Start POST /api/v1/market/history/backfill and retry when it has finished."
        )


class QuantRequestError(SignalLoomError):
    """Raised when an analysis request is well-formed but cannot be run as asked."""

    def __init__(self, code: str, message: str, detail: Sequence[str] = ()) -> None:
        self.code = code
        self.detail = list(detail)
        super().__init__(message)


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
