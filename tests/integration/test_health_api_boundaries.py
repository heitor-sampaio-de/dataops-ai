from secrets import token_hex

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError

from apps.api.main import create_app, create_stable_app
from dataops_ai.config.settings import Settings

PEPPER = token_hex(32)


def test_stable_app_does_not_enable_mobile_ingestion(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DATAOPS_HEALTH_INGESTION_ENABLED", "true")
    with TestClient(create_stable_app(), base_url="http://127.0.0.1") as client:
        assert client.get("/api/v1/health/probe").status_code == 404
        assert client.get("/health").status_code == 200


def test_health_routes_fail_closed_when_disabled() -> None:
    app = create_app(Settings())
    with TestClient(app, base_url="http://127.0.0.1") as client:
        response = client.get("/api/v1/health/capabilities")
    assert response.status_code == 404
    assert response.json() == {"detail": "Health ingestion is disabled."}
    with TestClient(app, base_url="http://127.0.0.1") as client:
        assert client.post("/api/v1/health/enrollment-codes").status_code == 404


def test_enabled_ingestion_requires_operator_authentication() -> None:
    with pytest.raises(ValidationError, match="requires operator authentication"):
        Settings(
            api_auth_enabled=False,
            health_ingestion_enabled=True,
            health_credential_pepper=SecretStr(PEPPER),
        )


def test_delegated_device_route_still_requires_device_authentication() -> None:
    app = create_app(
        Settings(
            api_auth_enabled=True,
            api_token=SecretStr(token_hex(32)),
            health_ingestion_enabled=True,
            health_credential_pepper=SecretStr(PEPPER),
        )
    )
    with TestClient(app, base_url="http://127.0.0.1") as client:
        probe = client.get("/api/v1/health/probe")
        assert probe.status_code == 204
        assert not probe.content
        assert probe.headers["Cache-Control"] == "no-store"
        response = client.get("/api/v1/health/capabilities")
    assert response.status_code == 401
    assert response.json() == {"detail": "Device authentication required."}


def test_nearby_health_path_is_not_delegated_from_operator_auth() -> None:
    app = create_app(
        Settings(
            api_auth_enabled=True,
            api_token=SecretStr(token_hex(32)),
            health_ingestion_enabled=True,
            health_credential_pepper=SecretStr(PEPPER),
        )
    )
    with TestClient(app, base_url="http://127.0.0.1") as client:
        response = client.get("/api/v1/health/capabilities/nearby")
    assert response.status_code == 401
