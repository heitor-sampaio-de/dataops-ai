from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from dataops_ai.agents.base import AgentRequest, AgentResponse
from dataops_ai.chat.models import (
    ChatTurn,
    SessionDetail,
    SessionSummary,
    StoredMessage,
)
from dataops_ai.db.models import ChatMessage, ChatSession
from dataops_ai.llm.models import Message


class SessionMissing(LookupError):
    pass


class ChatHistory:
    def __init__(self, engine: AsyncEngine) -> None:
        self.engine = engine

    async def create(self, title: str) -> SessionSummary:
        async with AsyncSession(self.engine) as db, db.begin():
            session = ChatSession(title=title)
            db.add(session)
            await db.flush()
            return SessionSummary.model_validate(session)

    async def list(self) -> list[SessionSummary]:
        async with AsyncSession(self.engine) as db:
            query = select(ChatSession).order_by(
                ChatSession.updated_at.desc(), ChatSession.id
            )
            return [
                SessionSummary.model_validate(row)
                for row in await db.scalars(query.limit(100))
            ]

    async def context(self, session_id: UUID) -> tuple[Message, ...]:
        async with AsyncSession(self.engine) as db:
            if await db.get(ChatSession, session_id) is None:
                raise SessionMissing
            query = (
                select(ChatMessage)
                .where(ChatMessage.session_id == session_id)
                .order_by(ChatMessage.created_at.desc(), ChatMessage.id.desc())
                .limit(6)
            )
            return tuple(
                Message(
                    role="user" if row.role == "user" else "assistant",
                    content=row.content[:1000],
                )
                for row in reversed((await db.scalars(query)).all())
            )

    async def detail(self, session_id: UUID) -> SessionDetail:
        async with AsyncSession(self.engine) as db:
            session = await db.get(ChatSession, session_id)
            if session is None:
                raise SessionMissing
            query = (
                select(ChatMessage)
                .where(ChatMessage.session_id == session_id)
                .order_by(ChatMessage.created_at, ChatMessage.id)
            )
            return SessionDetail(
                **SessionSummary.model_validate(session).model_dump(),
                messages=[
                    StoredMessage.model_validate(row) for row in await db.scalars(query)
                ],
            )

    async def append(
        self,
        session_id: UUID,
        assistant_id: UUID,
        body: AgentRequest,
        response: AgentResponse,
    ) -> ChatTurn:
        async with AsyncSession(self.engine) as db, db.begin():
            session = await db.get(ChatSession, session_id, with_for_update=True)
            if session is None:
                raise SessionMissing
            now = max(datetime.now(UTC), session.updated_at + timedelta(microseconds=1))
            user = ChatMessage(
                session_id=session_id,
                role="user",
                content=body.message,
                request_id=response.request_id,
                created_at=now,
            )
            assistant = ChatMessage(
                id=assistant_id,
                session_id=session_id,
                role="assistant",
                content=response.answer,
                model=response.model,
                latency_ms=response.latency_ms,
                tools_called=response.tools_called,
                investigation=(
                    response.investigation.model_dump(mode="json")
                    if response.investigation
                    else None
                ),
                request_id=response.request_id,
                created_at=now + timedelta(microseconds=1),
            )
            session.updated_at = assistant.created_at
            db.add_all((user, assistant))
            await db.flush()
            return ChatTurn(
                user=StoredMessage.model_validate(user),
                assistant=StoredMessage.model_validate(assistant),
            )
