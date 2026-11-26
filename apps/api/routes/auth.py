from fastapi import APIRouter, HTTPException, Request, Response

from apps.api.dependencies.auth import (
    HTTPS_COOKIE,
    LOCAL_COOKIE,
    SESSION_PATH,
    SESSION_SECONDS,
    Security,
    browser_origin,
)
from apps.api.dependencies.runtime import RuntimeDependency

router = APIRouter()


@router.get(SESSION_PATH)
async def mode(runtime: RuntimeDependency) -> dict[str, bool]:
    return {"enabled": runtime.settings.api_auth_enabled}


@router.post(SESSION_PATH, status_code=204)
async def login(request: Request, runtime: RuntimeDependency) -> Response:
    scheme = browser_origin(request)
    if (
        not runtime.settings.api_auth_enabled
        or scheme is None
        or request.headers.get("x-dataops-request") != "browser"
    ):
        raise HTTPException(403, "Request origin not allowed.")
    security: Security = request.app.state.security
    secure = scheme == "https"
    previous = security.session_key(request)
    if previous is not None:
        security.sessions.pop(previous, None)
    ticket = security.create_session(secure)
    response = Response(status_code=204)
    response.set_cookie(
        HTTPS_COOKIE if secure else LOCAL_COOKIE,
        ticket,
        max_age=SESSION_SECONDS,
        secure=secure,
        httponly=True,
        samesite="strict",
    )
    return response


@router.delete(SESSION_PATH, status_code=204)
async def logout(request: Request) -> Response:
    security: Security = request.app.state.security
    key = security.session_key(request)
    if key is not None:
        security.sessions.pop(key, None)
    response = Response(status_code=204)
    response.delete_cookie(HTTPS_COOKIE, secure=True, httponly=True, samesite="strict")
    response.delete_cookie(LOCAL_COOKIE, httponly=True, samesite="strict")
    return response
