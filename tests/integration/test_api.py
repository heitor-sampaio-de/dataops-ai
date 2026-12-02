from dataclasses import replace
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncEngine

from apps.api.dependencies.runtime import get_runtime
from apps.api.main import create_app
from dataops_ai.agents.dataops_agent import DataOpsAgent
from dataops_ai.config.settings import Settings
from dataops_ai.llm.models import LLMResponse, Message


class Provider:
    async def chat(
        self, messages: list[Message], *, temperature: float = 0.1
    ) -> LLMResponse:
        return LLMResponse(answer=messages[-1].content, model="fake")


def test_health_tools_and_metrics() -> None:
    app = create_app(Settings(ollama_model=""))
    with TestClient(app, base_url="http://127.0.0.1") as client:
        response = client.get("/health")
        assert response.json() == {"status": "ok"}
        UUID(response.headers["X-Request-ID"])
        response = client.get("/v1/tools")
        assert {tool["name"] for tool in response.json()} == {
            "system_info",
            "current_time",
        }
        assert client.get("/v1/system/info").json()["python_version"]
        assert "tool_executions_total" in client.get("/metrics").text


@pytest.mark.parametrize(
    ("database", "provider", "status"),
    [("ok", "ok", 200), ("ok", "unavailable", 503), ("unavailable", "ok", 503)],
)
def test_readiness(
    monkeypatch: pytest.MonkeyPatch, database: str, provider: str, status: int
) -> None:
    async def database_check(engine: AsyncEngine) -> str:
        return database

    async def provider_check() -> str:
        return provider

    monkeypatch.setattr("apps.api.routes.health.database_readiness", database_check)
    app = create_app(Settings())
    with TestClient(app, base_url="http://127.0.0.1") as client:
        app.dependency_overrides[get_runtime] = lambda: replace(
            app.state.runtime, provider_readiness=provider_check
        )
        response = client.get("/ready")
        assert response.status_code == status
        assert response.json() == {
            "status": "ok" if status == 200 else "degraded",
            "dependencies": {"database": database, "ollama": provider},
        }


def test_chat_configuration_and_validation() -> None:
    app = create_app(Settings(ollama_model=""))
    with TestClient(app, base_url="http://127.0.0.1") as client:
        response = client.post("/v1/agent/chat", json={"message": "hello"})
        assert response.status_code == 503
        assert "DATAOPS_OLLAMA_MODEL" in response.json()["detail"]
        response = client.post("/v1/agent/chat", json={"message": "  "})
        assert response.status_code == 422
        assert "input" not in response.json()["detail"][0]


def test_chat_success() -> None:
    app = create_app(Settings(store_agent_runs=False))
    with TestClient(app, base_url="http://127.0.0.1") as client:
        app.dependency_overrides[get_runtime] = lambda: replace(
            app.state.runtime, agent=DataOpsAgent(Provider(), app.state.runtime.tools)
        )
        response = client.post("/v1/agent/chat", json={"message": "hello"})
        assert response.status_code == 200
        payload = response.json()
        assert payload["request_id"] == response.headers["X-Request-ID"]
        assert (payload["answer"], payload["model"], payload["tools_called"]) == (
            "hello",
            "fake",
            [],
        )
        assert payload["latency_ms"] >= 0
        assert payload["timestamp"]


def test_chat_executes_registered_tools_without_provider() -> None:
    app = create_app(Settings(ollama_model=""))
    with TestClient(app, base_url="http://127.0.0.1") as client:
        info = client.get("/v1/system/info").json()
        machine = client.post(
            "/v1/agent/chat", json={"message": "What machine are you running on?"}
        )
        assert machine.status_code == 200
        assert machine.json()["tools_called"] == ["system_info"]
        assert machine.json()["model"] is None
        assert all(value in machine.json()["answer"] for value in info.values())

        time = client.post("/v1/agent/chat", json={"message": "What time is it?"})
        assert time.status_code == 200
        assert time.json()["tools_called"] == ["current_time"]
        assert time.json()["model"] is None
        assert "Current UTC time:" in time.json()["answer"]


def test_lake_readiness_blocks_without_configured_identity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def database_check(engine: AsyncEngine) -> str:
        return "ok"

    async def provider_check() -> str:
        return "ok"

    monkeypatch.setattr("apps.api.routes.health.database_readiness", database_check)
    app = create_app(Settings(lake_enabled=True, lake_volume_uuid=None))
    with TestClient(app, base_url="http://127.0.0.1") as client:
        app.dependency_overrides[get_runtime] = lambda: replace(
            app.state.runtime, provider_readiness=provider_check
        )
        response = client.get("/ready")
        assert response.status_code == 503
        assert response.json() == {
            "status": "degraded",
            "dependencies": {
                "database": "ok",
                "ollama": "ok",
                "lake_storage": "volume_identity_unconfigured",
            },
        }
