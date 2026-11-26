from pydantic import BaseModel

from dataops_ai.approvals.service import require_read_only
from dataops_ai.observability.metrics import TOOL_ERRORS, TOOL_EXECUTIONS
from dataops_ai.tools.base import ToolContext, ToolHandler, ToolSpec


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, ToolHandler] = {}

    def register(self, tool: ToolHandler) -> None:
        name = tool.spec.name
        if name in self._tools:
            raise ValueError(f"Tool already registered: {name}")
        self._tools[name] = tool

    def list(self) -> list[ToolSpec]:
        return [tool.spec.model_copy() for tool in self._tools.values()]

    async def execute(
        self, name: str, context: ToolContext, arguments: object
    ) -> BaseModel:
        tool = self._tools[name]
        TOOL_EXECUTIONS.labels(name).inc()
        try:
            require_read_only(tool.spec.risk_level)
            return await tool.invoke(context, arguments)
        except Exception:
            TOOL_ERRORS.labels(name).inc()
            raise
