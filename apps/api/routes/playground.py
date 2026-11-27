from typing import Any
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request

from apps.api.dependencies.runtime import Runtime, RuntimeDependency
from dataops_ai.llm.base import LLMUnavailable
from dataops_ai.playground.tools import DagName, Observation
from dataops_ai.tools.base import ToolContext

router = APIRouter(prefix="/v1/playground")


async def inspect(
    runtime: Runtime, request: Request, name: str, arguments: dict[str, str]
) -> Any:
    if not runtime.settings.playground_enabled:
        raise HTTPException(404, "The Playground is disabled.")
    try:
        result = await runtime.tools.execute(
            name, ToolContext(request_id=UUID(request.state.request_id)), arguments
        )
    except LLMUnavailable as exc:
        raise HTTPException(503, str(exc)) from None
    return Observation.model_validate(result).data


@router.get("/dags")
async def dags(request: Request, runtime: RuntimeDependency) -> Any:
    return await inspect(runtime, request, "airflow_list_dags", {})


@router.get("/status")
async def status(request: Request, runtime: RuntimeDependency) -> dict[str, Any]:
    return {
        "dags": await dags(request, runtime),
        "schemas": await inspect(runtime, request, "postgres_list_schemas", {}),
    }


@router.get("/dags/{dag_id}/latest")
async def latest(dag_id: DagName, request: Request, runtime: RuntimeDependency) -> Any:
    return await inspect(
        runtime, request, "airflow_get_task_instances", {"dag_id": dag_id}
    )
