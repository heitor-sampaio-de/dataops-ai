from time import perf_counter

from pydantic import BaseModel

from dataops_ai.approvals.service import ApprovalRequired, require_read_only
from dataops_ai.observability.logging import logger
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
        return [
            tool.spec.model_copy(
                update={"input_schema": tool.arguments_model.model_json_schema()}
            )
            for tool in self._tools.values()
        ]

    async def execute(
        self, name: str, context: ToolContext, arguments: object
    ) -> BaseModel:
        tool = self._tools[name]
        fields = {"tool": name, "risk_level": tool.spec.risk_level.value}
        start = perf_counter()
        TOOL_EXECUTIONS.labels(name).inc()
        try:
            require_read_only(tool.spec.risk_level)
            logger.info("tool_execution_started", extra={"fields": fields})
            result = await tool.invoke(context, arguments)
            logger.info(
                "tool_execution_completed",
                extra={
                    "fields": {
                        **fields,
                        "duration_ms": round((perf_counter() - start) * 1000),
                    }
                },
            )
            return result
        except ApprovalRequired:
            TOOL_ERRORS.labels(name).inc()
            logger.warning("tool_approval_required", extra={"fields": fields})
            raise
        except Exception:
            TOOL_ERRORS.labels(name).inc()
            logger.warning("tool_execution_failed", extra={"fields": fields})
            raise
