from contextvars import ContextVar
from uuid import UUID

# Request boundary for log correlation and future OpenTelemetry middleware.
request_id: ContextVar[UUID | None] = ContextVar("request_id", default=None)
chat_session_id: ContextVar[UUID | None] = ContextVar("chat_session_id", default=None)
message_id: ContextVar[UUID | None] = ContextVar("message_id", default=None)
