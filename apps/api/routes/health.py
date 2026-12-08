import asyncio
import os
from typing import Literal

from fastapi import APIRouter, HTTPException, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from pydantic import BaseModel

from apps.api.dependencies.runtime import Runtime, RuntimeDependency
from dataops_ai.db.session import database_readiness
from dataops_ai.lake.operations import require_storage
from dataops_ai.lake.preflight import StorageUnavailable
from dataops_ai.lake.r2 import qualification_state
from dataops_ai.resilience import diagnostic

router = APIRouter()


class Readiness(BaseModel):
    status: Literal["ok", "degraded"]
    dependencies: dict[str, str]


@router.get("/v1/resilience")
async def resilience(runtime: RuntimeDependency) -> dict[str, str | bool]:
    if not runtime.settings.api_auth_enabled:
        raise HTTPException(status_code=404)
    return await asyncio.to_thread(resilience_diagnostics, runtime)


def resilience_diagnostics(runtime: Runtime) -> dict[str, str | bool]:
    installed = diagnostic()
    if (
        not runtime.settings.lake_enabled
        or os.environ.get("DATAOPS_LAKE_BACKEND") != "r2"
    ):
        return installed
    try:
        state_dir = qualification_state(runtime.settings)
    except StorageUnavailable as exc:
        return {
            **installed,
            "storage_provider": "r2",
            "circuit": "MAINTENANCE" if exc.code == "MAINTENANCE_ACTIVE" else "OPEN",
            "failure_code": exc.code,
        }
    return {
        **diagnostic(state_dir),
        "model_store": installed.get("model_store", "primary"),
        "storage_provider": "r2",
    }


@router.get("/v1/readiness/storage")
async def storage_ready(response: Response, runtime: RuntimeDependency) -> Readiness:
    if not runtime.settings.api_auth_enabled:
        raise HTTPException(status_code=404)
    status = await storage_status(runtime)
    if status not in ("ok", "disabled"):
        response.status_code = 503
    return Readiness(
        status="ok" if response.status_code != 503 else "degraded",
        dependencies={"lake_storage": status},
    )


async def storage_status(runtime: Runtime) -> str:
    if not runtime.settings.lake_enabled:
        return "disabled"
    try:
        await asyncio.to_thread(require_storage, runtime.settings)
    except StorageUnavailable as exc:
        return exc.code
    return "ok"


@router.get("/v1/readiness/core")
async def core_ready(response: Response, runtime: RuntimeDependency) -> Readiness:
    database = await database_readiness(runtime.database)
    if database != "ok":
        response.status_code = 503
    return Readiness(
        status="ok" if database == "ok" else "degraded",
        dependencies={"database": database},
    )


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
        dependencies["lake_storage"] = await storage_status(runtime)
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
