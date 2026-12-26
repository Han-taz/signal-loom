"""FastAPI application factory with structured lifespan and normalized error mapping."""

from __future__ import annotations

import hashlib
import hmac
import time
from collections import defaultdict, deque
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.ai.hub import MultiProviderLLMHub
from app.ai.models import AIProviderError
from app.api.account_history_routes import router as account_history_router
from app.api.agent_routes import router as agent_router
from app.api.ai_routes import ai_router
from app.api.chart_routes import router as chart_router
from app.api.copilot_routes import copilot_router
from app.api.dna_routes import router as dna_router
from app.api.market_calendar_routes import router as market_calendar_router
from app.api.notification_routes import router as notification_router
from app.api.owner_routes import router as owner_router
from app.api.owner_routes import strategy_share_report
from app.api.quant_routes import QuantServices
from app.api.quant_routes import router as quant_router
from app.api.radar_routes import router as radar_router
from app.api.receipt_routes import router as receipt_router
from app.api.risk_routes import router as risk_router
from app.api.routes import AppContainer, router
from app.api.shadow_routes import router as shadow_router
from app.api.sleep_routes import router as sleep_router
from app.api.smart_money_routes import close_smart_money_trackers
from app.api.smart_money_routes import router as smart_money_router
from app.api.watch_routes import router as watch_router
from app.brokers.base import BrokerAdapter
from app.brokers.kis.adapter import KISAdapter, KISCredentials
from app.config import Settings
from app.copilot.proposals import WorkflowPatchProposalStore
from app.copilot.service import CopilotService
from app.copilot.share_answers import ShareReport
from app.copilot.tools import CopilotDataPorts
from app.copilot.watch_tools import build_watch_tools
from app.db.account_history import AccountHistoryStore
from app.db.chart_lines import ChartLineStore
from app.db.rows import readable
from app.db.store import StateStore
from app.domain.errors import (
    BrokerAuthError,
    BrokerRateLimitError,
    BrokerRejectedError,
    BrokerUnavailableError,
    HistoryNotLoadedError,
    KillSwitchActiveError,
    LiveTradingDisabledError,
    OrderResolutionError,
    OutsideTradingUnconfirmedError,
    PauseBeforeChangeError,
    QuantRequestError,
    RiskRejectedError,
    WorkflowDependencyConflictError,
    WorkflowRevisionConflictError,
    WorkflowValidationError,
)
from app.domain.models import Symbol, TradingMode
from app.engine.execution import ExecutionEngine
from app.engine.risk import RiskManager
from app.engine.risk_limits import RiskLimitsService, ensure_risk_limits_schema
from app.engine.sleep_mode import ensure_sleep_mode_schema
from app.engine.xray import RiskXRayService
from app.market.gurus import GuruTracker, SecEdgarGuruTracker
from app.market.history_backfill import HistoryBackfillService
from app.market.smart_money_models import ensure_smart_money_schema
from app.market.symbols import SymbolSearchItem
from app.notifications.base import Notifier
from app.notifications.factory import build_notifier
from app.notifications.outbox import DurableOutboxNotifier
from app.quant.jobs import QuantJobService
from app.quant.queries import QuantQueries
from app.quant.storage import ensure_quant_schema
from app.radar.service import MarketRadarService, ensure_radar_schema
from app.scheduler import LiveBrokerMarketDataProvider, StrategyScheduler
from app.scheduler.account_history import AccountHistoryRecorder
from app.scheduler.sleep_digest import SleepMorningDigestService
from app.search.service import WebSearchService
from app.shadow.service import ShadowArenaService, ensure_shadow_schema
from app.watch.service import WatchService
from app.watch.store import WatchStore
from app.workflow.llm import LLMClient
from app.workflow.models import OHLCVBar, WorkflowGraph
from app.workflow.strategy_names import clearer_names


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
        value_at_close=True,
    )


async def _give_clearer_names(store: StateStore) -> None:
    """Older versions named every strategy "<stock> Strategy DNA", so two could not be told apart."""
    rows = await store.list_workflow_jsons(limit=500)
    oldest_first = readable(reversed(rows), WorkflowGraph.model_validate_json, "workflow")
    graphs = {graph.id: graph for graph in oldest_first}
    for workflow_id, name in clearer_names(oldest_first).items():
        renamed = graphs[workflow_id].model_copy(update={"name": name})
        await store.rename_workflow(workflow_id, name=name, graph_json=renamed.model_dump_json())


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
        await ensure_quant_schema(active_store)
        await _give_clearer_names(active_store)

        owns_notifier = notifier is None
        outbox_notifier: DurableOutboxNotifier | None = None
        if notifier is None:
            outbox_notifier = DurableOutboxNotifier(build_notifier(cfg), active_store)
            active_notifier: Notifier = outbox_notifier
        else:
            active_notifier = notifier

        owns_broker = broker is None
        active_broker = broker or _build_default_broker(cfg, active_store)
        raw_acct = (
            cfg.kis_live_account_no
            if cfg.trading_mode == TradingMode.LIVE
            else cfg.kis_paper_account_no
        )
        acct_fp = (
            hashlib.sha256(f"{cfg.trading_mode.value}:{raw_acct}".encode()).hexdigest()[:16]
            if raw_acct
            else ""
        )
        await active_store.bind_or_verify_identity(
            broker=active_broker.name,
            mode=cfg.trading_mode,
            account_fingerprint=acct_fp,
        )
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
        ai_hub = MultiProviderLLMHub(
            data_dir=cfg.database_path.parent,
            env_litellm_base_url=cfg.llm_api_base_url,
            env_litellm_api_key=cfg.llm_api_key.get_secret_value(),
            env_default_model=cfg.llm_model,
            timeout_seconds=cfg.llm_timeout_seconds,
        )
        owns_llm = False
        active_llm: LLMClient | None = llm if llm is not None else ai_hub

        owns_guru = guru_tracker is None
        active_guru: GuruTracker = guru_tracker or SecEdgarGuruTracker()

        market_data = LiveBrokerMarketDataProvider(active_broker, active_store)
        history_backfill = HistoryBackfillService(store=active_store, history=market_data.history)
        quant_jobs = QuantJobService(store=active_store, bars=market_data.history.bars)
        app.state.quant = QuantServices(
            jobs=quant_jobs, queries=QuantQueries(quant_jobs, market_data.history)
        )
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
        account_history = AccountHistoryStore(active_store, cfg.trading_mode)
        chart_lines = ChartLineStore(active_store)
        watch_service = WatchService(
            store=WatchStore(active_store),
            get_quote=active_broker.get_quote,
            notifier=active_notifier,
        )
        for table in (account_history, chart_lines, watch_service.store):
            await table.ensure_schema()
        app.state.account_history = account_history
        app.state.chart_lines = chart_lines
        app.state.watch_service = watch_service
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
            outbox_notifier=outbox_notifier,
            account_history=AccountHistoryRecorder(history=account_history, broker=active_broker),
            watches=watch_service,
            heartbeat_ping_url=cfg.heartbeat_ping_url,
        )
        async def _copilot_get_daily_bars(sym: Symbol, limit: int) -> tuple[tuple[OHLCVBar, ...], str]:
            bars, src = await market_data.get_daily_bars(sym, limit=limit)
            return (bars, str(src))

        async def _copilot_get_risk_limits() -> dict[str, object]:
            resp = await risk_limits_service.get_limits_response(audit_limit=5)
            dumped: dict[str, object] = dict(resp.active.model_dump(mode="json"))
            dumped["mode"] = resp.mode.value
            return dumped

        async def _copilot_get_radar() -> dict[str, object] | None:
            brief = await radar_service.get_latest_briefing()
            return brief.model_dump(mode="json") if brief is not None else None

        def _copilot_list_gurus() -> list[dict[str, object]]:
            return [g.model_dump(mode="json") for g in active_guru.list_gurus()]

        async def _copilot_get_guru_holdings(guru_id: str) -> dict[str, object] | None:
            try:
                snap = await active_guru.get_holdings(guru_id)
                return snap.model_dump(mode="json")
            except KeyError:
                return None

        async def _copilot_resolve_symbols(query: str, limit: int) -> list[SymbolSearchItem]:
            resolver = getattr(active_llm, "resolve_symbols", None)
            if callable(resolver):
                res = await resolver(query=query, limit=limit)
                if isinstance(res, list):
                    return res
            return []

        async def _copilot_get_strategy_shares() -> ShareReport:
            return await strategy_share_report(app.state.container)

        web_search = WebSearchService(data_dir=cfg.database_path.parent, ai=ai_hub)
        app.state.web_search = web_search
        copilot_ports = CopilotDataPorts(
            get_quote=active_broker.get_quote,
            get_daily_bars=_copilot_get_daily_bars,
            get_account_snapshot=active_broker.get_account_snapshot,
            get_risk_limits=_copilot_get_risk_limits,
            get_market_radar=_copilot_get_radar,
            list_gurus=_copilot_list_gurus,
            get_guru_holdings=_copilot_get_guru_holdings,
            resolve_symbols=_copilot_resolve_symbols,
            get_strategy_shares=_copilot_get_strategy_shares,
            web_search=web_search,
            watches=watch_service,
            actions=build_watch_tools(watch_service),
        )
        app.state.ai_hub = ai_hub
        app.state.copilot_service = CopilotService(
            store=active_store,
            proposals=WorkflowPatchProposalStore(),
            llm=active_llm,
            quote_lookup=active_broker.get_quote,
            ports=copilot_ports,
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
            history_backfill=history_backfill,
            llm=active_llm,
            llm_default_model=cfg.llm_model,
            guru_tracker=active_guru,
        )
        app.state.start_scheduler = start_scheduler
        if start_scheduler:
            await scheduler.start()
            await history_backfill.start()
            await quant_jobs.start()
        try:
            yield
        finally:
            await quant_jobs.stop()
            await history_backfill.stop()
            await scheduler.stop()
            await radar_service.stop()
            await close_smart_money_trackers(app)
            if owns_guru:
                await active_guru.close()
            await web_search.close()
            await ai_hub.close()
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
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["content-type", "authorization", "x-signalloom-token"],
    )

    api_token = cfg.api_auth_token.get_secret_value().strip()
    rate_limit_rpm = cfg.api_rate_limit_per_minute
    rate_buckets: dict[str, deque[float]] = defaultdict(deque)
    sensitive_post_prefixes = (
        "/api/v1/copilot/turn",
        "/api/v1/orders",
        "/api/v1/risk/kill-switch",
    )

    @app.middleware("http")
    async def _ops_security_guard(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        path = request.url.path
        if path.startswith("/api/v1/"):
            # Optional constant-time API bearer/header token protection (P1-16)
            if api_token:
                provided = request.headers.get("x-signalloom-token", "").strip()
                if not provided:
                    auth_header = request.headers.get("authorization", "").strip()
                    if auth_header.lower().startswith("bearer "):
                        provided = auth_header[7:].strip()
                if not provided or not hmac.compare_digest(provided, api_token):
                    return JSONResponse(
                        status_code=401,
                        content={
                            "code": "unauthorized",
                            "message": "Missing or invalid API authentication token.",
                            "detail": None,
                        },
                    )
            # Lightweight sliding-window rate limiter on sensitive/expensive POST routes (P1-16)
            if rate_limit_rpm > 0 and request.method.upper() == "POST":
                is_sensitive = any(path.startswith(p) for p in sensitive_post_prefixes) or (
                    path.startswith("/api/v1/ai/providers/") and path.endswith("/test")
                )
                if is_sensitive:
                    client_key = f"{request.client.host if request.client else 'unknown'}:{path}"
                    now_m = time.monotonic()
                    bucket = rate_buckets[client_key]
                    while bucket and now_m - bucket[0] > 60.0:
                        bucket.popleft()
                    if len(bucket) >= rate_limit_rpm:
                        return JSONResponse(
                            status_code=429,
                            content={
                                "code": "rate_limit_exceeded",
                                "message": "Too many requests to sensitive endpoint.",
                                "detail": None,
                            },
                        )
                    bucket.append(now_m)
        return await call_next(request)

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/health/live")
    async def health_live() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/health/ready")
    async def health_ready(request: Request) -> Response:
        """Readiness probe checking SQLite ping and scheduler heartbeat freshness (P1-12)."""
        container: AppContainer | None = getattr(request.app.state, "container", None)
        if container is None:
            return JSONResponse(
                status_code=503,
                content={"status": "starting", "db_ok": False, "scheduler_ok": False},
            )
        db_ok = await container.store.ping()
        scheduler_required = bool(getattr(request.app.state, "start_scheduler", True))
        sched = container.scheduler
        hb = sched.last_heartbeat_utc
        hb_age = (datetime.now(UTC) - hb).total_seconds() if hb is not None else None
        max_hb_age = max(60.0, sched.tick_seconds * 4.0)
        scheduler_ok = (
            not scheduler_required
            or (sched.is_running and hb_age is not None and hb_age <= max_hb_age)
        )
        ready = db_ok and scheduler_ok
        payload = {
            "status": "ok" if ready else "degraded",
            "db_ok": db_ok,
            "scheduler_required": scheduler_required,
            "scheduler_running": sched.is_running,
            "scheduler_heartbeat_age_seconds": round(hb_age, 2) if hb_age is not None else None,
        }
        return JSONResponse(status_code=200 if ready else 503, content=payload)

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
            content={
                "code": exc.code,
                "message": str(exc),
                "detail": exc.reasons,
                "errors": [issue.model_dump() for issue in exc.issues],
            },
        )

    @app.exception_handler(WorkflowRevisionConflictError)
    async def _on_workflow_revision_conflict(
        _request: Request, exc: WorkflowRevisionConflictError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=409,
            content={"code": exc.code, "message": str(exc), "detail": None},
        )

    @app.exception_handler(WorkflowDependencyConflictError)
    async def _on_workflow_dependency_conflict(
        _request: Request, exc: WorkflowDependencyConflictError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=409,
            content={"code": exc.code, "message": str(exc), "detail": exc.schedule_ids},
        )

    @app.exception_handler(HistoryNotLoadedError)
    async def _on_history_not_loaded(
        _request: Request, exc: HistoryNotLoadedError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=409,
            content={"code": exc.code, "message": str(exc), "detail": exc.symbols},
        )

    @app.exception_handler(QuantRequestError)
    async def _on_quant_request(_request: Request, exc: QuantRequestError) -> JSONResponse:
        return JSONResponse(
            status_code=422,
            content={"code": exc.code, "message": str(exc), "detail": exc.detail},
        )

    @app.exception_handler(OrderResolutionError)
    async def _on_order_resolution(_request: Request, exc: OrderResolutionError) -> JSONResponse:
        return JSONResponse(
            status_code=409,
            content={"code": exc.code, "message": str(exc), "detail": exc.candidates},
        )

    @app.exception_handler(OutsideTradingUnconfirmedError)
    async def _on_outside_trading(
        _request: Request, exc: OutsideTradingUnconfirmedError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=409,
            content={"code": exc.code, "message": str(exc), "detail": exc.stocks},
        )

    @app.exception_handler(PauseBeforeChangeError)
    async def _on_pause_first(_request: Request, exc: PauseBeforeChangeError) -> JSONResponse:
        return JSONResponse(
            status_code=409, content={"code": exc.code, "message": str(exc), "detail": None}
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

    @app.exception_handler(AIProviderError)
    async def _on_ai_provider_error(
        _request: Request, exc: AIProviderError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={"code": exc.code, "message": exc.message, "detail": None},
        )

    @app.exception_handler(KeyError)
    async def _on_not_found(_request: Request, exc: KeyError) -> JSONResponse:
        return JSONResponse(
            status_code=404,
            content={"code": "not_found", "message": str(exc), "detail": None},
        )

    app.include_router(router)
    app.include_router(ai_router)
    app.include_router(copilot_router)
    app.include_router(quant_router)
    app.include_router(radar_router)
    app.include_router(receipt_router)
    app.include_router(dna_router)
    app.include_router(smart_money_router)
    app.include_router(shadow_router)
    app.include_router(risk_router)
    app.include_router(sleep_router)
    app.include_router(market_calendar_router)
    app.include_router(account_history_router)
    app.include_router(notification_router)
    app.include_router(chart_router)
    app.include_router(watch_router)
    app.include_router(agent_router)
    app.include_router(owner_router)
    return app
