import re
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request
from sqlalchemy.exc import SQLAlchemyError

from apps.api.dependencies.auth import bearer_matches
from apps.api.dependencies.runtime import Runtime, RuntimeDependency
from dataops_ai.investigations.presentation import PORTUGUESE
from dataops_ai.investigations.store import InvestigationStore
from dataops_ai.memory.models import Confirmation, HistoricalIncident, Occurrence
from dataops_ai.memory.store import EVENTS, MemoryStore
from dataops_ai.observability.logging import logger
from dataops_ai.playground.routing import DAG

router = APIRouter(prefix="/v1/memory")
HISTORY = re.compile(
    r"já aconteceu|quantas vezes|última ocorrência|mais recorrentes|padrão nas falhas|"
    r"resolvid[oa] anteriormente|seen this failure before|most recurring|"
    r"related to a previous incident|last occurrence|resolved previously",
    re.I,
)
GENERAL = re.compile(r"mais recorrentes|most recurring|padrão nas falhas", re.I)
PT_HISTORY = re.compile(
    r"ocorrência|recorrentes|padrão|resolvid[oa]|quantas|aconteceu", re.I
)


def store(runtime: Runtime) -> MemoryStore:
    if not runtime.settings.memory_enabled:
        raise HTTPException(404, "Incident memory is disabled.")
    return MemoryStore(runtime.database, runtime.settings)


def require_operator(request: Request, runtime: Runtime) -> None:
    if not runtime.settings.api_auth_enabled or not bearer_matches(
        request, runtime.settings
    ):
        raise HTTPException(403, "Operator bearer authentication required.")


@router.get("/incidents")
async def history(runtime: RuntimeDependency) -> list[HistoricalIncident]:
    return await store(runtime).history()


@router.get("/incidents/{incident_id}/timeline")
async def timeline(incident_id: UUID, runtime: RuntimeDependency) -> list[Occurrence]:
    result = await store(runtime).timeline(incident_id)
    if result is None:
        raise HTTPException(404, "Incident not found.")
    return result


@router.get("/investigations/{investigation_id}")
async def related(
    investigation_id: UUID, runtime: RuntimeDependency
) -> list[HistoricalIncident]:
    memory = store(runtime)
    report = await InvestigationStore(runtime.database).get(investigation_id)
    if report is None:
        raise HTTPException(404, "Investigation not found.")
    return await memory.related(report)


@router.put("/incidents/{incident_id}/confirmation", status_code=204)
async def confirm(
    incident_id: UUID, body: Confirmation, request: Request, runtime: RuntimeDependency
) -> None:
    require_operator(request, runtime)
    if not await store(runtime).confirm(incident_id, body):
        raise HTTPException(404, "Incident not found.")
    audit(request, "confirmed", incident_id)


@router.delete("/incidents/{incident_id}", status_code=204)
async def remove(
    incident_id: UUID, request: Request, runtime: RuntimeDependency
) -> None:
    require_operator(request, runtime)
    if not await store(runtime).remove(incident_id):
        raise HTTPException(404, "Incident not found.")
    audit(request, "deleted", incident_id)


@router.post("/retention", status_code=204)
async def prune(request: Request, runtime: RuntimeDependency) -> None:
    require_operator(request, runtime)
    await store(runtime).prune()
    audit(request, "retention")


def audit(request: Request, action: str, incident_id: UUID | None = None) -> None:
    logger.info(
        "incident_memory_operator",
        extra={
            "fields": {
                "request_id": request.state.request_id,
                "action": action,
                "incident_id": str(incident_id) if incident_id else None,
            }
        },
    )


def historical_lines(items: list[HistoricalIncident], portuguese: bool) -> list[str]:
    return [
        (
            f"{item.dag_id} / {item.task_id} · {item.category} · "
            f"{item.occurrence_count} ocorrência(s) · "
            f"última em {item.last_seen.isoformat()} · "
            f"ID {item.incident_id} · {item.resolution or 'resolução não confirmada'}"
            if portuguese
            else f"{item.dag_id} / {item.task_id} · {item.category} · "
            f"{item.occurrence_count} occurrence(s) · "
            f"last at {item.last_seen.isoformat()} · "
            f"ID {item.incident_id} · {item.resolution or 'resolution unconfirmed'}"
        )
        for item in items
    ]


async def answer_history(
    runtime: Runtime,
    query: str,
    session_id: UUID | None,
) -> str | None:
    if not runtime.settings.memory_enabled or not HISTORY.search(query):
        return None
    portuguese = bool(PORTUGUESE.search(query) or PT_HISTORY.search(query))
    memory = store(runtime)
    dag = DAG.search(query.casefold())
    try:
        prior = (
            await InvestigationStore(runtime.database).list(session_id)
            if session_id
            and (not GENERAL.search(query) or "padrão" in query.casefold())
            else []
        )
        if GENERAL.search(query):
            target = dag[1] if dag else prior[0].dag_id if prior else None
            items = (
                []
                if "padrão" in query.casefold() and not target
                else (await memory.history(target))
            )
        else:
            if prior and (dag is None or prior[0].dag_id == dag[1]):
                items = await memory.related(prior[0])
            else:
                items = await memory.history(dag[1]) if dag else []
    except SQLAlchemyError:
        EVENTS.labels("chat_error").inc()
        return (
            "A memória operacional está indisponível no momento."
            if portuguese
            else "Incident memory is currently unavailable."
        )
    if not items:
        return (
            "Não encontrei incidentes históricos relevantes no contexto atual."
            if portuguese
            else "I found no relevant historical incidents in this context."
        )
    title = "Histórico operacional" if portuguese else "Operational history"
    return (
        title
        + "\n"
        + "\n".join("• " + line for line in historical_lines(items, portuguese))
    )
