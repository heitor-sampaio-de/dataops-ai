from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from re import fullmatch
from time import perf_counter
from uuid import uuid4

import httpx
from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError
from starlette.middleware.cors import CORSMiddleware

from apps.api.dependencies.auth import Security
from apps.api.dependencies.limits import MAX_BODY_BYTES, BodyLimit
from apps.api.dependencies.runtime import Runtime
from apps.api.routes import (
    agent,
    auth,
    chat,
    health,
    health_ingestion,
    investigations,
    memory,
    playground,
    system,
    web,
)
from dataops_ai.agents.baseline_planner import BaselinePlanner
from dataops_ai.agents.dataops_agent import DataOpsAgent
from dataops_ai.config.settings import Settings
from dataops_ai.db.session import create_engine
from dataops_ai.health.analytics import MobileAnalyticsTool
from dataops_ai.health.tools import HealthSyncMetadataTool
from dataops_ai.lake.tools import LakeMetadataTool
from dataops_ai.llm.base import LLMConfigurationError
from dataops_ai.llm.models import LLMResponse, Message
from dataops_ai.llm.ollama import OllamaProvider
from dataops_ai.observability.logging import configure_logging, logger
from dataops_ai.observability.tracing import request_id
from dataops_ai.playground.tools import register_playground
from dataops_ai.tools.builtin.current_time import CurrentTimeTool
from dataops_ai.tools.builtin.system_info import SystemInfoTool
from dataops_ai.tools.registry import ToolRegistry


class UnsupportedProvider:
    async def readiness(self) -> str:
        return "unsupported"

    async def chat(
        self, messages: list[Message], *, temperature: float = 0.1
    ) -> LLMResponse:
        raise LLMConfigurationError(
            "Set DATAOPS_LLM_PROVIDER=ollama to use the installed adapter."
        )


def create_app(settings: Settings | None = None) -> FastAPI:
    config = settings if settings is not None else Settings()
    security = Security()

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        configure_logging()
        database = create_engine(config)
        tools = ToolRegistry()
        tools.register(SystemInfoTool())
        tools.register(CurrentTimeTool())
        if config.playground_enabled:
            register_playground(tools, config)
        if config.lake_enabled:
            tools.register(LakeMetadataTool(config, database))
        if config.health_ingestion_enabled:
            tools.register(HealthSyncMetadataTool(database))
            if config.lake_enabled and config.health_synthetic_only:
                tools.register(MobileAnalyticsTool(config))
        try:
            async with httpx.AsyncClient(
                base_url=str(config.ollama_url),
                timeout=httpx.Timeout(config.llm_timeout_seconds, connect=2.0),
                trust_env=False,
            ) as client:
                provider = (
                    OllamaProvider(
                        client, config.ollama_model, config.llm_timeout_seconds
                    )
                    if config.llm_provider == "ollama"
                    else UnsupportedProvider()
                )
                application.state.runtime = Runtime(
                    config,
                    database,
                    DataOpsAgent(
                        provider,
                        tools,
                        BaselinePlanner(provider)
                        if isinstance(provider, OllamaProvider)
                        else None,
                        playground_enabled=config.playground_enabled,
                    ),
                    tools,
                    provider.readiness,
                    provider if isinstance(provider, OllamaProvider) else None,
                )
                yield
        finally:
            await database.dispose()

    application = FastAPI(
        title="DataOps AI",
        version="0.1.0",
        lifespan=lifespan,
        docs_url=None if config.api_auth_enabled else "/docs",
        redoc_url=None,
    )
    application.state.security = security
    application.add_middleware(
        BodyLimit,
        health_batch_limit=(
            config.health_batch_max_bytes
            if config.health_ingestion_enabled
            else MAX_BODY_BYTES
        ),
    )

    @application.middleware("http")
    async def correlate(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        correlation_id = uuid4()
        request.state.request_id = str(correlation_id)
        token = request_id.set(correlation_id)
        start = perf_counter()
        try:
            try:
                path = request.url.path
                preflight = (
                    request.method == "OPTIONS"
                    and "access-control-request-method" in (request.headers)
                )
                denied = None if preflight else security.authorize(request, config)
                chat_request = request.method == "POST" and (
                    path.rstrip("/")
                    in {"/v1/agent/chat", "/v1/agent/analytics", "/v1/investigations"}
                    or fullmatch(r"/v1/chat/sessions/[^/]+/messages/?", path)
                    is not None
                )
                if denied is None and chat_request and not security.chat.allow():
                    denied = security.limited("chat")
                response = denied if denied is not None else await call_next(request)
                if request.url.path.startswith(("/v1/", "/api/v1/health/")):
                    response.headers["Cache-Control"] = "no-store"
            except Exception as exc:
                logger.error(
                    "http_request_failed",
                    extra={"fields": {"error_type": type(exc).__name__}},
                )
                response = JSONResponse(
                    {"detail": "Internal server error."}, status_code=500
                )
            response.headers["X-Content-Type-Options"] = "nosniff"
            response.headers["Referrer-Policy"] = "no-referrer"
            response.headers["Permissions-Policy"] = (
                "camera=(), microphone=(), geolocation=()"
            )
            response.headers["X-Frame-Options"] = "DENY"
            if request.url.path != "/docs" or config.api_auth_enabled:
                response.headers.setdefault(
                    "Content-Security-Policy",
                    "default-src 'none'; frame-ancestors 'none'",
                )
            response.headers["X-Request-ID"] = str(correlation_id)
            route = request.scope.get("route")
            logger.info(
                "http_request_completed",
                extra={
                    "fields": {
                        "method": request.method,
                        "route": getattr(route, "path", None),
                        "status_code": response.status_code,
                        "duration_ms": round((perf_counter() - start) * 1000),
                    }
                },
            )
            return response
        finally:
            request_id.reset(token)

    @application.exception_handler(RequestValidationError)
    async def invalid_request(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        return JSONResponse(
            {
                "detail": [
                    {
                        "loc": ("body",)
                        if error["type"] == "extra_forbidden"
                        else error["loc"],
                        "type": error["type"],
                    }
                    for error in exc.errors()
                ]
            },
            status_code=422,
        )

    @application.exception_handler(SQLAlchemyError)
    async def unavailable_storage(
        request: Request, exc: SQLAlchemyError
    ) -> JSONResponse:
        logger.warning("storage_unavailable")
        return JSONResponse({"detail": "Storage is unavailable."}, status_code=503)

    if config.cors_origins:
        application.add_middleware(
            CORSMiddleware,
            allow_origins=config.cors_origins,
            allow_methods=["GET", "POST", "DELETE"],
            allow_headers=[
                "Authorization",
                "Content-Type",
                "Idempotency-Key",
                "X-Payload-SHA256",
            ],
        )
    application.include_router(auth.router)
    application.include_router(health.router)
    application.include_router(health_ingestion.router)
    application.include_router(system.router)
    application.include_router(agent.router)
    application.include_router(chat.router)
    application.include_router(playground.router)
    application.include_router(investigations.router)
    application.include_router(memory.router)
    application.include_router(web.router)
    return application


def create_stable_app() -> FastAPI:
    # The persistent launcher targets this app. Only the disposable entry
    # point supplies an explicitly enabled mobile-ingestion configuration.
    return create_app(
        Settings(health_ingestion_enabled=False, lake_storage_profile="external")
    )


app = create_stable_app()
