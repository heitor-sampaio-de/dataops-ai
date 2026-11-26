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
