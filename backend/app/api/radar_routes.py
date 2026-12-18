"""Standalone FastAPI router for Market Radar briefings, evidence, and scans."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, Request, status

from app.domain.receipts import EvidenceSnapshot
from app.radar.models import (
    RadarBriefingDeliveryResult,
    RadarBriefingResponse,
    RadarMarketFilter,
    RadarScanTriggerRequest,
    RadarScanTriggerResponse,
    RadarSignalKind,
)
from app.radar.service import MarketRadarService

router = APIRouter(prefix="/api/v1/radar", tags=["radar"])


def _get_radar(request: Request) -> MarketRadarService:
    """Resolve or lazily instantiate and cache MarketRadarService on request.app.state."""
    existing = getattr(request.app.state, "radar", None)
    if isinstance(existing, MarketRadarService):
        return existing

    container = getattr(request.app.state, "container", None)
    if container is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Market Radar service is not initialized.",
        )

    service = MarketRadarService(
        store=container.store,
        market_data=container.market_data,
        notifier=container.notifier,
        mode=container.mode,
    )
    request.app.state.radar = service
    return service


@router.get("/briefing", response_model=RadarBriefingResponse)
async def get_radar_briefing(
    request: Request,
    market: RadarMarketFilter = "all",
    signal_kind: RadarSignalKind | None = None,
    limit: int = Query(default=30, ge=1, le=100),
) -> RadarBriefingResponse:
    radar = _get_radar(request)
    return await radar.get_latest_briefing(
        market=market,
        signal_kind=signal_kind,
        limit=limit,
    )


@router.get("/evidence/{evidence_hash}", response_model=EvidenceSnapshot)
async def get_radar_evidence(
    evidence_hash: str,
    request: Request,
) -> EvidenceSnapshot:
    radar = _get_radar(request)
    await radar.ensure_ready()
    snapshot = await radar.store.get_evidence_snapshot(evidence_hash)
    if snapshot is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Evidence snapshot not found: {evidence_hash}",
        )
    return snapshot


@router.post(
    "/scan",
    response_model=RadarScanTriggerResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def trigger_radar_scan(
    request: Request,
    body: RadarScanTriggerRequest | None = None,
) -> RadarScanTriggerResponse:
    radar = _get_radar(request)
    await radar.ensure_ready()
    payload = body or RadarScanTriggerRequest()
    return radar.trigger_background_scan(scope=payload.scope, refresh=payload.refresh)


@router.post("/briefing/send-test", response_model=RadarBriefingDeliveryResult)
async def send_test_radar_briefing(
    request: Request,
) -> RadarBriefingDeliveryResult:
    radar = _get_radar(request)
    return await radar.send_test_briefing()
