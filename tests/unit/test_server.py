import sys
from typing import Any

import pytest
import uvicorn

from apps.api import server


def test_launcher_uses_configured_binding(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATAOPS_API_HOST", "127.0.0.1")
    monkeypatch.setenv("DATAOPS_API_PORT", "9123")
    monkeypatch.setattr(sys, "argv", ["server"])
    observed: dict[str, Any] = {}

    def record(app: str, **kwargs: Any) -> None:
        observed.update(kwargs)
        assert app == "apps.api.main:app"

    monkeypatch.setattr(uvicorn, "run", record)
    server.main()
    assert (observed["host"], observed["port"], observed["reload"]) == (
        "127.0.0.1",
        9123,
        False,
    )
