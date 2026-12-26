"""FastAPI routes for SignalLoom A2UI v1.0 Copilot turns, streamed progress, and scoped actions."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from collections.abc import AsyncIterator

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response, StreamingResponse

from app.copilot.glossary import GlossaryResponse, glossary_for_people
from app.copilot.service import (
    CopilotActionRequest,
    CopilotActionResponse,
    CopilotCapabilitiesResponse,
    CopilotService,
    CopilotThreadDetail,
    CopilotThreadSummary,
    CopilotTurnRequest,
    CopilotTurnResponse,
)
from app.copilot.turn import TurnStep

logger = logging.getLogger(__name__)

copilot_router = APIRouter(prefix="/api/v1/copilot", tags=["a2ui-copilot"])


def _get_service(request: Request) -> CopilotService:
    svc: CopilotService | None = getattr(request.app.state, "copilot_service", None)
    if svc is None:
        raise RuntimeError("CopilotService is not initialized.")
    return svc


async def _wait_for_disconnect(request: Request) -> None:
    while (await request.receive())["type"] != "http.disconnect":
        pass


async def _run_turn_while_connected(
    request: Request, body: CopilotTurnRequest
) -> CopilotTurnResponse | None:
    """Run one turn, or cancel its model calls and return None once the client disconnects."""
    turn = asyncio.create_task(_get_service(request).handle_turn(body))
    gone = asyncio.create_task(_wait_for_disconnect(request))
    try:
        await asyncio.wait({turn, gone}, return_when=asyncio.FIRST_COMPLETED)
        return await turn if turn.done() else None
    finally:
        for task in (turn, gone):
            if not task.done():
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task


def _client_closed_request() -> Response:
    return Response(status_code=499)


@copilot_router.post("/turn", response_model=CopilotTurnResponse)
async def copilot_turn(
    body: CopilotTurnRequest, request: Request
) -> CopilotTurnResponse | Response:
    result = await _run_turn_while_connected(request, body)
    return result if result is not None else _client_closed_request()


def _line(record: dict[str, object]) -> str:
    return json.dumps(record, ensure_ascii=False) + "\n"


async def _stream_turn(request: Request, body: CopilotTurnRequest) -> AsyncIterator[str]:
    """Yield a record per tool step while the turn runs, then the answer."""
    steps: asyncio.Queue[TurnStep] = asyncio.Queue()
    turn = asyncio.create_task(_get_service(request).handle_turn(body, on_step=steps.put_nowait))
    gone = asyncio.create_task(_wait_for_disconnect(request))
    step = asyncio.create_task(steps.get())
    try:
        while not turn.done() or step.done() or not steps.empty():
            await asyncio.wait({turn, gone, step}, return_when=asyncio.FIRST_COMPLETED)
            if step.done():
                yield _line({"type": "step", **step.result().model_dump(mode="json")})
                step = asyncio.create_task(steps.get())
            elif gone.done():
                return
            await asyncio.sleep(0)
        try:
            result = await turn
        except Exception:
            # The status line is already sent, so the failure has to be a record.
            logger.exception("Chat turn failed")
            message = "The turn failed. See the server log."
            yield _line({"type": "error", "code": "turn_failed", "message": message})
            return
        answer = result.model_dump(mode="json")
        meta = ("turn_id", "thread_id", "intent", "reply_text")
        yield _line({"type": "meta", **{key: answer[key] for key in meta}})
        for env in result.surfaces:
            yield env.model_dump_json(exclude_none=True) + "\n"
        yield _line({"type": "done", **answer})
    finally:
        for task in (turn, gone, step):
            if not task.done():
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task


@copilot_router.post("/stream")
async def copilot_stream(body: CopilotTurnRequest, request: Request) -> StreamingResponse:
    """Stream one turn as JSON lines. The last record is `done` or `error`."""
    return StreamingResponse(_stream_turn(request, body), media_type="application/x-ndjson")


@copilot_router.post("/action", response_model=CopilotActionResponse)
async def copilot_action(body: CopilotActionRequest, request: Request) -> CopilotActionResponse:
    svc = _get_service(request)
    return await svc.handle_action(body)


@copilot_router.get("/capabilities", response_model=CopilotCapabilitiesResponse)
async def get_copilot_capabilities(request: Request) -> CopilotCapabilitiesResponse:
    svc = _get_service(request)
    return svc.get_capabilities()


@copilot_router.get("/glossary", response_model=GlossaryResponse)
async def get_glossary() -> GlossaryResponse:
    """The words that the chat understands, as people type them."""
    return glossary_for_people()


@copilot_router.get("/threads", response_model=list[CopilotThreadSummary])
async def list_copilot_threads(request: Request, limit: int = 30) -> list[CopilotThreadSummary]:
    svc = _get_service(request)
    return await svc.list_threads(limit=limit)


@copilot_router.get("/threads/{thread_id}", response_model=CopilotThreadDetail)
async def get_copilot_thread(thread_id: str, request: Request) -> CopilotThreadDetail:
    svc = _get_service(request)
    detail = await svc.get_thread(thread_id)
    if detail is None:
        raise HTTPException(status_code=404, detail=f"Copilot thread {thread_id!r} not found.")
    return detail


@copilot_router.delete("/threads/{thread_id}")
async def delete_copilot_thread(thread_id: str, request: Request) -> dict[str, object]:
    svc = _get_service(request)
    deleted = await svc.delete_thread(thread_id)
    if not deleted:
        raise HTTPException(status_code=404, detail=f"Copilot thread {thread_id!r} not found.")
    return {"deleted": True, "thread_id": thread_id}
