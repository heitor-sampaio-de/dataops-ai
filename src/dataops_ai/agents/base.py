from datetime import datetime
from typing import Annotated, Protocol
from uuid import UUID

from pydantic import BaseModel, Field, StringConstraints

from dataops_ai.investigations.presentation import InvestigationPresentation
from dataops_ai.llm.models import Message


class AgentRequest(BaseModel, extra="forbid"):
    message: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=8000)
    ]


class AgentResponse(BaseModel):
    request_id: UUID
    answer: str
    model: str | None
    latency_ms: int = Field(ge=0)
    tools_called: list[str]
    timestamp: datetime
    investigation: InvestigationPresentation | None = None


class Agent(Protocol):
    async def ask(
        self,
        request: AgentRequest,
        request_id: UUID,
        *,
        history: tuple[Message, ...] = (),
    ) -> AgentResponse: ...
