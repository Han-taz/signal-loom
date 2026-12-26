"""Watch definitions and the state the scheduler keeps for them (B.2, G.6)."""

from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.domain.models import Symbol

MAX_ACTIVE_WATCHES = 20
DEFAULT_LIFETIME = timedelta(days=30)
MAX_LIFETIME = timedelta(days=90)

WatchStatus = Literal["active", "triggered", "expired"]
# "handed_over" means the notifier took it; the outbox retries a failed delivery on its own.
NoticeState = Literal["none", "pending", "handed_over", "no_channel"]


class _Strict(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class PriceCondition(_Strict):
    """Fires once, when the last price reaches the level during regular market hours."""

    kind: Literal["price"]
    symbol: Symbol
    operator: Literal["gte", "lte"]
    price: Annotated[Decimal, Field(gt=Decimal("0"), max_digits=20, decimal_places=6)]

    def is_met(self, price: Decimal) -> bool:
        return price >= self.price if self.operator == "gte" else price <= self.price


class TimeCondition(_Strict):
    """Fires at a wall-clock time, once or on every day until the watch expires."""

    kind: Literal["time"]
    at: Annotated[str, Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")]
    timezone: Literal["Asia/Seoul", "America/New_York"] = "Asia/Seoul"
    repeat: Literal["once", "daily"] = "once"


WatchCondition = Annotated[PriceCondition | TimeCondition, Field(discriminator="kind")]


class WatchCreate(_Strict):
    """What a person or the agent asks for. Without `expires_in_days` a watch lives 30 days."""

    condition: WatchCondition
    note: Annotated[str, Field(max_length=200)] = ""
    expires_in_days: Annotated[int, Field(ge=1, le=MAX_LIFETIME.days)] = DEFAULT_LIFETIME.days


class WatchUpdate(_Strict):
    """Change a watch that is still active. Omitted fields keep their value."""

    condition: WatchCondition | None = None
    note: Annotated[str, Field(max_length=200)] | None = None
    expires_in_days: Annotated[int, Field(ge=1, le=MAX_LIFETIME.days)] | None = None


class Watch(_Strict):
    watch_id: str
    condition: WatchCondition
    note: str
    status: WatchStatus
    created_by: Literal["user", "agent"]
    created_at_utc: datetime
    expires_at_utc: datetime
    next_due_at_utc: datetime | None = Field(
        description="Next moment a time watch fires; null for a price watch."
    )
    last_checked_at_utc: datetime | None = None
    last_error: str | None = None
    last_triggered_at_utc: datetime | None = None
    last_price: Decimal | None = Field(
        default=None, description="Price seen when a price watch fired."
    )
    notice: NoticeState = "none"


class WatchLimitError(ValueError):
    """The watch would exceed the cap or ask for something impossible."""
