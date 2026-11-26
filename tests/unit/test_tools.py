import asyncio
from uuid import uuid4

import pytest
from pydantic import ValidationError

from dataops_ai.approvals.models import RiskLevel
from dataops_ai.approvals.service import ApprovalRequired
from dataops_ai.tools.base import NoArguments, Tool, ToolContext, ToolSpec
from dataops_ai.tools.builtin.current_time import CurrentTimeTool
from dataops_ai.tools.builtin.system_info import SystemInfoTool
from dataops_ai.tools.registry import ToolRegistry


def test_registry_and_system_info() -> None:
    registry = ToolRegistry()
    registry.register(SystemInfoTool())
    registry.register(CurrentTimeTool())
    assert {spec.name for spec in registry.list()} == {"system_info", "current_time"}
    assert all(spec.risk_level is RiskLevel.READ_ONLY for spec in registry.list())
    with pytest.raises(ValueError, match="already registered"):
        registry.register(SystemInfoTool())
    context = ToolContext(request_id=uuid4())
    result = asyncio.run(registry.execute("system_info", context, {}))
    assert set(result.model_dump()) == {
        "hostname",
        "operating_system",
        "architecture",
        "python_version",
    }
    assert all(result.model_dump().values())
    with pytest.raises(ValidationError):
        asyncio.run(registry.execute("system_info", context, {"command": "anything"}))


@pytest.mark.parametrize(
    "risk", [risk for risk in RiskLevel if risk is not RiskLevel.READ_ONLY]
)
def test_write_tools_are_blocked(risk: RiskLevel) -> None:
    class WriteTool(Tool[NoArguments]):
        spec = ToolSpec(name="write", description="Test write gate", risk_level=risk)
        arguments_model = NoArguments

        async def execute(
            self, context: ToolContext, arguments: NoArguments
        ) -> NoArguments:
            pytest.fail("A write tool ran without authorization")

    registry = ToolRegistry()
    registry.register(WriteTool())
    with pytest.raises(ApprovalRequired):
        asyncio.run(registry.execute("write", ToolContext(request_id=uuid4()), {}))
