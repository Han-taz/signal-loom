"""FastAPI routes for SignalLoom A2UI v1.0 Copilot turns, JSONL streaming, and scoped actions."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse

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

copilot_router = APIRouter(prefix="/api/v1/copilot", tags=["a2ui-copilot"])


def _get_service(request: Request) -> CopilotService:
    svc: CopilotService | None = getattr(request.app.state, "copilot_service", None)
    if svc is None:
        raise RuntimeError("CopilotService is not initialized.")
    return svc


@copilot_router.post("/turn", response_model=CopilotTurnResponse)
async def copilot_turn(body: CopilotTurnRequest, request: Request) -> CopilotTurnResponse:
    svc = _get_service(request)
    return await svc.handle_turn(body)


@copilot_router.post("/stream")
async def copilot_stream(body: CopilotTurnRequest, request: Request) -> StreamingResponse:
    """Stream validated A2UI v1.0 JSONL messages (`application/x-ndjson`)."""
    svc = _get_service(request)
    result = await svc.handle_turn(body)

    async def generate() -> AsyncIterator[str]:
        yield (
            json.dumps(
                {
                    "type": "meta",
                    "turn_id": result.turn_id,
                    "thread_id": result.thread_id,
                    "intent": result.intent,
                    "reply_text": result.reply_text,
                    "proposal_id": result.proposal_id,
                    "proposal_signature": result.proposal_signature,
                    "llm_used": result.llm_used,
                },
                ensure_ascii=False,
            )
            + "\n"
        )
        for env in result.surfaces:
            yield env.model_dump_json(exclude_none=True) + "\n"
        yield (
            json.dumps(
                {
                    "type": "done",
                    "turn_id": result.turn_id,
                    "candidate_graph": (
                        result.candidate_graph.model_dump(mode="json")
                        if result.candidate_graph is not None
                        else None
                    ),
                    "diff": (
                        result.diff.model_dump(mode="json")
                        if result.diff is not None
                        else None
                    ),
                    "order_draft": (
                        result.order_draft.model_dump(mode="json")
                        if result.order_draft is not None
                        else None
                    ),
                },
                ensure_ascii=False,
            )
            + "\n"
        )

    return StreamingResponse(generate(), media_type="application/x-ndjson")


@copilot_router.post("/action", response_model=CopilotActionResponse)
async def copilot_action(body: CopilotActionRequest, request: Request) -> CopilotActionResponse:
    svc = _get_service(request)
    return await svc.handle_action(body)


@copilot_router.get("/capabilities", response_model=CopilotCapabilitiesResponse)
async def get_copilot_capabilities(request: Request) -> CopilotCapabilitiesResponse:
    svc = _get_service(request)
    return svc.get_capabilities()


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
