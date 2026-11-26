import json
import logging
from datetime import UTC, datetime

from dataops_ai.observability.tracing import chat_session_id, message_id, request_id

logger = logging.getLogger("dataops-api")


class JSONFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        return json.dumps(
            {
                "timestamp": datetime.fromtimestamp(record.created, UTC).isoformat(),
                "level": record.levelname,
                "service": record.name,
                "request_id": str(request_id.get()) if request_id.get() else None,
                "chat_session_id": str(chat_session_id.get())
                if chat_session_id.get()
                else None,
                "message_id": str(message_id.get()) if message_id.get() else None,
                "event": record.getMessage(),
                **getattr(record, "fields", {}),
            }
        )


def configure_logging() -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(JSONFormatter())
    logger.handlers = [handler]
    logger.setLevel(logging.INFO)
    logger.propagate = False
