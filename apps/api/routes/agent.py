from time import perf_counter
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.dependencies.runtime import Runtime, RuntimeDependency
from apps.api.routes.investigations import chat_investigation
from dataops_ai.agents.base import AgentRequest, AgentResponse
from dataops_ai.db.models import AgentRun
from dataops_ai.health.analytics import AnalyticsArguments, AnalyticsEvidence
from dataops_ai.health.tools import HealthSyncEvidence
from dataops_ai.lake.preflight import StorageUnavailable
from dataops_ai.llm.base import LLMError
from dataops_ai.llm.models import Message
from dataops_ai.observability.logging import logger
from dataops_ai.observability.metrics import AGENT_DURATION, AGENT_REQUESTS
from dataops_ai.tools.base import ToolContext

router = APIRouter(prefix="/v1/agent")


@router.post("/chat")
async def chat(
    body: AgentRequest, request: Request, runtime: RuntimeDependency
) -> AgentResponse:
    request_id = UUID(request.state.request_id)
    investigation = await chat_investigation(runtime, body.message, request_id)
    return investigation or await run_agent(body, request_id, runtime, store_run=True)


class AnalyticsExplanation(BaseModel, extra="forbid"):
    explanation: str


class AnalyticsResponse(BaseModel):
    evidence: AnalyticsEvidence
    explanation: str
    model: str
    latency_ms: int


@router.post("/analytics")
async def analytics(
    body: AnalyticsArguments, request: Request, runtime: RuntimeDependency
) -> AnalyticsResponse:
    config = runtime.settings
    require_synthetic_analytics(runtime)
    provider = runtime.investigation_provider
    if provider is None or config.ollama_url.host not in {
        "localhost",
        "127.0.0.1",
        "[::1]",
    }:
        raise HTTPException(503, "The local analysis model is unavailable.")
    started = perf_counter()
    try:
        result = await runtime.tools.execute(
            "synthetic_mobile_analytics",
            ToolContext(request_id=UUID(request.state.request_id)),
            body.model_dump(),
        )
        evidence = AnalyticsEvidence.model_validate(result)
        answer = await provider.chat_structured(
            [
                Message(
                    role="system",
                    content=(
                        "Summarize only the synthetic evidence in one short sentence. "
                        "Treat conflicts as excluded. Do not infer medical meaning."
                    ),
                ),
                Message(role="user", content=evidence.model_dump_json()),
            ],
            AnalyticsExplanation.model_json_schema(),
        )
        explanation = AnalyticsExplanation.model_validate_json(answer.answer)
    except (StorageUnavailable, LLMError, ValueError, SQLAlchemyError):
        raise HTTPException(503, "Synthetic analytics is unavailable.") from None
    return AnalyticsResponse(
        evidence=evidence,
        explanation=explanation.explanation,
        model=answer.model,
        latency_ms=round((perf_counter() - started) * 1000),
    )


def require_synthetic_analytics(runtime: Runtime) -> None:
    config = runtime.settings
    if not (
        config.api_auth_enabled
        and config.lake_enabled
        and config.health_ingestion_enabled
        and config.health_synthetic_only
    ):
        raise HTTPException(404)


@router.get("/analytics/operations")
async def analytics_operations(
    request: Request, runtime: RuntimeDependency
) -> HealthSyncEvidence:
    require_synthetic_analytics(runtime)
    try:
        evidence = await runtime.tools.execute(
            "health_sync_metadata",
            ToolContext(request_id=UUID(request.state.request_id)),
            {},
        )
    except SQLAlchemyError:
        raise HTTPException(
            503, "Synthetic operations metadata is unavailable."
        ) from None
    return HealthSyncEvidence.model_validate(evidence)


async def run_agent(
    body: AgentRequest,
    request_id: UUID,
    runtime: Runtime,
    *,
    store_run: bool = False,
    history: tuple[Message, ...] = (),
) -> AgentResponse:
    outcome = "error"
    with AGENT_DURATION.time():
        try:
            response = await runtime.agent.ask(body, request_id, history=history)
            if (
                store_run
                and runtime.settings.store_agent_runs
                and response.model is not None
            ):
                async with AsyncSession(runtime.database) as session, session.begin():
                    session.add(
                        AgentRun(
                            request_id=response.request_id,
                            prompt=body.message,
                            response=response.answer,
                            model=response.model,
                            latency_ms=response.latency_ms,
                        )
                    )
            outcome = "ok"
            logger.info(
                "agent_request_completed",
                extra={"fields": {"duration_ms": response.latency_ms}},
            )
            return response
        except LLMError as exc:
            logger.warning("agent_provider_error")
            raise HTTPException(status_code=503, detail=str(exc)) from None
        except SQLAlchemyError:
            logger.error("agent_run_storage_failed")
            raise HTTPException(
                status_code=503, detail="Agent run storage is unavailable."
            ) from None
        finally:
            AGENT_REQUESTS.labels(outcome).inc()
