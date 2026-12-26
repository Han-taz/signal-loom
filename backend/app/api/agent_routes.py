"""Agent pane endpoints: separable strategy changes, proposed actions, and web search setup."""

from __future__ import annotations

import time

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field

from app.copilot.change_set import ChangeSelection, ChangeSetView
from app.copilot.service import CopilotService
from app.copilot.turn import ActionOutcome
from app.search.models import SearchError, SearchProviderId, SearchResult, SearchStatus
from app.search.service import WebSearchService
from app.workflow.models import WorkflowGraph

router = APIRouter(prefix="/api/v1/agent", tags=["agent"])


class _Wire(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class ChangeSelectionRequest(_Wire):
    change_ids: list[str] = Field(min_length=1, max_length=40)
    # The canvas as it is now: the graph the set was made for, or one that this set returned.
    active_workflow: WorkflowGraph


class ChangeDropRequest(_Wire):
    change_ids: list[str] = Field(min_length=1, max_length=40)


class SearchConnectRequest(_Wire):
    """`provider: null` turns web search off. An empty `api_key` deletes the stored key."""

    provider: SearchProviderId | None
    api_key: str | None = Field(default=None, max_length=512)
    # Only for `provider: "ai"`. Without it the server picks one that works.
    model: str | None = Field(default=None, min_length=1, max_length=160)


class SearchTestRequest(_Wire):
    provider: SearchProviderId
    api_key: str | None = Field(default=None, max_length=512)
    model: str | None = Field(default=None, min_length=1, max_length=160)


class SearchTestResult(_Wire):
    ok: bool
    provider: SearchProviderId
    latency_ms: int
    results: list[SearchResult]
    model: str | None
    error: str | None
    error_ko: str | None


def get_copilot(request: Request) -> CopilotService:
    service: CopilotService = request.app.state.copilot_service
    return service


def get_search(request: Request) -> WebSearchService:
    service: WebSearchService = request.app.state.web_search
    return service


@router.get("/change-sets/{change_set_id}", response_model=ChangeSetView)
async def get_change_set(
    change_set_id: str,
    copilot: CopilotService = Depends(get_copilot),  # noqa: B008
) -> ChangeSetView:
    return copilot.change_sets.get(change_set_id)


@router.post("/change-sets/{change_set_id}/preview", response_model=ChangeSelection)
async def preview_changes(
    change_set_id: str,
    body: ChangeSelectionRequest,
    copilot: CopilotService = Depends(get_copilot),  # noqa: B008
) -> ChangeSelection:
    """Return the graph with the changes added. Nothing is recorded or saved."""
    return copilot.change_sets.select(
        change_set_id, body.change_ids, body.active_workflow, remember=False
    )


@router.post("/change-sets/{change_set_id}/apply", response_model=ChangeSelection)
async def apply_changes(
    change_set_id: str,
    body: ChangeSelectionRequest,
    copilot: CopilotService = Depends(get_copilot),  # noqa: B008
) -> ChangeSelection:
    """Return the canvas draft with the changes added. Only the user saves a workflow."""
    return copilot.change_sets.select(
        change_set_id, body.change_ids, body.active_workflow, remember=True
    )


@router.post("/change-sets/{change_set_id}/drop", response_model=ChangeSetView)
async def drop_changes(
    change_set_id: str,
    body: ChangeDropRequest,
    copilot: CopilotService = Depends(get_copilot),  # noqa: B008
) -> ChangeSetView:
    return copilot.change_sets.drop(change_set_id, body.change_ids)


@router.post("/proposals/{proposal_id}/accept", response_model=ActionOutcome)
async def accept_proposed_action(
    proposal_id: str,
    copilot: CopilotService = Depends(get_copilot),  # noqa: B008
) -> ActionOutcome:
    """Start one action the agent proposed. A second call finds no proposal and returns 404."""
    return await copilot.accept_action(proposal_id)


@router.post("/proposals/{proposal_id}/discard", status_code=status.HTTP_204_NO_CONTENT)
async def discard_proposed_action(
    proposal_id: str,
    copilot: CopilotService = Depends(get_copilot),  # noqa: B008
) -> None:
    copilot.action_proposals.discard(proposal_id)


@router.get("/search", response_model=SearchStatus)
async def get_search_status(
    search: WebSearchService = Depends(get_search),  # noqa: B008
) -> SearchStatus:
    return await search.status()


@router.put("/search", response_model=SearchStatus)
async def connect_search(
    body: SearchConnectRequest,
    search: WebSearchService = Depends(get_search),  # noqa: B008
) -> SearchStatus:
    try:
        await search.connect(body.provider, body.api_key, body.model)
    except (ValueError, SearchError) as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    return await search.status()


@router.post("/search/test", response_model=SearchTestResult)
async def test_search(
    body: SearchTestRequest,
    search: WebSearchService = Depends(get_search),  # noqa: B008
) -> SearchTestResult:
    """Send one fixed query about the KOSPI to the provider. Works before it is connected."""
    started = time.monotonic()
    results: list[SearchResult] = []
    model: str | None = None
    error: SearchError | None = None
    try:
        results, model = await search.test(body.provider, body.api_key, body.model)
    except SearchError as exc:
        error = exc
    return SearchTestResult(
        ok=error is None,
        provider=body.provider,
        latency_ms=int((time.monotonic() - started) * 1000),
        results=results,
        model=model,
        error=str(error) if error else None,
        error_ko=error.ko if error else None,
    )
