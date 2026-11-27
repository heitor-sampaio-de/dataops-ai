from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, StringConstraints

from dataops_ai.investigations.presentation import InvestigationPresentation


class SessionCreate(BaseModel, extra="forbid"):
    title: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)
    ] = "New conversation"


class SessionSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    title: str
    created_at: datetime
    updated_at: datetime


class StoredMessage(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    session_id: UUID
    role: Literal["user", "assistant"]
    content: str
    model: str | None
    latency_ms: int | None
    request_id: UUID
    tools_called: list[str]
    investigation: InvestigationPresentation | None = None
    created_at: datetime


class SessionDetail(SessionSummary):
    messages: list[StoredMessage]


class ChatTurn(BaseModel):
    user: StoredMessage
    assistant: StoredMessage
