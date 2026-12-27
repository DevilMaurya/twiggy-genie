from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from collections.abc import AsyncIterator

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError

from app.core.clock import IClock, SystemClock
from app.core.config import Settings, get_settings
from app.core.database import build_engine, create_session_factory, init_db
from app.core.errors import AppError
from app.modules.auth_and_profile.router import router as auth_router
from app.modules.auth_and_profile.security import SlidingWindowRateLimiter, TokenLRUCache
from app.modules.auth_and_profile.service import AuthProfileService
from app.modules.cart_and_order_core.router import router as cart_order_router
from app.modules.cart_and_order_core.service import (
    CartOrderService,
    ICartOrderService,
    IOrderLifecycleHook,
)
from app.modules.catalog_and_seeder.router import router as catalog_router
from app.modules.catalog_and_seeder.seeder import CatalogSeeder
from app.modules.catalog_and_seeder.service import CatalogService, ICatalogService
from app.modules.genie_agent_runtime.context_hints import (
    ContextHintProvider,
    IContextHintProvider,
)
from app.modules.genie_agent_runtime.llm import ILlmProvider, OpenAICompatibleLlmProvider
from app.modules.genie_agent_runtime.router import router as genie_router
from app.modules.genie_agent_runtime.service import GenieAgentService
from app.modules.group_orders.router import router as group_orders_router
from app.modules.group_orders.service import GroupOrderService
from app.modules.guardrails_and_sanitization.service import GuardrailService, IGuardrailService
from app.modules.order_simulator_and_events.router import router as simulator_router
from app.modules.order_simulator_and_events.service import OrderSimulatorService
from app.modules.twiggy_mcp_server.router import router as mcp_router
from app.modules.twiggy_mcp_server.tools import McpServerDeps, McpToolExecutor
from app.modules.voice_gateway.router import router as voice_router


def create_app(
    *,
    settings: Settings | None = None,
    engine: Engine | None = None,
    clock: IClock | None = None,
    auth_cache: TokenLRUCache | None = None,
    auth_rate_limiter: SlidingWindowRateLimiter | None = None,
    catalog_service: ICatalogService | None = None,
    guardrail_service: IGuardrailService | None = None,
    cart_order_service: ICartOrderService | None = None,
    order_lifecycle_hook: IOrderLifecycleHook | None = None,
    order_simulator: OrderSimulatorService | None = None,
    llm_provider: ILlmProvider | None = None,
    context_hint_provider: IContextHintProvider | None = None,
) -> FastAPI:
    cfg = settings or get_settings()
    db_engine = engine or build_engine(cfg)
    session_factory = create_session_factory(db_engine)

    # Ensure all module models are imported before metadata.create_all
    from app.modules.auth_and_profile import models as _auth_models  # noqa: F401
    from app.modules.catalog_and_seeder import models as _catalog_models  # noqa: F401
    from app.modules.cart_and_order_core import models as _cart_order_models  # noqa: F401
    from app.modules.genie_agent_runtime import models as _genie_models  # noqa: F401
    from app.modules.group_orders import models as _group_models  # noqa: F401

    @asynccontextmanager
    async def lifespan(app_instance: FastAPI) -> AsyncIterator[None]:
        init_db(db_engine)
        if cfg.auto_seed_catalog:
            CatalogSeeder(session_factory).seed_from_files(
                cfg.restaurants_json_path, cfg.dishes_json_path
            )
        app_instance.state.order_simulator.start()
        try:
            yield
        finally:
            app_instance.state.order_simulator.stop()

    app = FastAPI(
        title="Twiggy Commerce & Genie API",
        version="0.1.0",
        lifespan=lifespan,
    )

    clock_impl = clock or SystemClock()
    app.state.settings = cfg
    app.state.engine = db_engine
    app.state.session_factory = session_factory
    app.state.clock = clock_impl
    app.state.auth_service = AuthProfileService(
        session_factory,
        settings=cfg,
        clock=clock_impl,
        cache=auth_cache,
    )
    app.state.auth_rate_limiter = auth_rate_limiter or SlidingWindowRateLimiter(
        max_requests=cfg.auth_rate_limit_per_min,
        window_seconds=60,
    )
    app.state.catalog_service = catalog_service or CatalogService(session_factory)
    app.state.guardrail_service = guardrail_service or GuardrailService()
    sim = order_simulator or OrderSimulatorService(
        session_factory,
        step_ms=cfg.simulator_step_ms,
        clock=clock_impl,
    )
    app.state.order_simulator = sim
    app.state.cart_order_service = cart_order_service or CartOrderService(
        session_factory,
        app.state.catalog_service,
        app.state.guardrail_service,
        lifecycle_hook=order_lifecycle_hook or sim,
        clock=clock_impl,
    )
    app.state.mcp_executor = McpToolExecutor(
        McpServerDeps(
            auth_service=app.state.auth_service,
            catalog_service=app.state.catalog_service,
            guardrail_service=app.state.guardrail_service,
            cart_order_service=app.state.cart_order_service,
        )
    )
    hints_impl = context_hint_provider or ContextHintProvider(
        clock=clock_impl,
        weather_enabled=cfg.weather_enabled,
    )
    llm_impl = llm_provider or OpenAICompatibleLlmProvider(
        provider=cfg.llm_provider,
        api_key=cfg.resolved_llm_api_key,
        model=cfg.llm_model or None,
    )
    app.state.context_hint_provider = hints_impl
    app.state.genie_service = GenieAgentService(
        session_factory=session_factory,
        mcp_executor=app.state.mcp_executor,
        cart_order_service=app.state.cart_order_service,
        llm_provider=llm_impl,
        context_hint_provider=hints_impl,
        clock=clock_impl,
    )
    app.state.group_order_service = GroupOrderService(
        session_factory=session_factory,
        catalog=app.state.catalog_service,
        guardrails=app.state.guardrail_service,
        cart_orders=app.state.cart_order_service,
        clock=clock_impl,
    )

    origins = [o.strip().rstrip("/") for o in cfg.cors_origins.split(",") if o.strip()]
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        max_age=600,
    )

    @app.exception_handler(AppError)
    async def _handle_app_error(_request: Request, exc: AppError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "error_code": exc.code,
                "message": exc.message,
                "details": exc.details,
            },
            headers=exc.headers or None,
        )

    @app.exception_handler(RequestValidationError)
    async def _handle_validation_error(
        _request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=400,
            content={
                "error_code": "VALIDATION_ERROR",
                "message": "Invalid request payload.",
                "details": {"errors": jsonable_encoder(exc.errors())},
            },
        )

    logger = logging.getLogger("twiggy.db")

    @app.exception_handler(SQLAlchemyError)
    async def _handle_db_error(_request: Request, exc: SQLAlchemyError) -> JSONResponse:
        logger.exception("Unhandled database error: %s", exc)
        return JSONResponse(
            status_code=503,
            content={
                "error_code": "SERVICE_UNAVAILABLE",
                "message": "Database temporarily unavailable.",
                "details": {},
            },
        )

    @app.get("/health", tags=["system"])
    def health() -> dict[str, str]:
        return {"status": "ok"}

    app.include_router(auth_router)
    app.include_router(catalog_router)
    app.include_router(cart_order_router)
    app.include_router(simulator_router)
    app.include_router(mcp_router)
    app.include_router(genie_router)
    app.include_router(group_orders_router)
    app.include_router(voice_router)
    return app


app = create_app()
