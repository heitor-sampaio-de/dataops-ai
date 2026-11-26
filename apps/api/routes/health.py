import asyncio
from typing import Literal

from fastapi import APIRouter, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from pydantic import BaseModel

from apps.api.dependencies.runtime import Runtime, RuntimeDependency
from dataops_ai.db.session import database_readiness

router = APIRouter()


class Readiness(BaseModel):
    status: Literal["ok", "degraded"]
    dependencies: dict[str, str]


@router.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


async def probe_dependencies(runtime: Runtime) -> tuple[str, str]:
    database, provider = await asyncio.gather(
        database_readiness(runtime.database), runtime.provider_readiness()
    )
    return database, provider


@router.get("/ready", responses={503: {"model": Readiness}})
async def ready(response: Response, runtime: RuntimeDependency) -> Readiness:
    database, provider = await probe_dependencies(runtime)
    status: Literal["ok", "degraded"] = (
        "ok" if database == provider == "ok" else "degraded"
    )
    if status == "degraded":
        response.status_code = 503
    return Readiness(
        status=status,
        dependencies={"database": database, runtime.settings.llm_provider: provider},
    )


@router.get("/metrics", include_in_schema=False)
async def metrics() -> Response:
    return Response(generate_latest(), headers={"content-type": CONTENT_TYPE_LATEST})
