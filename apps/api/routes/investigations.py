import re
from datetime import UTC, datetime
from time import perf_counter
from typing import cast
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request
from sqlalchemy.exc import SQLAlchemyError

from apps.api.dependencies.runtime import Runtime, RuntimeDependency
from apps.api.routes.memory import answer_history
from dataops_ai.agents.base import AgentResponse
from dataops_ai.investigations.models import (
    Evidence,
    InvestigationRequest,
    InvestigationResult,
    LakeDag,
)
from dataops_ai.investigations.presentation import (
    PORTUGUESE,
    InvestigationPresentation,
    present,
)
from dataops_ai.investigations.service import investigate
from dataops_ai.investigations.store import InvestigationStore
from dataops_ai.lake.rca import report as lake_report
from dataops_ai.lake.tools import LakeArguments, LakeMetadataTool
from dataops_ai.llm.models import Message
from dataops_ai.memory.models import HistoricalIncident
from dataops_ai.memory.store import EVENTS, RCA_LATENCY, MemoryStore
from dataops_ai.observability.logging import logger
from dataops_ai.playground.routing import DAG, RUN
from dataops_ai.playground.tools import DagName
from dataops_ai.tools.base import ToolContext

router = APIRouter(prefix="/v1/investigations")
INTENT = re.compile(
    r"\b(investigat\w*|investigue|root cause|rca|causa raiz|por que|por quê|why|"
    r"what caused|what happened|o que aconteceu)\b",
    re.I,
)
REFERENCE = re.compile(
    r"\b(run|dag|pipeline|failure|fail\w*|execução|falh\w*|caiu|quebrou)\b",
    re.I,
)
INCIDENT_REFERENCE = re.compile(
    r"\b(fail\w*|falh\w*|caiu|quebrou|this|that|ess[ae]|est[ae]|latest|últim[ao])\b",
    re.I,
)
SUCCESSFUL = re.compile(r"latest successful|última execução bem-sucedida", re.I)
FOLLOW_UP = re.compile(
    r"which task|what evidence|show.*evidence|which column|what changed|"
    r"what should i do next|"
    r"qual (?:task|tarefa|(?:era a |foi a )?coluna)|evidências|o que mudou|"
    r"o que devo fazer|o que (?:você )?recomenda fazer",
    re.I,
)


async def execute(
    body: InvestigationRequest,
    request_id: UUID,
    runtime: Runtime,
    session_id: UUID | None = None,
) -> InvestigationResult:
    if body.dag_id in (
        "personal_health_ingestion",
        "personal_health_silver",
        "personal_health_gold",
        "personal_health_data_quality",
        "mobile_health_ingestion",
        "mobile_health_silver",
        "mobile_health_gold",
    ):
        if not runtime.settings.lake_enabled:
            raise HTTPException(404, "The synthetic lake is disabled.")
        if body.run_id is not None or body.incident_id is not None:
            raise HTTPException(422, "Synthetic lake RCA uses the latest catalog run.")
        dataset = LakeArguments.model_validate(
            {
                "dataset": {
                    "personal_health_ingestion": "personal_health_bronze",
                    "personal_health_silver": "personal_health_silver",
                    "personal_health_gold": "personal_health_gold",
                    "personal_health_data_quality": "personal_health_gold",
                    "mobile_health_ingestion": "mobile_health_bronze",
                    "mobile_health_silver": "mobile_health_silver",
                    "mobile_health_gold": "mobile_health_gold",
                }[body.dag_id]
            }
        )
        observation = await LakeMetadataTool(
            runtime.settings,
            runtime.database,
        ).execute(ToolContext(request_id=request_id), dataset)
        result = lake_report(cast(LakeDag, body.dag_id), request_id, observation)
        if runtime.settings.memory_enabled:
            result.historical_incidents = await MemoryStore(
                runtime.database, runtime.settings
            ).related(result)
        await InvestigationStore(runtime.database).save(
            result, session_id, runtime.settings
        )
        return result
    if not runtime.settings.playground_enabled:
        raise HTTPException(404, "The Playground is disabled.")
    dag_match = DAG.search(body.query.casefold())
    dag_id = cast(DagName | None, body.dag_id) or (
        cast(DagName, dag_match[1]) if dag_match else None
    )
    if dag_id is None:
        raise HTTPException(422, "Specify a Playground DAG.")
    run_match = RUN.search(body.query)
    store = InvestigationStore(runtime.database)
    if body.incident_id and not await store.incident_exists(body.incident_id):
        raise HTTPException(404, "Incident not found.")

    async def retrieve(report: InvestigationResult) -> list[HistoricalIncident]:
        try:
            matches = await MemoryStore(runtime.database, runtime.settings).related(
                report
            )
        except SQLAlchemyError:
            EVENTS.labels("retrieval_error").inc()
            return []
        logger.info(
            "incident_memory_retrieved",
            extra={
                "fields": {
                    "request_id": str(report.request_id),
                    "investigation_id": str(report.investigation_id),
                    "related_count": len(matches),
                }
            },
        )
        return matches

    start = perf_counter()
    result = await investigate(
        runtime.tools,
        runtime.settings,
        runtime.investigation_provider,
        request_id,
        dag_id,
        run_id=body.run_id or (run_match[1] if run_match else None),
        successful=bool(SUCCESSFUL.search(body.query)),
        incident_id=body.incident_id,
        historian=retrieve if runtime.settings.memory_enabled else None,
    )
    await store.save(result, session_id, runtime.settings)
    RCA_LATENCY.labels(
        "enabled" if runtime.settings.memory_enabled else "disabled"
    ).observe(perf_counter() - start)
    return result


async def chat_investigation(
    runtime: Runtime,
    query: str,
    request_id: UUID,
    *,
    context: tuple[Message, ...] = (),
    session_id: UUID | None = None,
) -> AgentResponse | None:
    historical = await answer_history(runtime, query, session_id)
    if historical is not None:
        return AgentResponse(
            request_id=request_id,
            answer=historical,
            model=None,
            tools_called=[],
            latency_ms=0,
            timestamp=datetime.now(UTC),
        )
    if not runtime.settings.playground_enabled:
        return None
    dag = DAG.search(query.casefold())
    intent = bool(
        INTENT.search(query)
        and (dag or (REFERENCE.search(query) and INCIDENT_REFERENCE.search(query)))
    )
    follow_up = bool(session_id and FOLLOW_UP.search(query) and not dag)
    if not intent and not follow_up:
        return None
    prior = (
        await InvestigationStore(runtime.database).list(session_id)
        if session_id and not dag
        else []
    )
    anchor_run = None
    if dag is None:
        for message in reversed(context):
            if message.role == "user" and (
                dag := DAG.search(message.content.casefold())
            ):
                anchor_run = RUN.search(message.content)
                break
    now = datetime.now(UTC)
    current_run = RUN.search(query)
    if (
        prior
        and not re.search(r"\b(latest|últim[ao])\b", query, re.I)
        and not current_run
        and not SUCCESSFUL.search(query)
        and (dag is None or dag[1] == prior[0].dag_id)
        and (anchor_run is None or anchor_run[1] == prior[0].run_id)
    ):
        presentation = present(prior[0], query)
        return AgentResponse(
            request_id=request_id,
            timestamp=now,
            answer=presentation.answer,
            investigation=presentation,
            model=None,
            tools_called=[],
            latency_ms=0,
        )
    if not intent or dag is None:
        if intent and REFERENCE.search(query):
            return AgentResponse(
                request_id=request_id,
                timestamp=now,
                model=None,
                tools_called=[],
                latency_ms=0,
                answer=(
                    "Qual DAG ou execução devo investigar?"
                    if PORTUGUESE.search(query)
                    else "Which DAG or run should I investigate?"
                ),
            )
        return None
    selected_run = current_run or (anchor_run if not SUCCESSFUL.search(query) else None)
    report = await execute(
        InvestigationRequest(
            query=query,
            dag_id=cast(DagName, dag[1]),
            run_id=selected_run[1] if selected_run else None,
        ),
        request_id,
        runtime,
        session_id,
    )
    presentation = present(report, query)
    return AgentResponse(
        request_id=request_id,
        timestamp=now,
        answer=presentation.answer,
        investigation=presentation,
        model=None,
        tools_called=list(
            dict.fromkeys(step.tool for step in report.steps if step.outcome == "OK")
        ),
        latency_ms=round((datetime.now(UTC) - now).total_seconds() * 1000),
    )


@router.post("", status_code=201)
async def create(
    body: InvestigationRequest, request: Request, runtime: RuntimeDependency
) -> InvestigationResult:
    return await execute(body, UUID(request.state.request_id), runtime)


@router.get("")
async def list_reports(runtime: RuntimeDependency) -> list[InvestigationResult]:
    return await InvestigationStore(runtime.database).list()


@router.get("/{investigation_id}")
async def detail(
    investigation_id: UUID, runtime: RuntimeDependency
) -> InvestigationResult:
    result = await InvestigationStore(runtime.database).get(investigation_id)
    if result is None:
        raise HTTPException(404, "Investigation not found.")
    return result


@router.get("/{investigation_id}/evidence")
async def evidence(
    investigation_id: UUID, runtime: RuntimeDependency
) -> list[Evidence]:
    return (await detail(investigation_id, runtime)).evidence


@router.get("/{investigation_id}/presentation")
async def presentation(
    investigation_id: UUID,
    runtime: RuntimeDependency,
    language: str = "en",
) -> InvestigationPresentation:
    return present(
        await detail(investigation_id, runtime),
        "por que" if language == "pt" else "",
    )
