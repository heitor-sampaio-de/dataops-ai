import asyncio
from typing import Literal

from fastapi import APIRouter, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from pydantic import BaseModel

from apps.api.dependencies.runtime import Runtime, RuntimeDependency
from dataops_ai.db.session import database_readiness
from dataops_ai.lake.operations import require_storage
from dataops_ai.lake.preflight import StorageUnavailable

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
    dependencies = {"database": database, runtime.settings.llm_provider: provider}
    if runtime.settings.lake_enabled:
        try:
            await asyncio.to_thread(require_storage, runtime.settings)
        except StorageUnavailable as exc:
            dependencies["lake_storage"] = exc.code
        else:
            dependencies["lake_storage"] = "ok"
    status: Literal["ok", "degraded"] = (
        "ok" if all(value == "ok" for value in dependencies.values()) else "degraded"
    )
    if status == "degraded":
        response.status_code = 503
    return Readiness(
        status=status,
        dependencies=dependencies,
    )


@router.get("/metrics", include_in_schema=False)
async def metrics() -> Response:
    return Response(generate_latest(), headers={"content-type": CONTENT_TYPE_LATEST})
