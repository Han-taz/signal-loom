"""FastAPI HTTP routes for system status, Kill Switch, account summary, quotes, and orders."""

from __future__ import annotations

from dataclasses import dataclass

from fastapi import APIRouter, Depends, Request, status
from pydantic import BaseModel, ConfigDict, Field

from app.brokers.base import BrokerAdapter
from app.db.store import StateStore
from app.domain.models import (
    AccountSnapshot,
    Exchange,
    KillSwitchState,
    OrderIntent,
    OrderRecord,
    Quote,
    Symbol,
    TradingMode,
)
from app.engine.execution import ExecutionEngine
from app.notifications.base import AlertEvent, AlertSeverity, Notifier


@dataclass(frozen=True)
class AppContainer:
    """Explicit runtime dependency container attached to FastAPI app state."""

    mode: TradingMode
    store: StateStore
    broker: BrokerAdapter
    execution: ExecutionEngine
    notifier: Notifier


class KillSwitchToggleRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    active: bool
    reason: str = Field(default="", max_length=256)


class SystemStatusResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    trading_mode: TradingMode
    broker: str
    kill_switch: KillSwitchState


def get_container(request: Request) -> AppContainer:
    container: AppContainer = request.app.state.container
    return container


router = APIRouter(prefix="/api/v1")


@router.get("/system/status", response_model=SystemStatusResponse)
async def get_system_status(
    container: AppContainer = Depends(get_container),  # noqa: B008
) -> SystemStatusResponse:
    ks = await container.store.get_kill_switch()
    return SystemStatusResponse(
        trading_mode=container.mode,
        broker=container.broker.name,
        kill_switch=ks,
    )


@router.post("/risk/kill-switch", response_model=KillSwitchState)
async def set_kill_switch(
    body: KillSwitchToggleRequest,
    container: AppContainer = Depends(get_container),  # noqa: B008
) -> KillSwitchState:
    state = await container.store.set_kill_switch(active=body.active, reason=body.reason)
    await container.notifier.send(
        AlertEvent(
            kind="kill_switch_changed",
            severity=AlertSeverity.CRITICAL if state.active else AlertSeverity.WARNING,
            title=f"Global Kill Switch {'ACTIVATED' if state.active else 'DISARMED'}",
            message=state.reason or "Toggled via API.",
            details={"mode": container.mode.value},
            occurred_at_utc=state.updated_at_utc,
        )
    )
    return state


@router.get("/account/summary", response_model=AccountSnapshot)
async def get_account_summary(
    container: AppContainer = Depends(get_container),  # noqa: B008
) -> AccountSnapshot:
    return await container.broker.get_account_snapshot()


@router.get("/quotes/{exchange}/{ticker}", response_model=Quote)
async def get_quote(
    exchange: Exchange,
    ticker: str,
    container: AppContainer = Depends(get_container),  # noqa: B008
) -> Quote:
    symbol = Symbol(exchange=exchange, ticker=ticker)
    return await container.broker.get_quote(symbol)


@router.get("/orders", response_model=list[OrderRecord])
async def list_orders(
    limit: int = 50,
    container: AppContainer = Depends(get_container),  # noqa: B008
) -> list[OrderRecord]:
    bounded = max(1, min(limit, 500))
    return await container.store.list_orders(limit=bounded)


@router.post(
    "/orders/intents",
    response_model=OrderRecord,
    status_code=status.HTTP_201_CREATED,
)
async def submit_order_intent(
    intent: OrderIntent,
    container: AppContainer = Depends(get_container),  # noqa: B008
) -> OrderRecord:
    return await container.execution.process_intent(intent)


@router.post("/orders/{idempotency_key}/cancel", response_model=OrderRecord)
async def cancel_order(
    idempotency_key: str,
    container: AppContainer = Depends(get_container),  # noqa: B008
) -> OrderRecord:
    return await container.execution.request_cancel(idempotency_key)
