from abc import ABC, abstractmethod
from typing import Any, ClassVar, Literal, Protocol
from uuid import UUID

from pydantic import BaseModel, Field

from dataops_ai.approvals.models import RiskLevel


class ToolContext(BaseModel):
    request_id: UUID


class ToolSpec(BaseModel):
    name: str
    description: str
    risk_level: RiskLevel
    scope: (
        Literal[
            "LOCAL_RUNTIME",
            "LOCAL_RUNTIME_CLOCK",
            "AIRFLOW_METADATA",
            "POSTGRES_METADATA",
        ]
        | None
    ) = None
    data_available: tuple[str, ...] = ()
    input_schema: dict[str, Any] = Field(default_factory=dict)


class ToolHandler(Protocol):
    @property
    def spec(self) -> ToolSpec: ...

    @property
    def arguments_model(self) -> type[BaseModel]: ...

    async def invoke(self, context: ToolContext, arguments: object) -> BaseModel: ...


class Tool[Arguments: BaseModel](ABC):
    spec: ClassVar[ToolSpec]
    arguments_model: type[Arguments]

    async def invoke(self, context: ToolContext, arguments: object) -> BaseModel:
        return await self.execute(
            context, self.arguments_model.model_validate(arguments)
        )

    @abstractmethod
    async def execute(
        self, context: ToolContext, arguments: Arguments
    ) -> BaseModel: ...


class NoArguments(BaseModel, extra="forbid"):
    pass
