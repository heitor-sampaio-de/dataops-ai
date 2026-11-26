import platform

from pydantic import BaseModel

from dataops_ai.approvals.models import RiskLevel
from dataops_ai.tools.base import NoArguments, Tool, ToolContext, ToolSpec


class SystemInfo(BaseModel):
    hostname: str
    operating_system: str
    architecture: str
    python_version: str


class SystemInfoTool(Tool[NoArguments]):
    spec = ToolSpec(
        name="system_info",
        description="Report basic host information",
        risk_level=RiskLevel.READ_ONLY,
    )
    arguments_model = NoArguments

    async def execute(self, context: ToolContext, arguments: NoArguments) -> SystemInfo:
        return SystemInfo(
            hostname=platform.node(),
            operating_system=platform.system(),
            architecture=platform.machine(),
            python_version=platform.python_version(),
        )
