from contextvars import ContextVar
from uuid import UUID

# Request boundary for log correlation and future OpenTelemetry middleware.
request_id: ContextVar[UUID | None] = ContextVar("request_id", default=None)
