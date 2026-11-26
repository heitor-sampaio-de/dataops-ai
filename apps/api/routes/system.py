from uuid import UUID

from fastapi import APIRouter, Request
from pydantic import BaseModel

from apps.api.dependencies.runtime import RuntimeDependency
from apps.api.routes.health import probe_dependencies
from dataops_ai.tools.base import ToolContext, ToolSpec
from dataops_ai.tools.builtin.system_info import SystemInfo

router = APIRouter(prefix="/v1")


@router.get("/system/info")
async def system_info(request: Request, runtime: RuntimeDependency) -> SystemInfo:
    context = ToolContext(request_id=UUID(request.state.request_id))
    result = await runtime.tools.execute("system_info", context, {})
    return SystemInfo.model_validate(result)


@router.get("/tools")
async def tools(runtime: RuntimeDependency) -> list[ToolSpec]:
    return runtime.tools.list()


class RuntimeStatus(BaseModel):
    status: str
    api: str
    database: str
    llm: str
    model: str | None
    hostname: str
    architecture: str


@router.get("/status")
async def status(request: Request, runtime: RuntimeDependency) -> RuntimeStatus:
    database, llm = await probe_dependencies(runtime)
    info = await system_info(request, runtime)
    return RuntimeStatus(
        status="healthy" if database == llm == "ok" else "degraded",
        api="healthy",
        database="healthy" if database == "ok" else database,
        llm="healthy" if llm == "ok" else llm,
        model=(runtime.settings.ollama_model.strip() or None)
        if runtime.settings.llm_provider == "ollama"
        else None,
        hostname=info.hostname,
        architecture=info.architecture,
    )
