"""Standalone FastAPI router for Strategy DNA compilation, refinement, and 120-day robustness verification."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field

from app.api.routes import AppContainer, get_container
from app.backtest.models import BacktestConfig
from app.backtest.robustness import RobustnessReport, evaluate_strategy_robustness
from app.domain.models import Currency, Symbol
from app.workflow.compiler import compute_required_warmup
from app.workflow.dna_parser import (
    StrategyDnaCompileRequest,
    StrategyDnaCompileResponse,
    StrategyDnaRefineRequest,
    StrategyDNAService,
)
from app.workflow.models import OHLCVBar
from app.workflow.strategy_spec import StrategySpec

router = APIRouter(prefix="/api/v1/strategy-dna", tags=["strategy-dna"])

_QUANT_2 = Decimal("0.01")


class StrategyDnaVerifyRequest(BaseModel):
    """Request payload for deterministic 120-day robustness verification."""

    model_config = ConfigDict(extra="forbid")

    spec: StrategySpec
    bars: list[OHLCVBar] | None = None
    config: BacktestConfig = Field(default_factory=BacktestConfig)
    data_source: Literal["broker", "cache", "sample"] | None = None


def _generate_deterministic_sample_bars(
    symbol: Symbol,
    *,
    count: int,
    as_of_utc: datetime,
) -> list[OHLCVBar]:
    """Generate deterministic pure-Decimal synthetic daily bars when broker/cache bars are unavailable."""
    base_price = Decimal("70000") if symbol.exchange.currency == Currency.KRW else Decimal("120")
    step_multipliers = (
        Decimal("1.008"),
        Decimal("1.006"),
        Decimal("0.992"),
        Decimal("0.985"),
        Decimal("0.994"),
        Decimal("1.012"),
        Decimal("1.010"),
        Decimal("1.005"),
        Decimal("0.990"),
        Decimal("1.009"),
    )
    start = as_of_utc.astimezone(UTC) - timedelta(days=count)
    price = base_price
    bars: list[OHLCVBar] = []
    for idx in range(count):
        ts = start + timedelta(days=idx)
        mult = step_multipliers[idx % len(step_multipliers)]
        open_px = price.quantize(_QUANT_2, rounding=ROUND_HALF_UP)
        close_px = max(Decimal("1"), (open_px * mult).quantize(_QUANT_2, rounding=ROUND_HALF_UP))
        high_px = (max(open_px, close_px) * Decimal("1.012")).quantize(
            _QUANT_2, rounding=ROUND_HALF_UP
        )
        low_px = max(
            Decimal("1"),
            (min(open_px, close_px) * Decimal("0.988")).quantize(
                _QUANT_2, rounding=ROUND_HALF_UP
            ),
        )
        bars.append(
            OHLCVBar(
                symbol=symbol,
                timestamp_utc=ts,
                open=open_px,
                high=high_px,
                low=low_px,
                close=close_px,
                volume=100_000 + (idx % 7) * 15_000,
            )
        )
        price = close_px
    return bars


@router.post("/compile", response_model=StrategyDnaCompileResponse)
async def compile_strategy_dna(
    body: StrategyDnaCompileRequest,
    container: AppContainer = Depends(get_container),  # noqa: B008
) -> StrategyDnaCompileResponse:
    service = StrategyDNAService(
        llm=container.llm,
        default_model=container.llm_default_model,
    )
    try:
        return await service.compile(body)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc


@router.post("/refine", response_model=StrategyDnaCompileResponse)
async def refine_strategy_dna(
    body: StrategyDnaRefineRequest,
    container: AppContainer = Depends(get_container),  # noqa: B008
) -> StrategyDnaCompileResponse:
    service = StrategyDNAService(
        llm=container.llm,
        default_model=container.llm_default_model,
    )
    try:
        return await service.refine(body)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc


@router.post("/verify", response_model=RobustnessReport)
async def verify_strategy_dna(
    body: StrategyDnaVerifyRequest,
    container: AppContainer = Depends(get_container),  # noqa: B008
) -> RobustnessReport:
    spec = body.spec
    warmup = compute_required_warmup(spec)
    fetch_limit = min(365, 120 + warmup)

    bars_by_symbol: dict[Symbol, list[OHLCVBar]] = {}
    resolved_source: Literal["broker", "cache", "sample"] = body.data_source or "broker"

    if body.bars:
        for bar in body.bars:
            bars_by_symbol.setdefault(bar.symbol, []).append(bar)
    else:
        required_symbols = [spec.symbol]
        if (
            spec.regime_filter is not None
            and spec.regime_filter.benchmark_symbol not in required_symbols
        ):
            required_symbols.append(spec.regime_filter.benchmark_symbol)

        now_utc = datetime.now(UTC)
        source_seen: list[Literal["broker", "cache", "sample"]] = []
        for sym in required_symbols:
            try:
                fetched, src = await container.market_data.get_daily_bars(
                    sym, as_of_utc=now_utc, limit=fetch_limit
                )
            except Exception:
                fetched = ()
                src = "cache"
            if len(fetched) >= 10:
                bars_by_symbol[sym] = list(fetched)
                source_seen.append(src)
            else:
                bars_by_symbol[sym] = _generate_deterministic_sample_bars(
                    sym, count=fetch_limit, as_of_utc=now_utc
                )
                source_seen.append("sample")

        if "sample" in source_seen:
            resolved_source = "sample"
        elif "broker" in source_seen:
            resolved_source = "broker"
        else:
            resolved_source = "cache"

    return await evaluate_strategy_robustness(
        spec,
        bars_by_symbol,
        config=body.config,
        data_source=resolved_source,
    )
