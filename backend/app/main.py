"""FastAPI application factory with structured lifespan and normalized error mapping."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.dna_routes import router as dna_router
from app.api.radar_routes import router as radar_router
from app.api.receipt_routes import router as receipt_router
from app.api.risk_routes import router as risk_router
from app.api.routes import AppContainer, router
from app.api.shadow_routes import router as shadow_router
from app.api.sleep_routes import router as sleep_router
from app.api.smart_money_routes import close_smart_money_trackers
from app.api.smart_money_routes import router as smart_money_router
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
from app.engine.risk_limits import RiskLimitsService, ensure_risk_limits_schema
from app.engine.sleep_mode import ensure_sleep_mode_schema
from app.engine.xray import RiskXRayService
from app.market.gurus import GuruTracker, SecEdgarGuruTracker
from app.market.smart_money_models import ensure_smart_money_schema
from app.notifications.base import Notifier
from app.notifications.factory import build_notifier
from app.radar.service import MarketRadarService, ensure_radar_schema
from app.scheduler import LiveBrokerMarketDataProvider, StrategyScheduler
from app.scheduler.sleep_digest import SleepMorningDigestService
from app.shadow.service import ShadowArenaService, ensure_shadow_schema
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
        await ensure_risk_limits_schema(active_store)
        await ensure_sleep_mode_schema(active_store)
        await ensure_radar_schema(active_store)
        await ensure_shadow_schema(active_store)
        await ensure_smart_money_schema(active_store)

        owns_notifier = notifier is None
        active_notifier: Notifier = notifier or build_notifier(cfg)

        owns_broker = broker is None
        active_broker = broker or _build_default_broker(cfg, active_store)
        risk_manager = RiskManager(cfg.build_risk_config())
        risk_limits_service = RiskLimitsService(
            store=active_store,
            risk_manager=risk_manager,
            mode=cfg.trading_mode,
            defaults=risk_manager.config,
            notifier=active_notifier,
        )
        await risk_limits_service.load_and_apply()
        risk_xray_service = RiskXRayService(
            store=active_store,
            risk_manager=risk_manager,
        )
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
        radar_service = MarketRadarService(
            store=active_store,
            market_data=market_data,
            notifier=active_notifier,
            mode=cfg.trading_mode,
        )
        shadow_service = ShadowArenaService(
            store=active_store,
            market_data=market_data,
            notifier=active_notifier,
            llm=active_llm,
            trading_mode=cfg.trading_mode,
        )
        sleep_digest_service = SleepMorningDigestService(
            store=active_store,
            broker=active_broker,
            notifier=active_notifier,
        )
        scheduler = StrategyScheduler(
            store=active_store,
            broker=active_broker,
            execution=execution,
            notifier=active_notifier,
            market_data=market_data,
            llm=active_llm,
            radar=radar_service,
            shadow_service=shadow_service,
            sleep_digest=sleep_digest_service,
        )
        app.state.risk_limits_service = risk_limits_service
        app.state.risk_xray_service = risk_xray_service
        app.state.radar = radar_service
        app.state.shadow_service = shadow_service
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
            await radar_service.stop()
            await close_smart_money_trackers(app)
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
        allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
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
    app.include_router(radar_router)
    app.include_router(receipt_router)
    app.include_router(dna_router)
    app.include_router(smart_money_router)
    app.include_router(shadow_router)
    app.include_router(risk_router)
    app.include_router(sleep_router)
    return app
