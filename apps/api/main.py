from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from time import perf_counter
from uuid import uuid4

import httpx
from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from apps.api.dependencies.runtime import Runtime
from apps.api.routes import agent, health, system
from dataops_ai.agents.dataops_agent import DataOpsAgent
from dataops_ai.config.settings import Settings
from dataops_ai.db.session import create_engine
from dataops_ai.llm.base import LLMConfigurationError
from dataops_ai.llm.models import LLMResponse, Message
from dataops_ai.llm.ollama import OllamaProvider
from dataops_ai.observability.logging import configure_logging, logger
from dataops_ai.observability.tracing import request_id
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
    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        config = settings if settings is not None else Settings()
        configure_logging()
        database = create_engine(config)
        tools = ToolRegistry()
        tools.register(SystemInfoTool())
        tools.register(CurrentTimeTool())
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
                    DataOpsAgent(provider, tools),
                    tools,
                    provider.readiness,
                )
                yield
        finally:
            await database.dispose()

    application = FastAPI(title="DataOps AI", version="0.1.0", lifespan=lifespan)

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
                response = await call_next(request)
            except Exception as exc:
                logger.error(
                    "http_request_failed",
                    extra={"fields": {"error_type": type(exc).__name__}},
                )
                response = JSONResponse(
                    {"detail": "Internal server error."}, status_code=500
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
                    {"loc": error["loc"], "type": error["type"]}
                    for error in exc.errors()
                ]
            },
            status_code=422,
        )

    application.include_router(health.router)
    application.include_router(system.router)
    application.include_router(agent.router)
    return application


app = create_app()
