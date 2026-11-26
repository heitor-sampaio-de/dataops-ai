import pytest
from pydantic import ValidationError

from dataops_ai.config.settings import Settings


def test_environment_configuration(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATAOPS_OLLAMA_MODEL", "test-model")
    monkeypatch.setenv("DATAOPS_DB_PASSWORD", "a:p@ss%word")
    settings = Settings()
    assert settings.ollama_model == "test-model"
    assert settings.database_url.password == "a:p@ss%word"
    assert "a:p@ss%word" not in repr(settings)


def test_invalid_port(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATAOPS_DB_PORT", "70000")
    with pytest.raises(ValidationError):
        Settings()


def test_api_binding_requires_authentication(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATAOPS_API_HOST", "0.0.0.0")
    monkeypatch.setenv("DATAOPS_API_PORT", "9000")
    monkeypatch.setenv("DATAOPS_API_AUTH_ENABLED", "false")
    with pytest.raises(ValidationError, match="Non-loopback"):
        Settings()
    monkeypatch.setenv("DATAOPS_API_AUTH_ENABLED", "true")
    monkeypatch.setenv("DATAOPS_API_TOKEN", "short")
    with pytest.raises(ValidationError, match="high-entropy"):
        Settings()
    monkeypatch.setenv("DATAOPS_API_TOKEN", "synthetic-only-0123456789-abcdefghijkl")
    settings = Settings()
    assert (settings.api_host, settings.api_port) == ("0.0.0.0", 9000)
    assert "synthetic-only-0123456789-abcdefghijkl" not in repr(settings)


def test_cors_rejects_wildcard_and_cleartext_remote_origin(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for value in (
        "*",
        "https://*.example.com",
        "http://example.com",
        "https://example.com/path",
    ):
        monkeypatch.setenv("DATAOPS_ALLOWED_ORIGINS", value)
        with pytest.raises(ValidationError, match="CORS"):
            Settings()
    monkeypatch.setenv(
        "DATAOPS_ALLOWED_ORIGINS", "http://localhost:3000, https://example.com"
    )
    assert Settings().cors_origins == ["http://localhost:3000", "https://example.com"]
