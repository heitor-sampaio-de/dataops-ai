from uuid import UUID

from fastapi import APIRouter, HTTPException, Request
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.dependencies.runtime import Runtime, RuntimeDependency
from apps.api.routes.investigations import chat_investigation
from dataops_ai.agents.base import AgentRequest, AgentResponse
from dataops_ai.db.models import AgentRun
from dataops_ai.llm.base import LLMError
from dataops_ai.llm.models import Message
from dataops_ai.observability.logging import logger
from dataops_ai.observability.metrics import AGENT_DURATION, AGENT_REQUESTS

router = APIRouter(prefix="/v1/agent")


@router.post("/chat")
async def chat(
    body: AgentRequest, request: Request, runtime: RuntimeDependency
) -> AgentResponse:
    request_id = UUID(request.state.request_id)
    investigation = await chat_investigation(runtime, body.message, request_id)
    return investigation or await run_agent(body, request_id, runtime, store_run=True)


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
