"""BrokerAdapter protocol and broker registry (G.4, G.7, B.4)."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Protocol, TypeVar, runtime_checkable

from app.domain.models import (
    AccountSnapshot,
    ApprovedOrder,
    BrokerOrderAck,
    BrokerOrderFill,
    Quote,
    Symbol,
    TradingMode,
)
from app.workflow.models import OHLCVBar


@runtime_checkable
class BrokerAdapter(Protocol):
    """Narrow broker-agnostic interface consumed by ExecutionEngine and API routes."""

    @property
    def name(self) -> str: ...

    @property
    def mode(self) -> TradingMode: ...

    async def get_quote(self, symbol: Symbol) -> Quote: ...

    async def get_account_snapshot(self) -> AccountSnapshot: ...

    async def submit_order(self, order: ApprovedOrder) -> BrokerOrderAck: ...

    async def cancel_order(self, symbol: Symbol, broker_order_id: str) -> BrokerOrderAck: ...

    async def close(self) -> None: ...


@runtime_checkable
class HistoricalBarProvider(Protocol):
    """Optional capability for BrokerAdapters that expose historical daily OHLCV bars."""

    async def get_daily_bars(
        self,
        symbol: Symbol,
        *,
        limit: int = 120,
        end_date_utc: datetime | None = None,
    ) -> tuple[OHLCVBar, ...]: ...


@runtime_checkable
class OrderFillProvider(Protocol):
    """Optional capability for BrokerAdapters that expose broker execution/fill status."""

    async def list_order_fills(
        self,
        *,
        start_date_utc: datetime,
        end_date_utc: datetime,
        overseas: bool = False,
        require_complete: bool = False,
    ) -> tuple[BrokerOrderFill, ...]:
        """List broker orders in the range.

        With ``require_complete`` the call raises ``BrokerUnavailableError`` instead of returning
        a list that is truncated or that skipped a row, so absence from the result is meaningful.
        """
        ...


TBroker = TypeVar("TBroker")

BROKER_REGISTRY: dict[str, type[object]] = {}


def register_broker(broker_name: str) -> Callable[[type[TBroker]], type[TBroker]]:
    """Register a BrokerAdapter implementation by canonical lowercase name (B.4)."""
    key = broker_name.strip().lower()

    def decorator(cls: type[TBroker]) -> type[TBroker]:
        if key in BROKER_REGISTRY:
            raise ValueError(f"Duplicate broker registration: {key!r}")
        BROKER_REGISTRY[key] = cls
        return cls

    return decorator
