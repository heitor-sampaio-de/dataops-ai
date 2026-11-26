from uuid import UUID

from fastapi import APIRouter, Request

from apps.api.dependencies.runtime import RuntimeDependency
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
