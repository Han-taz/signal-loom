"""FastAPI application factory with structured lifespan and normalized error mapping."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.routes import AppContainer, router
from app.brokers.base import BrokerAdapter
from app.brokers.kis.adapter import KISAdapter, KISCredentials
from app.config import Settings
from app.db.store import StateStore
from app.domain.errors import (
    BrokerAuthError,
    BrokerRateLimitError,
    BrokerRejectedError,
    BrokerUnavailableError,
    KillSwitchActiveError,
    LiveTradingDisabledError,
    RiskRejectedError,
    WorkflowValidationError,
)
from app.domain.models import TradingMode
from app.engine.execution import ExecutionEngine
from app.engine.risk import RiskManager
from app.market.gurus import GuruTracker, SecEdgarGuruTracker
from app.notifications.base import Notifier
from app.notifications.factory import build_notifier
from app.scheduler import LiveBrokerMarketDataProvider, StrategyScheduler
from app.workflow.llm import LLMClient, OpenAICompatibleLLMClient


def _build_default_broker(settings: Settings, store: StateStore) -> BrokerAdapter:
    settings.assert_live_mode_allowed()
    if settings.trading_mode == TradingMode.LIVE:
        creds = KISCredentials(
            app_key=settings.kis_live_app_key.get_secret_value(),
            app_secret=settings.kis_live_app_secret.get_secret_value(),
            account_no=settings.kis_live_account_no,
            account_product_code=settings.kis_live_account_product_code,
        )
    else:
        creds = KISCredentials(
            app_key=settings.kis_paper_app_key.get_secret_value(),
            app_secret=settings.kis_paper_app_secret.get_secret_value(),
            account_no=settings.kis_paper_account_no,
            account_product_code=settings.kis_paper_account_product_code,
        )
    return KISAdapter(
        mode=settings.trading_mode,
        credentials=creds,
        store=store,
        live_trading_enabled=settings.live_trading_enabled,
    )


def create_app(
    *,
    settings: Settings | None = None,
    store: StateStore | None = None,
    broker: BrokerAdapter | None = None,
    notifier: Notifier | None = None,
    llm: LLMClient | None = None,
    guru_tracker: GuruTracker | None = None,
    start_scheduler: bool = True,
) -> FastAPI:
    """Create the SignalLoom FastAPI application with explicit lifespan management (B.3)."""
    cfg = settings or Settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        owns_store = store is None
        active_store = store or StateStore(cfg.database_path)
        if owns_store:
            await active_store.open()

        owns_notifier = notifier is None
        active_notifier: Notifier = notifier or build_notifier(cfg)

        owns_broker = broker is None
        active_broker = broker or _build_default_broker(cfg, active_store)
        risk_manager = RiskManager(cfg.build_risk_config())
        execution = ExecutionEngine(
            broker=active_broker,
            risk_manager=risk_manager,
            store=active_store,
            notifier=active_notifier,
        )
        owns_llm = llm is None and bool(cfg.llm_api_base_url.strip())
        active_llm: LLMClient | None = llm
        if active_llm is None and cfg.llm_api_base_url.strip():
            active_llm = OpenAICompatibleLLMClient(
                base_url=cfg.llm_api_base_url,
                api_key=cfg.llm_api_key.get_secret_value(),
                default_model=cfg.llm_model,
                timeout_seconds=cfg.llm_timeout_seconds,
            )

        owns_guru = guru_tracker is None
        active_guru: GuruTracker = guru_tracker or SecEdgarGuruTracker()

        market_data = LiveBrokerMarketDataProvider(active_broker, active_store)
        scheduler = StrategyScheduler(
            store=active_store,
            broker=active_broker,
            execution=execution,
            notifier=active_notifier,
            market_data=market_data,
            llm=active_llm,
        )
        app.state.container = AppContainer(
            mode=cfg.trading_mode,
            store=active_store,
            broker=active_broker,
            execution=execution,
            notifier=active_notifier,
            scheduler=scheduler,
            market_data=market_data,
            llm=active_llm,
            llm_default_model=cfg.llm_model,
            guru_tracker=active_guru,
        )
        if start_scheduler:
            await scheduler.start()
        try:
            yield
        finally:
            await scheduler.stop()
            if owns_guru:
                await active_guru.close()
            if owns_llm and active_llm is not None:
                await active_llm.close()
            if owns_broker:
                await active_broker.close()
            if owns_notifier:
                await active_notifier.close()
            if owns_store:
                await active_store.close()

    app = FastAPI(title="SignalLoom API", version="0.1.0", lifespan=lifespan)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.cors_allow_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["content-type"],
    )

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.exception_handler(KillSwitchActiveError)
    async def _on_kill_switch(_request: Request, exc: KillSwitchActiveError) -> JSONResponse:
        return JSONResponse(
            status_code=423,
            content={"code": exc.code, "message": str(exc), "detail": None},
        )

    @app.exception_handler(RiskRejectedError)
    async def _on_risk_rejected(_request: Request, exc: RiskRejectedError) -> JSONResponse:
        return JSONResponse(
            status_code=422,
            content={"code": exc.code, "message": str(exc), "detail": exc.reasons},
        )

    @app.exception_handler(WorkflowValidationError)
    async def _on_workflow_validation(
        _request: Request, exc: WorkflowValidationError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=422,
            content={"code": exc.code, "message": str(exc), "detail": exc.reasons},
        )

    @app.exception_handler(LiveTradingDisabledError)
    async def _on_live_disabled(_request: Request, exc: LiveTradingDisabledError) -> JSONResponse:
        return JSONResponse(
            status_code=403,
            content={"code": exc.code, "message": str(exc), "detail": None},
        )

    @app.exception_handler(BrokerRejectedError)
    async def _on_broker_rejected(_request: Request, exc: BrokerRejectedError) -> JSONResponse:
        return JSONResponse(
            status_code=400,
            content={"code": exc.code, "message": str(exc), "detail": None},
        )

    @app.exception_handler(BrokerAuthError)
    async def _on_broker_auth(_request: Request, exc: BrokerAuthError) -> JSONResponse:
        return JSONResponse(
            status_code=502,
            content={"code": exc.code, "message": str(exc), "detail": None},
        )

    @app.exception_handler(BrokerRateLimitError)
    async def _on_broker_rate_limit(_request: Request, exc: BrokerRateLimitError) -> JSONResponse:
        return JSONResponse(
            status_code=503,
            content={"code": exc.code, "message": str(exc), "detail": None},
        )

    @app.exception_handler(BrokerUnavailableError)
    async def _on_broker_unavailable(
        _request: Request, exc: BrokerUnavailableError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=503,
            content={"code": exc.code, "message": str(exc), "detail": None},
        )

    @app.exception_handler(KeyError)
    async def _on_not_found(_request: Request, exc: KeyError) -> JSONResponse:
        return JSONResponse(
            status_code=404,
            content={"code": "not_found", "message": str(exc), "detail": None},
        )

    app.include_router(router)
    return app
