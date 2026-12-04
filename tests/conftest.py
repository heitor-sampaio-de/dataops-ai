import pytest


@pytest.fixture(autouse=True)
def isolate_deployment_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATAOPS_API_HOST", "127.0.0.1")
    monkeypatch.setenv("DATAOPS_API_AUTH_ENABLED", "false")
    monkeypatch.setenv("DATAOPS_API_PUBLIC_HEALTH", "false")
    monkeypatch.setenv("DATAOPS_ALLOWED_ORIGINS", "")
    monkeypatch.setenv("DATAOPS_OLLAMA_MODEL", "")
    monkeypatch.setenv("DATAOPS_PLAYGROUND_ENABLED", "false")
    monkeypatch.setenv("DATAOPS_MEMORY_ENABLED", "false")
    monkeypatch.setenv("DATAOPS_HEALTH_INGESTION_ENABLED", "false")
    monkeypatch.setenv("DATAOPS_HEALTH_SYNTHETIC_ONLY", "true")
    monkeypatch.setenv("DATAOPS_LAKE_ENABLED", "false")
