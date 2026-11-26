from abc import ABC, abstractmethod
from typing import ClassVar, Protocol
from uuid import UUID

from pydantic import BaseModel

from dataops_ai.approvals.models import RiskLevel


class ToolContext(BaseModel):
    request_id: UUID


class ToolSpec(BaseModel):
    name: str
    description: str
    risk_level: RiskLevel


class ToolHandler(Protocol):
    @property
    def spec(self) -> ToolSpec: ...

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
