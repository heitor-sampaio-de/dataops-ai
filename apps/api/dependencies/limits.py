from asyncio import timeout
from collections import deque
from time import monotonic

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

MAX_BODY_BYTES = 48 * 1024
HEALTH_BATCH_PATH = "/api/v1/health/batches"


class Window:
    """A bounded, process-local rolling window for the single API worker."""

    def __init__(self, limit: int, seconds: int) -> None:
        self.limit = limit
        self.seconds = seconds
        self.events: deque[float] = deque()

    def available(self) -> bool:
        now = monotonic()
        while self.events and self.events[0] <= now - self.seconds:
            self.events.popleft()
        return len(self.events) < self.limit

    def allow(self) -> bool:
        if not self.available():
            return False
        self.events.append(monotonic())
        return True


class BodyLimit:
    def __init__(self, app: ASGIApp, health_batch_limit: int = MAX_BODY_BYTES) -> None:
        self.app = app
        self.health_batch_limit = health_batch_limit

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["method"] in ("GET", "HEAD", "OPTIONS"):
            await self.app(scope, receive, send)
            return
        body = bytearray()
        limit = (
            self.health_batch_limit
            if scope.get("path") == HEALTH_BATCH_PATH
            else MAX_BODY_BYTES
        )
        try:
            async with timeout(10):
                while True:
                    message = await receive()
                    if message["type"] == "http.disconnect":
                        return
                    chunk = message.get("body", b"")
                    if len(body) + len(chunk) > limit:
                        await JSONResponse(
                            {"detail": "Request body too large."}, status_code=413
                        )(scope, receive, send)
                        return
                    body.extend(chunk)
                    if not message.get("more_body", False):
                        break
        except TimeoutError:
            await JSONResponse({"detail": "Request body timed out."}, status_code=408)(
                scope, receive, send
            )
            return

        sent = False

        async def replay() -> Message:
            nonlocal sent
            if sent:
                return await receive()
            sent = True
            return {"type": "http.request", "body": bytes(body), "more_body": False}

        await self.app(scope, replay, send)
