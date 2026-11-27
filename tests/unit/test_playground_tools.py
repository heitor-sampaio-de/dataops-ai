import asyncio
from typing import Any
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from apps.api.main import create_app
from dataops_ai.config.settings import Settings
from dataops_ai.llm.models import Message
from dataops_ai.playground.routing import playground_call
from dataops_ai.playground.tools import (
    LogArguments,
    TableArguments,
    register_playground,
)
from dataops_ai.tools.base import ToolContext
from dataops_ai.tools.registry import ToolRegistry


@pytest.mark.parametrize(
    "question, name",
    [
        ("Did orders_daily succeed?", "airflow_get_dag_run"),
        ("Which task failed?", "airflow_get_task_instances"),
        ("Show me the error from that task.", "airflow_get_task_logs"),
        ("What columns currently exist in source.orders?", "postgres_describe_table"),
        ("What tables exist in analytics?", "postgres_list_tables"),
        ("What is CDC?", None),
    ],
)
def test_routes_are_bounded_to_grounded_inspection(
    question: str, name: str | None
) -> None:
    history = (Message(role="user", content="Show the latest run of orders_daily."),)
    call = playground_call(question, history)
    assert (call.name if call else None) == name


@pytest.mark.parametrize(
    "arguments",
    [
        {"dag_id": "production"},
        {"dag_id": "orders_daily", "run_id": "../other"},
        {"dag_id": "orders_daily", "task_id": "task/path"},
        {"dag_id": "orders_daily", "command": "anything"},
    ],
)
def test_task_log_arguments_reject_out_of_scope_input(
    arguments: dict[str, str],
) -> None:
    with pytest.raises(ValidationError):
        LogArguments.model_validate(arguments)


def test_table_arguments_reject_sql() -> None:
    with pytest.raises(ValidationError):
        TableArguments(schema_name="raw", table="orders; SELECT 1")


def test_registry_blocks_invalid_scope_before_backend() -> None:
    registry = ToolRegistry()
    register_playground(registry, Settings())
    with pytest.raises(ValidationError):
        asyncio.run(
            registry.execute(
                "airflow_get_dag",
                ToolContext(request_id=uuid4()),
                {"dag_id": "private"},
            )
        )


def test_airflow_outage_is_sanitized(monkeypatch: pytest.MonkeyPatch) -> None:
    real_client = httpx.AsyncClient

    def unavailable(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("backend-only detail", request=request)

    def failing_client(**kwargs: Any) -> httpx.AsyncClient:
        return real_client(transport=httpx.MockTransport(unavailable), **kwargs)

    monkeypatch.setattr(
        "dataops_ai.playground.clients.httpx.AsyncClient", failing_client
    )
    with TestClient(
        create_app(Settings(playground_enabled=True, api_auth_enabled=False)),
        base_url="http://127.0.0.1",
    ) as client:
        response = client.post(
            "/v1/agent/chat", json={"message": "What DAGs are available?"}
        )
    assert response.status_code == 503
    assert response.json() == {"detail": "Airflow is currently unavailable."}
