from collections.abc import Iterator
from dataclasses import replace
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from apps.api.dependencies.runtime import get_runtime
from apps.api.main import create_app
from dataops_ai.agents.base import AgentRequest, AgentResponse
from dataops_ai.config.settings import Settings
from dataops_ai.llm.models import Message

TOKEN = "synthetic-fixture-for-dataops-integration-only"
BASE = "https://dataops.example"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
BROWSER = {"Origin": BASE, "X-DataOps-Request": "browser"}
LOGIN = "/v1/auth/session"


def secured() -> Settings:
    return Settings(api_auth_enabled=True, api_token=SecretStr(TOKEN))


def test_browser_session_is_http_only_and_checks_origin() -> None:
    with TestClient(create_app(secured()), base_url=BASE) as client:
        assert client.post(LOGIN, headers=AUTH).status_code == 403
        assert client.post(LOGIN, headers=BROWSER).status_code == 401
        response = client.post(LOGIN, headers=BROWSER | AUTH)
        assert response.status_code == 204
        cookie = response.headers["Set-Cookie"]
        assert "__Host-dataops_session=" in cookie and TOKEN not in cookie
        for flag in ("HttpOnly", "Secure", "SameSite=strict", "Max-Age=1800", "Path=/"):
            assert flag in cookie
        assert client.get("/v1/tools").status_code == 200
        chat = {"message": "What machine are you running on?"}
        assert client.post("/v1/agent/chat", json=chat).status_code == 403
        assert (
            client.post(
                "/v1/agent/chat",
                headers=BROWSER | {"Origin": "https://other.example"},
                json=chat,
            ).status_code
            == 403
        )
        assert (
            client.post("/v1/agent/chat", headers=BROWSER, json=chat).status_code == 200
        )
        assert client.delete(LOGIN, headers=BROWSER).status_code == 204
        assert client.get("/v1/tools").status_code == 401


def test_failed_guess_budget_recovers(monkeypatch: pytest.MonkeyPatch) -> None:
    now = 10.0
    monkeypatch.setattr("apps.api.dependencies.limits.monotonic", lambda: now)
    with TestClient(create_app(secured()), base_url=BASE) as client:
        for _ in range(8):
            assert (
                client.get(
                    "/v1/tools", headers={"Authorization": "Bearer wrong"}
                ).status_code
                == 401
            )
        limited = client.get("/v1/tools", headers=AUTH)
        assert limited.status_code == 429 and limited.headers["Retry-After"] == "60"
        now += 61
        assert client.get("/v1/tools", headers=AUTH).status_code == 200


def test_shared_chat_budget_and_body_limits() -> None:
    with TestClient(create_app(secured()), base_url=BASE) as client:

        def chunks() -> Iterator[bytes]:
            yield b"a" * 30_000
            yield b"b" * 30_000

        oversized = client.post("/v1/agent/chat", content=chunks(), headers=AUTH)
        assert oversized.status_code == 413
        chat = {"message": "What machine are you running on?"}
        for _ in range(11):
            assert (
                client.post("/v1/agent/chat", headers=AUTH, json=chat).status_code
                == 200
            )
        assert (
            client.post(
                f"/v1/chat/sessions/{uuid4()}/messages", headers=AUTH, json=chat
            ).status_code
            == 429
        )


def test_cors_and_response_headers() -> None:
    settings = secured().model_copy(
        update={"allowed_origins": "https://trusted.example"}
    )
    with TestClient(create_app(settings), base_url=BASE) as client:
        for origin, status in (
            ("https://trusted.example", 200),
            ("https://other.example", 400),
        ):
            response = client.options(
                "/v1/tools",
                headers={
                    "Origin": origin,
                    "Access-Control-Request-Method": "GET",
                    "Access-Control-Request-Headers": "Authorization",
                },
            )
            assert response.status_code == status
            assert response.headers.get("Access-Control-Allow-Origin") == (
                origin if status == 200 else None
            )
            assert "Access-Control-Allow-Credentials" not in response.headers
        blocked = client.get("/v1/tools")
        assert blocked.headers["X-Content-Type-Options"] == "nosniff"
        assert blocked.headers["Referrer-Policy"] == "no-referrer"
        assert "camera=()" in blocked.headers["Permissions-Policy"]
        assert "frame-ancestors 'none'" in blocked.headers["Content-Security-Policy"]
        assert "Strict-Transport-Security" not in blocked.headers


def test_api_errors_and_auth_logs_redact_values(
    capsys: pytest.CaptureFixture[str],
) -> None:
    marker = "never-display-credential-value"
    app = create_app(secured())

    class FailingAgent:
        async def ask(
            self,
            request: AgentRequest,
            request_id: UUID,
            *,
            history: tuple[Message, ...] = (),
        ) -> AgentResponse:
            raise RuntimeError(f"postgresql://internal:{marker}@localhost/secret")

    with TestClient(app, base_url=BASE) as client:
        app.dependency_overrides[get_runtime] = lambda: replace(
            app.state.runtime, agent=FailingAgent()
        )
        assert (
            client.get(
                "/v1/tools", headers={"Authorization": f"Bearer {marker}"}
            ).status_code
            == 401
        )
        failure = client.post("/v1/agent/chat", headers=AUTH, json={"message": marker})
        assert failure.status_code == 500
        assert failure.json() == {"detail": "Internal server error."}
        spoofed = client.post(
            "/v1/agent/chat", headers=AUTH, json={"message": "hi", marker: "ignored"}
        )
        assert spoofed.status_code == 422 and marker not in spoofed.text
        assert (
            client.post(
                "/v1/agent/chat", headers=AUTH, json={"message": "hi", "shell": "pwd"}
            ).status_code
            == 422
        )
        assert (
            client.post(
                "/v1/tools/shell", headers=AUTH, json={"command": "pwd"}
            ).status_code
            == 404
        )
    logs = capsys.readouterr().err
    assert "authentication_failed" in logs and "authentication_succeeded" in logs
    assert "http_request_failed" in logs
    assert marker not in logs and TOKEN not in logs
