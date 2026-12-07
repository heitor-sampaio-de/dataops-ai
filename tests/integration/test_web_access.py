from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncEngine

from apps.api.dependencies.runtime import get_runtime
from apps.api.main import create_app
from dataops_ai.config.settings import Settings

TOKEN = "dev-test-token-not-for-real-deployments"


def test_auth_and_public_web_shell() -> None:
    app = create_app(
        Settings(
            api_auth_enabled=True, api_token=SecretStr(TOKEN), api_public_health=False
        )
    )
    with TestClient(app, base_url="http://127.0.0.1") as client:
        for path in (
            "/health",
            "/ready",
            "/v1/status",
            "/v1/tools",
            "/v1/chat/sessions",
        ):
            response = client.get(path)
            assert response.status_code == 401
            assert response.headers["WWW-Authenticate"] == "Bearer"
            assert response.headers["X-Request-ID"]
        assert (
            client.post("/v1/agent/chat", json={"message": "hello"}).status_code == 401
        )
        assert (
            client.get(
                "/v1/tools", headers={"Authorization": "Bearer wrong"}
            ).status_code
            == 401
        )
        response = client.get("/v1/tools", headers={"Authorization": f"Bearer {TOKEN}"})
        assert response.status_code == 200
        assert response.headers["Cache-Control"] == "no-store"
        shell = client.get("/")
        assert shell.status_code == 200
        assert "frame-ancestors 'none'" in shell.headers["Content-Security-Policy"]
        assert TOKEN not in shell.text
        js = client.get("/ui/app.js")
        assert js.status_code == 200
        assert all(
            field in js.text for field in ("risk_level", "tools_called", "textContent")
        )
        assert client.get("/ui/app.css").status_code == 200


def test_configurable_health_exemption() -> None:
    app = create_app(
        Settings(
            api_auth_enabled=True, api_token=SecretStr(TOKEN), api_public_health=True
        )
    )
    with TestClient(app, base_url="http://127.0.0.1") as client:
        assert client.get("/health").status_code == 200
        assert client.get("/v1/system/info").status_code == 401


def test_runtime_status(monkeypatch: pytest.MonkeyPatch) -> None:
    async def database_check(engine: AsyncEngine) -> str:
        return "ok"

    async def provider_check() -> str:
        return "model_missing"

    monkeypatch.setattr("apps.api.routes.health.database_readiness", database_check)
    app = create_app(Settings(ollama_model="some-model"))
    with TestClient(app, base_url="http://127.0.0.1") as client:
        app.dependency_overrides[get_runtime] = lambda: replace(
            app.state.runtime, provider_readiness=provider_check
        )
        response = client.get("/v1/status")
        assert response.status_code == 200
        assert response.json() == {
            "api": "healthy",
            "database": "healthy",
            "llm": "model_missing",
            "status": "degraded",
            "model": "some-model",
            "hostname": client.get("/v1/system/info").json()["hostname"],
            "architecture": client.get("/v1/system/info").json()["architecture"],
        }
        assert TOKEN not in response.text


def test_loopback_development_rejects_external_browser_host() -> None:
    app = create_app(Settings(api_auth_enabled=False, api_host="127.0.0.1"))
    with TestClient(app, base_url="http://localhost") as client:
        assert client.get("/health").status_code == 200
        assert (
            client.get("/v1/tools", headers={"Host": "other.example"}).status_code
            == 403
        )


def test_core_readiness_when_lake_is_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from dataops_ai.lake.preflight import StorageUnavailable

    async def database_check(engine: AsyncEngine) -> str:
        return "ok"

    async def provider_check() -> str:
        return "ok"

    def unavailable(settings: Settings) -> None:
        raise StorageUnavailable("STORAGE_CIRCUIT_OPEN", "external")

    monkeypatch.setattr("apps.api.routes.health.database_readiness", database_check)
    monkeypatch.setattr("apps.api.routes.health.require_storage", unavailable)
    app = create_app(
        Settings(api_auth_enabled=True, api_token=SecretStr(TOKEN), lake_enabled=True)
    )
    auth = {"Authorization": f"Bearer {TOKEN}"}
    with TestClient(app, base_url="http://127.0.0.1") as client:
        app.dependency_overrides[get_runtime] = lambda: replace(
            app.state.runtime, provider_readiness=provider_check
        )
        assert client.get("/v1/resilience").status_code == 401
        assert client.post("/v1/resilience", headers=auth).status_code == 405
        assert client.get("/v1/readiness/core", headers=auth).status_code == 200
        assert client.get("/v1/readiness/storage", headers=auth).status_code == 503
        response = client.get("/ready", headers=auth)
        assert response.status_code == 503
        assert response.json()["dependencies"]["lake_storage"] == "STORAGE_CIRCUIT_OPEN"
        assert "/Volumes/" not in response.text


def test_r2_diagnostics_report_the_selected_provider_circuit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from dataops_ai.resilience import transition

    path = tmp_path.resolve()
    monkeypatch.setenv("DATAOPS_LAKE_BACKEND", "r2")
    monkeypatch.setenv("DATAOPS_R2_STATE_DIR", str(path / "r2"))
    monkeypatch.setenv("DATAOPS_RESILIENCE_STATE_DIR", str(path / "local"))
    transition("fault", "storage_incident", failure_code="STORAGE_IO_FAILURE")
    settings = Settings(
        api_auth_enabled=True,
        api_token=SecretStr(TOKEN),
        lake_enabled=True,
        db_host="127.0.0.1",
        db_port=15432,
        db_name="dataops_r2_qualification",
    )
    with TestClient(create_app(settings), base_url="http://127.0.0.1") as client:
        auth = {"Authorization": f"Bearer {TOKEN}"}
        assert client.get("/v1/resilience").status_code == 401
        current = client.get("/v1/resilience", headers=auth).json()
        assert current["storage_provider"] == "r2"
        assert current["circuit"] == "HEALTHY"
        transition("fault", "storage_incident", path / "r2", "R2_ACCESS_DENIED")
        opened = client.get("/v1/resilience", headers=auth).json()
        assert opened["circuit"] == "OPEN"
        assert opened["failure_code"] == "R2_ACCESS_DENIED"
