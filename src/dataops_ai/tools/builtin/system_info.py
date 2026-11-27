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
        description=(
            "Read the DataOps host's identity and runtime "
            "(hostname, operating system, CPU architecture, Python version)"
        ),
        risk_level=RiskLevel.READ_ONLY,
        scope="LOCAL_RUNTIME",
        data_available=(
            "hostname",
            "operating_system",
            "architecture",
            "python_version",
        ),
    )
    arguments_model = NoArguments

    async def execute(self, context: ToolContext, arguments: NoArguments) -> SystemInfo:
        return SystemInfo(
            hostname=platform.node(),
            operating_system=platform.system(),
            architecture=platform.machine(),
            python_version=platform.python_version(),
        )
