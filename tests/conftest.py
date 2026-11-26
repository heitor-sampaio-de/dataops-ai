import pytest


@pytest.fixture(autouse=True)
def isolate_deployment_security(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATAOPS_API_HOST", "127.0.0.1")
    monkeypatch.setenv("DATAOPS_API_AUTH_ENABLED", "false")
    monkeypatch.setenv("DATAOPS_API_PUBLIC_HEALTH", "false")
    monkeypatch.setenv("DATAOPS_ALLOWED_ORIGINS", "")
