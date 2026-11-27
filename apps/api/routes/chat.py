from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Request
from sqlalchemy.exc import SQLAlchemyError

from apps.api.dependencies.runtime import RuntimeDependency
from apps.api.routes.agent import run_agent
from apps.api.routes.investigations import chat_investigation
from dataops_ai.agents.base import AgentRequest
from dataops_ai.chat.models import (
    ChatTurn,
    SessionCreate,
    SessionDetail,
    SessionSummary,
)
from dataops_ai.chat.service import ChatHistory, SessionMissing
from dataops_ai.observability.logging import logger
from dataops_ai.observability.tracing import chat_session_id, message_id

router = APIRouter(prefix="/v1/chat/sessions")


@router.post("", status_code=201)
async def create(body: SessionCreate, runtime: RuntimeDependency) -> SessionSummary:
    return await ChatHistory(runtime.database).create(body.title)


@router.get("")
async def list_sessions(runtime: RuntimeDependency) -> list[SessionSummary]:
    return await ChatHistory(runtime.database).list()


@router.get("/{session_id}")
async def detail(session_id: UUID, runtime: RuntimeDependency) -> SessionDetail:
    try:
        return await ChatHistory(runtime.database).detail(session_id)
    except SessionMissing:
        raise HTTPException(404, "Conversation not found.") from None


@router.post("/{session_id}/messages", status_code=201)
async def add_message(
    session_id: UUID, body: AgentRequest, request: Request, runtime: RuntimeDependency
) -> ChatTurn:
    history = ChatHistory(runtime.database)
    assistant_id = uuid4()
    session_token = chat_session_id.set(session_id)
    message_token = message_id.set(assistant_id)
    try:
        context = await history.context(session_id)
        request_id = UUID(request.state.request_id)
        response = await chat_investigation(
            runtime, body.message, request_id, context=context, session_id=session_id
        )
        if response is None:
            response = await run_agent(body, request_id, runtime, history=context)
        turn = await history.append(session_id, assistant_id, body, response)
        logger.info(
            "chat_turn_persisted",
            extra={"fields": {"user_message_id": str(turn.user.id)}},
        )
        return turn
    except SessionMissing:
        raise HTTPException(404, "Conversation not found.") from None
    except SQLAlchemyError:
        logger.warning("chat_storage_unavailable")
        raise HTTPException(503, "Conversation storage is unavailable.") from None
    finally:
        message_id.reset(message_token)
        chat_session_id.reset(session_token)
