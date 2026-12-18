"""Standalone FastAPI router for Smart Money Form 4, OpenDART, and Zero-Lookahead Time Machine."""

from __future__ import annotations

from decimal import Decimal
from typing import Annotated, Any, Literal, Protocol, runtime_checkable

from fastapi import APIRouter, Query, Request

from app.backtest.models import BacktestConfig
from app.backtest.time_machine import (
    KR_BENCHMARK_SYMBOL,
    US_BENCHMARK_SYMBOL,
    run_disclosure_time_machine,
)
from app.db.store import StateStore
from app.domain.errors import BrokerUnavailableError
from app.domain.models import Currency, Symbol
from app.market.opendart import OpenDartTracker
from app.market.sec_form4 import SecForm4Tracker
from app.market.smart_money_models import (
    DisclosureTimeMachineRequest,
    DisclosureTimeMachineResult,
    SmartMoneyFeedResponse,
)
from app.workflow.models import OHLCVBar

router = APIRouter(prefix="/api/v1/smart-money", tags=["smart-money"])


@runtime_checkable
class DailyBarsAccessor(Protocol):
    """Minimal read-only protocol for fetching cached/broker historical daily bars."""

    async def get_daily_bars(
        self,
        symbol: Symbol,
        *,
        limit: int = 120,
    ) -> tuple[tuple[OHLCVBar, ...], Literal["broker", "cache"]]: ...


def _resolve_store(request: Request) -> StateStore | None:
    container: Any = getattr(request.app.state, "container", None)
    if container is not None and isinstance(getattr(container, "store", None), StateStore):
        store: StateStore = container.store
        return store
    direct: Any = getattr(request.app.state, "store", None)
    return direct if isinstance(direct, StateStore) else None


def _resolve_market_data(request: Request) -> DailyBarsAccessor | None:
    container: Any = getattr(request.app.state, "container", None)
    if container is not None:
        md: Any = getattr(container, "market_data", None)
        if isinstance(md, DailyBarsAccessor):
            return md
    direct: Any = getattr(request.app.state, "market_data", None)
    return direct if isinstance(direct, DailyBarsAccessor) else None


def _get_form4_tracker(request: Request) -> SecForm4Tracker:
    existing: Any = getattr(request.app.state, "form4_tracker", None)
    if isinstance(existing, SecForm4Tracker):
        return existing
    tracker = SecForm4Tracker(store=_resolve_store(request))
    request.app.state.form4_tracker = tracker
    return tracker


def _get_opendart_tracker(request: Request) -> OpenDartTracker:
    existing: Any = getattr(request.app.state, "opendart_tracker", None)
    if isinstance(existing, OpenDartTracker):
        return existing
    tracker = OpenDartTracker(store=_resolve_store(request))
    request.app.state.opendart_tracker = tracker
    return tracker


async def close_smart_money_trackers(app: Any) -> None:
    """Close any lazily-created Smart Money HTTP trackers on FastAPI lifespan shutdown (B.3)."""
    form4: Any = getattr(app.state, "form4_tracker", None)
    if isinstance(form4, SecForm4Tracker):
        await form4.close()
    opendart: Any = getattr(app.state, "opendart_tracker", None)
    if isinstance(opendart, OpenDartTracker):
        await opendart.close()


@router.get("/form4", response_model=SmartMoneyFeedResponse)
async def list_form4_buys(
    request: Request,
    ticker: Annotated[str | None, Query(max_length=16)] = None,
    min_amount_usd: Annotated[Decimal, Query(ge=Decimal("0"))] = Decimal("0"),
    refresh: Annotated[bool, Query()] = False,
    limit: Annotated[int, Query(ge=1, le=100)] = 40,
) -> SmartMoneyFeedResponse:
    """List recent SEC EDGAR Form 4 open-market insider purchases (Code P only)."""
    tracker = _get_form4_tracker(request)
    cleaned_ticker = ticker.strip().upper() if ticker and ticker.strip() else None
    return await tracker.list_recent_buys(
        ticker=cleaned_ticker,
        min_amount_usd=min_amount_usd,
        refresh=refresh,
        limit=limit,
    )


@router.get("/opendart", response_model=SmartMoneyFeedResponse)
async def list_opendart_filings(
    request: Request,
    ticker: Annotated[str | None, Query(max_length=16)] = None,
    kind: Annotated[Literal["all", "major", "insider"], Query()] = "all",
    refresh: Annotated[bool, Query()] = False,
    include_samples: Annotated[bool, Query()] = True,
    limit: Annotated[int, Query(ge=1, le=100)] = 40,
) -> SmartMoneyFeedResponse:
    """List Korean OpenDART 5% major shareholder and executive buy filings (fail-soft if unconfigured)."""
    tracker = _get_opendart_tracker(request)
    cleaned_ticker = ticker.strip().upper() if ticker and ticker.strip() else None
    return await tracker.list_filings(
        ticker=cleaned_ticker,
        kind=kind,
        refresh=refresh,
        include_samples=include_samples,
        limit=limit,
    )


@router.post("/time-machine", response_model=DisclosureTimeMachineResult)
async def run_time_machine(
    body: DisclosureTimeMachineRequest,
    request: Request,
) -> DisclosureTimeMachineResult:
    """Run a zero-lookahead T+1 open disclosure replay backtest through BacktestEngine."""
    bars_by_symbol: dict[Symbol, list[OHLCVBar]] = {}
    for bar in body.bars:
        bars_by_symbol.setdefault(bar.symbol, []).append(bar)

    kr_count = sum(1 for ev in body.events if ev.symbol.exchange.is_domestic_kr)
    primary_currency = (
        Currency.KRW if kr_count >= (len(body.events) - kr_count) else Currency.USD
    )
    benchmark_symbol = (
        KR_BENCHMARK_SYMBOL if primary_currency == Currency.KRW else US_BENCHMARK_SYMBOL
    )

    benchmark_bars: list[OHLCVBar] = list(body.benchmark_bars)
    market_data = _resolve_market_data(request)
    if market_data is not None:
        required_symbols = {ev.symbol for ev in body.events}
        for sym in required_symbols:
            if sym in bars_by_symbol:
                continue
            try:
                fetched, _ = await market_data.get_daily_bars(sym, limit=365)
                if fetched:
                    bars_by_symbol[sym] = list(fetched)
            except (BrokerUnavailableError, ValueError, RuntimeError):
                continue

        if not benchmark_bars:
            if benchmark_symbol in bars_by_symbol:
                benchmark_bars = list(bars_by_symbol[benchmark_symbol])
            else:
                try:
                    fetched_bench, _ = await market_data.get_daily_bars(
                        benchmark_symbol, limit=365
                    )
                    if fetched_bench:
                        benchmark_bars = list(fetched_bench)
                except (BrokerUnavailableError, ValueError, RuntimeError):
                    pass

    cfg = BacktestConfig(
        initial_cash_krw=body.initial_cash_krw,
        initial_cash_usd=body.initial_cash_usd,
        fill_timing="next_open",
    )
    return await run_disclosure_time_machine(
        body.events,
        bars_by_symbol,
        benchmark_bars=benchmark_bars or None,
        horizon_days=body.horizon_days,
        config=cfg,
        run_id=body.run_id,
    )
