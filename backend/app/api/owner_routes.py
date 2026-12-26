"""What the owner must know about shares, stops and trades from outside the app (B.1)."""

from __future__ import annotations

import contextlib
from datetime import UTC, datetime
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field

from app.api.routes import AppContainer, get_container, list_schedules
from app.copilot.share_answers import ShareReport, StockShares, StrategyShares
from app.domain.errors import BrokerError
from app.domain.models import Symbol
from app.notifications.wording import OUTSIDE_TRADING_KO, OUTSIDE_UNKNOWN_KO
from app.scheduler.models import OutsideTrading, ShareProtection
from app.workflow.requirements import has_stop

router = APIRouter(prefix="/api/v1")


class OwnerNotice(BaseModel):
    """A stored warning. `no_channel`: nothing but this app can show it."""

    model_config = ConfigDict(extra="forbid")

    notice_id: int
    kind: str
    severity: str
    title: str
    message: str
    details: dict[str, str]
    occurred_at_utc: datetime
    delivery: Literal["delivered", "pending", "dead_letter", "no_channel"]
    seen: bool


class ChangedStrategy(BaseModel):
    """A strategy that the upgrade limited to the shares it bought."""

    model_config = ConfigDict(extra="forbid")

    workflow_id: str
    name: str


class OwnerNoticesResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    notices: list[OwnerNotice]
    changed_strategies: list[ChangedStrategy]
    # Every holding of a strategy that its stops protect only in part or not at all.
    not_protected: list[ShareProtection]
    # Markets whose order list the broker has not given for ten minutes or more, and since when.
    order_lists_down: dict[Literal["kr", "us"], datetime]


class NoticesSeenRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    notice_ids: list[int] = Field(min_length=1, max_length=500)


class OutsideTradingResponse(BaseModel):
    """`checked` is false when the broker's list could not be read. Starting then needs the same
    confirmation."""

    model_config = ConfigDict(extra="forbid")

    checked: bool
    stocks: list[OutsideTrading]
    message_ko: str


class OwnSharesRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    symbol: Symbol
    shares: Decimal = Field(ge=0, multiple_of=1)
    # The `state` of the holding that the owner looked at.
    state: str = Field(min_length=1, max_length=200)


@router.get("/owner-notices", response_model=OwnerNoticesResponse)
async def list_owner_notices(
    limit: int = 100,
    container: AppContainer = Depends(get_container),  # noqa: B008
) -> OwnerNoticesResponse:
    alerts = await container.store.list_alerts(limit=max(1, min(limit, 500)))
    changed = await container.store.list_own_shares_upgrades()
    statuses = await container.scheduler.ownership.records.statuses()
    return OwnerNoticesResponse(
        notices=[
            OwnerNotice.model_validate({
                "notice_id": alert["id"],
                "delivery": alert["status"],
                "seen": alert["seen_at_utc"] is not None,
                **{key: alert[key] for key in ("kind", "severity", "title", "message", "details", "occurred_at_utc")},
            })
            for alert in alerts
        ],
        changed_strategies=[ChangedStrategy(workflow_id=k, name=name) for k, name in changed.items()],
        not_protected=[ShareProtection.of(status) for status in statuses if status.reason],
        order_lists_down=await container.scheduler.ownership.lists_down(datetime.now(UTC)),
    )  # fmt: skip


@router.post("/owner-notices/seen", response_model=OwnerNoticesResponse)
async def mark_owner_notices_seen(
    body: NoticesSeenRequest,
    container: AppContainer = Depends(get_container),  # noqa: B008
) -> OwnerNoticesResponse:
    """Call when the notices were on the screen, not when they were fetched."""
    await container.store.mark_alerts_seen(body.notice_ids)
    await container.scheduler.settle_own_shares_notice()
    return await list_owner_notices(container=container)


@router.get("/workflows/{workflow_id}/outside-trading", response_model=OutsideTradingResponse)
async def get_outside_trading(
    workflow_id: str,
    container: AppContainer = Depends(get_container),  # noqa: B008
) -> OutsideTradingResponse:
    """Whether somebody else traded the strategy's stocks in the last 30 days."""
    graph = await container.scheduler.graph_of(workflow_id)
    if graph is None:
        raise KeyError(f"Workflow not found: {workflow_id!r}")
    stocks = await container.scheduler.ownership.outside_trading(graph, datetime.now(UTC))
    message = OUTSIDE_UNKNOWN_KO if stocks is None else OUTSIDE_TRADING_KO if stocks else ""
    return OutsideTradingResponse(
        checked=stocks is not None,
        stocks=[OutsideTrading.of(stock) for stock in stocks or ()],
        message_ko=message,
    )


@router.post("/workflows/{workflow_id}/own-shares", response_model=list[ShareProtection])
async def state_own_shares(
    workflow_id: str,
    body: OwnSharesRequest,
    container: AppContainer = Depends(get_container),  # noqa: B008
) -> list[ShareProtection]:
    """The owner says how many shares the strategy has, after a sale outside the app or a split."""
    if await container.store.get_workflow_json(workflow_id) is None:
        raise KeyError(f"Workflow not found: {workflow_id!r}")
    statuses = await container.scheduler.state_own_shares(
        workflow_id, body.symbol, body.shares, seen=body.state
    )
    return [ShareProtection.of(status) for status in statuses]


async def strategy_share_report(container: AppContainer) -> ShareReport:
    """What the AI pane answers from when it is asked about guarded shares and missing sales."""
    schedules = await list_schedules(container=container)
    graphs = {s.workflow_id: await container.scheduler.graph_of(s.workflow_id) for s in schedules}
    held: dict[str, Decimal] | None = None
    with contextlib.suppress(BrokerError):
        account = await container.broker.get_account_snapshot()
        held = {p.symbol.canonical: p.quantity for p in account.positions if p.quantity > 0}
    return ShareReport(
        halted=(await container.store.get_kill_switch()).active,
        held=held,
        strategies=tuple(
            StrategyShares(
                workflow_id=s.workflow_id,
                name=s.name,
                enabled=s.enabled and graph is not None,
                policy=s.effective_execution_policy or s.execution_policy,
                has_stop=graph is not None and has_stop(graph),
                stocks=tuple(
                    StockShares(symbol=h.symbol, bought=h.bought, guarded=h.guarded, reason=h.reason)
                    for h in s.holdings
                ),
                whole_positions=s.whole_positions,
                notices=s.notices,
                last_run_at_utc=s.last_run_at_utc,
                last_status=s.last_status,
                refused=s.last_error is not None and s.last_status == "completed",
            )
            for s in schedules
            for graph in [graphs[s.workflow_id]]
        ),
    )
