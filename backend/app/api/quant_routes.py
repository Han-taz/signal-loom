"""HTTP routes of the validation screen (docs/subsystems/quant-analysis.md)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated

from fastapi import APIRouter, Depends, Request, status

from app.quant.jobs import QuantJobService
from app.quant.models import PortfolioReport
from app.quant.queries import QuantQueries, check_formula
from app.quant.requests import (
    FormulaCheckRequest,
    PortfolioRequest,
    QuantJobRequest,
    RankPreviewRequest,
    StrategyRequest,
)
from app.quant.results import (
    FormulaCheckResult,
    PreviewResult,
    QuantJob,
    RankPreview,
    TunableParameter,
    VerdictListItem,
    VerdictView,
)


@dataclass(frozen=True)
class QuantServices:
    jobs: QuantJobService
    queries: QuantQueries


def get_quant(request: Request) -> QuantServices:
    services: QuantServices = request.app.state.quant
    return services


Quant = Annotated[QuantServices, Depends(get_quant)]

router = APIRouter(prefix="/api/v1/quant")


@router.post("/jobs", response_model=QuantJob, status_code=status.HTTP_202_ACCEPTED)
async def start_quant_job(body: QuantJobRequest, quant: Quant) -> QuantJob:
    return await quant.jobs.submit(body.task)


@router.get("/jobs/{job_id}", response_model=QuantJob)
async def get_quant_job(job_id: str, quant: Quant) -> QuantJob:
    return await quant.jobs.get(job_id)


@router.post("/jobs/{job_id}/cancel", response_model=QuantJob)
async def cancel_quant_job(job_id: str, quant: Quant) -> QuantJob:
    return await quant.jobs.cancel(job_id)


@router.get("/verdicts", response_model=list[VerdictListItem])
async def list_verdicts(quant: Quant) -> list[VerdictListItem]:
    return await quant.jobs.verdicts.listing()


@router.get("/verdicts/{workflow_id}", response_model=VerdictView)
async def get_verdict(workflow_id: str, quant: Quant, revision: int | None = None) -> VerdictView:
    return await quant.jobs.verdicts.view(workflow_id, revision)


@router.post("/preview", response_model=PreviewResult)
async def preview_strategy(body: StrategyRequest, quant: Quant) -> PreviewResult:
    return await quant.queries.preview(body)


@router.post("/parameters", response_model=list[TunableParameter])
async def list_parameters(body: StrategyRequest, quant: Quant) -> list[TunableParameter]:
    return list(await quant.jobs.parameters(body))


@router.post("/portfolio", response_model=PortfolioReport)
async def analyze_quant_portfolio(body: PortfolioRequest, quant: Quant) -> PortfolioReport:
    return await quant.queries.portfolio(body)


@router.post("/formula/check", response_model=FormulaCheckResult)
async def check_quant_formula(body: FormulaCheckRequest) -> FormulaCheckResult:
    return check_formula(body.expression)


@router.post("/rank/preview", response_model=RankPreview)
async def preview_rank(body: RankPreviewRequest, quant: Quant) -> RankPreview:
    return await quant.queries.rank(body)
