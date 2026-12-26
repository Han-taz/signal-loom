"""Agent tools for watches. They tell the user something; none of them can order."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.copilot.tool_spec import ToolDefinition
from app.copilot.turn import ActionTool, PreparedAction
from app.watch.models import MAX_ACTIVE_WATCHES, PriceCondition, Watch, WatchCreate
from app.watch.service import WatchService, describe_condition_ko


class _DeleteWatch(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    watch_id: str = Field(min_length=1, max_length=64)


LIST_WATCHES = ToolDefinition(
    name="list_watches",
    label_ko="감시 목록 조회",
    label_en="List Watches",
    description="List the user's watches (price or time alerts) with their state.",
    parameters={"type": "object", "properties": {}},
)
_CREATE = ToolDefinition(
    name="create_watch",
    label_ko="감시 만들기",
    label_en="Create Watch",
    description=(
        "Notify the user when a price is reached or at a time of day. Never places an order. "
        "A price is a decimal string in the stock's own currency. Use only a level or time the "
        "user asked for."
    ),
    parameters=WatchCreate.model_json_schema(),
)
_DELETE = ToolDefinition(
    name="delete_watch",
    label_ko="감시 지우기",
    label_en="Delete Watch",
    description="Delete one watch by its watch_id from list_watches.",
    parameters=_DeleteWatch.model_json_schema(),
)


def _first_error(exc: ValidationError) -> ValueError:
    error = exc.errors()[0]
    return ValueError(f"{'.'.join(str(part) for part in error['loc'])}: {error['msg']}")


def _summary(request: WatchCreate | Watch) -> str:
    text = describe_condition_ko(request.condition)
    return f"{text} · 메모: {request.note}" if request.note else text


def build_watch_tools(service: WatchService) -> tuple[ActionTool, ActionTool]:
    async def prepare_create(arguments: dict[str, Any]) -> PreparedAction:
        try:
            request = WatchCreate.model_validate(arguments)
        except ValidationError as exc:
            raise _first_error(exc) from exc
        if len(await service.store.list_active()) >= MAX_ACTIVE_WATCHES:
            raise ValueError(f"There are already {MAX_ACTIVE_WATCHES} active watches.")
        if isinstance(request.condition, PriceCondition):
            # "17만원 되면" says no direction, and the wrong one would fire at the next check.
            price = await service.price_if_met(request.condition)
            if price is not None:
                raise ValueError(
                    f"The price is {price} now, so this already holds. Call create_watch again with operator "
                    f"{'lte' if request.condition.operator == 'gte' else 'gte'}, unless the user named the "
                    "other direction."
                )
        text = _summary(request)
        return PreparedAction("create_watch", request, f"감시 추가: {text}", f"Add watch: {text}")

    async def run_create(action: PreparedAction) -> str | None:
        assert isinstance(action.arguments, WatchCreate)
        return (await service.create(action.arguments, created_by="agent")).watch_id

    async def prepare_delete(arguments: dict[str, Any]) -> PreparedAction:
        try:
            request = _DeleteWatch.model_validate(arguments)
        except ValidationError as exc:
            raise _first_error(exc) from exc
        watch = await service.store.get(request.watch_id)
        if watch is None:
            raise ValueError(f"There is no watch {request.watch_id!r}.")
        text = _summary(watch)
        return PreparedAction("delete_watch", request, f"감시 삭제: {text}", f"Delete watch: {text}")

    async def run_delete(action: PreparedAction) -> str | None:
        assert isinstance(action.arguments, _DeleteWatch)
        if not await service.store.delete(action.arguments.watch_id):
            raise ValueError("The watch was already deleted.")
        return action.arguments.watch_id

    return (
        ActionTool(_CREATE, prepare_create, run_create),
        ActionTool(_DELETE, prepare_delete, run_delete),
    )


async def list_watches_payload(service: WatchService) -> list[dict[str, Any]]:
    return [watch.model_dump(mode="json") for watch in await service.store.list_all()]
