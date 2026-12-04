from hashlib import sha256
from ipaddress import ip_address
from re import fullmatch
from secrets import compare_digest, token_urlsafe
from time import monotonic
from urllib.parse import urlsplit

from fastapi import Request
from fastapi.responses import JSONResponse

from apps.api.dependencies.limits import Window
from dataops_ai.config.settings import Settings
from dataops_ai.observability.logging import logger

PUBLIC_UI = {"/", "/ui/app.css", "/ui/app.js"}
SESSION_PATH = "/v1/auth/session"
SESSION_SECONDS = 1800
HTTPS_COOKIE = "__Host-dataops_session"
LOCAL_COOKIE = "dataops_local_session"
DEVICE_AUTH_PATHS = {
    ("GET", "/api/v1/health/probe"),
    ("POST", "/api/v1/health/devices/enroll"),
    ("POST", "/api/v1/health/batches"),
    ("GET", "/api/v1/health/sync/status"),
    ("GET", "/api/v1/health/datasets"),
    ("GET", "/api/v1/health/capabilities"),
}
DEVICE_STATUS_PREFIX = "/api/v1/health/batches/"


def is_loopback(host: str | None) -> bool:
    if host == "localhost":
        return True
    try:
        return ip_address(host or "").is_loopback
    except ValueError:
        return False


def browser_origin(request: Request) -> str | None:
    origins = request.headers.getlist("origin")
    if len(origins) != 1:
        return None
    try:
        origin = urlsplit(origins[0])
        if origin.netloc.lower() != request.headers.get("host", "").lower():
            return None
        if origin.scheme != "https" and not (
            origin.scheme == "http" and is_loopback(origin.hostname)
        ):
            return None
        if (
            origins[0] != f"{origin.scheme}://{origin.netloc}"
            or origin.username is not None
        ):
            return None
    except ValueError:
        return None
    return origin.scheme


def bearer_matches(request: Request, settings: Settings) -> bool:
    headers = request.headers.getlist("authorization")
    if len(headers) != 1:
        return False
    scheme, _, offered = headers[0].partition(" ")
    # Compare fixed-length digests and never retain the submitted token.
    actual = sha256(offered[:128].encode("utf-8")).digest()
    expected = sha256(settings.api_token.get_secret_value().encode("utf-8")).digest()
    return (
        compare_digest(actual, expected)
        and len(offered) <= 128
        and scheme.lower() == "bearer"
    )


class Security:
    def __init__(self) -> None:
        self.failures = Window(8, 60)
        self.chat = Window(12, 60)
        self.sessions: dict[bytes, tuple[float, bool]] = {}

    def create_session(self, secure: bool) -> str:
        now = monotonic()
        self.sessions = {
            key: value for key, value in self.sessions.items() if value[0] > now
        }
        if len(self.sessions) >= 128:
            self.sessions.pop(next(iter(self.sessions)))
        ticket = token_urlsafe(32)
        self.sessions[sha256(ticket.encode()).digest()] = (
            now + SESSION_SECONDS,
            secure,
        )
        return ticket

    def session_key(self, request: Request) -> bytes | None:
        for secure, name in ((True, HTTPS_COOKIE), (False, LOCAL_COOKIE)):
            if not secure and not is_loopback(request.url.hostname):
                continue
            ticket = request.cookies.get(name)
            if ticket:
                key = sha256(ticket.encode()).digest()
                session = self.sessions.get(key)
                if session and session[0] > monotonic() and session[1] == secure:
                    return key
        return None

    def authorize(self, request: Request, settings: Settings) -> JSONResponse | None:
        if request.url.path.startswith("/api/v1/health/") and (
            not settings.health_ingestion_enabled
        ):
            return JSONResponse(
                {"detail": "Health ingestion is disabled."}, status_code=404
            )
        delegated = (request.method, request.url.path) in DEVICE_AUTH_PATHS or (
            request.method == "GET"
            and fullmatch(
                DEVICE_STATUS_PREFIX + r"[A-Za-z0-9._:-]{1,64}", request.url.path
            )
            is not None
        )
        if delegated:
            # The probe is empty. Other exact routes enforce enrollment codes or
            # device credentials. Administrative routes never use this path.
            return None
        if not settings.api_auth_enabled:
            # Prevent arbitrary DNS names from reaching unauthenticated loopback data.
            if not is_loopback(request.url.hostname):
                return JSONResponse(
                    {"detail": "Loopback host required."}, status_code=403
                )
            return None

        path = request.url.path
        if path in PUBLIC_UI or (
            settings.api_public_health and path in {"/health", "/ready"}
        ):
            return None
        login = request.method == "POST" and path == SESSION_PATH
        # Login requires proof of the bearer token even if the browser has a cookie.
        if not login and self.session_key(request) is not None:
            if request.method not in {"GET", "HEAD"} and (
                browser_origin(request) is None
                or request.headers.get("x-dataops-request") != "browser"
            ):
                logger.warning("csrf_check_failed")
                return JSONResponse(
                    {"detail": "Request origin not allowed."}, status_code=403
                )
            logger.info(
                "authentication_succeeded", extra={"fields": {"mechanism": "session"}}
            )
            return None

        if not self.failures.available():
            return self.limited("authentication")
        if bearer_matches(request, settings):
            logger.info(
                "authentication_succeeded", extra={"fields": {"mechanism": "bearer"}}
            )
            return None
        self.failures.allow()
        logger.warning("authentication_failed")
        return JSONResponse(
            {"detail": "Authentication required."},
            status_code=401,
            headers={"WWW-Authenticate": "Bearer"},
        )

    @staticmethod
    def limited(category: str) -> JSONResponse:
        logger.warning("rate_limit_triggered", extra={"fields": {"category": category}})
        return JSONResponse(
            {"detail": "Too many requests. Try again shortly."},
            status_code=429,
            headers={"Retry-After": "60"},
        )
