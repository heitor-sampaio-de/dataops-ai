import asyncio
import os
import subprocess
from time import monotonic
from uuid import uuid4

import httpx
import psycopg
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.main import create_app
from dataops_ai.config.settings import Settings
from dataops_ai.db.models import ChatSession
from dataops_ai.db.session import create_engine
from dataops_ai.playground import operator
from dataops_ai.playground.clients import DAGS, AirflowClient, MetadataClient

pytestmark = pytest.mark.skipif(
    os.getenv("DATAOPS_TEST_PLAYGROUND") != "1",
    reason="Requires the private Playground, migrated PostgreSQL, and native Ollama",
)

COMPOSE = [
    "docker",
    "compose",
    "--env-file",
    ".env",
    "--env-file",
    ".env.playground-operator",
    "-f",
    "docker-compose.yml",
    "-f",
    "docker-compose.playground.yml",
    "exec",
    "-T",
    "airflow",
    "airflow",
    "dags",
    "trigger",
]


async def run_and_wait(airflow: AirflowClient, dag: str, label: str) -> str:
    run_id = f"phase3-{label}-{uuid4().hex[:8]}"
    subprocess.run([*COMPOSE, dag, "--run-id", run_id], check=True, capture_output=True)
    deadline = monotonic() + 60
    while monotonic() < deadline:
        run = await airflow.run(dag, run_id)
        if run and run["state"] in {"success", "failed"}:
            assert run["state"] == ("success" if label == "clean" else "failed"), run
            return run_id
        await asyncio.sleep(1)
    pytest.fail(f"Timed out waiting for {dag} run {run_id}")


def test_playground_acceptance(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATAOPS_OLLAMA_MODEL", "qwen2.5:3b")
    config = Settings(playground_enabled=True, api_auth_enabled=True)
    airflow = AirflowClient(config)
    headers = {"Authorization": f"Bearer {config.api_token.get_secret_value()}"}
    conversation = None

    async def delete_conversation() -> None:
        engine = create_engine(config)
        try:
            async with AsyncSession(engine) as db, db.begin():
                await db.execute(
                    delete(ChatSession).where(ChatSession.id == conversation)
                )
        finally:
            await engine.dispose()

    async def check_viewer_denied() -> None:
        async with httpx.AsyncClient(
            base_url=str(config.playground_airflow_url)
        ) as client:
            auth = await client.post(
                "/auth/token",
                json={
                    "username": "dataops-viewer",
                    "password": config.playground_airflow_password.get_secret_value(),
                },
            )
            auth.raise_for_status()
            result = await client.post(
                "/api/v2/dags/orders_daily/dagRuns",
                headers={"Authorization": f"Bearer {auth.json()['access_token']}"},
                json={
                    "dag_run_id": f"viewer-denied-{uuid4().hex}",
                    "logical_date": None,
                },
            )
            assert result.status_code == 403

    assert operator.active_failures() == {}, "Clear active failures before this test"
    operator.reset()
    try:
        asyncio.run(check_viewer_denied())
        with (
            operator.connect(
                operator.DATABASE,
                operator.READER,
                config.playground_db_password.get_secret_value(),
            ) as reader,
            pytest.raises(psycopg.errors.InsufficientPrivilege),
        ):
            reader.execute("SET TRANSACTION READ WRITE")
            reader.execute("DELETE FROM source.orders")

        with operator.worker_connection() as worker:
            seeded = worker.execute("""
                SELECT (SELECT count(*) FROM source.customers),
                    (SELECT count(*) FROM source.products),
                    (SELECT count(*) FROM source.orders),
                    (SELECT count(*) FROM source.order_items),
                    (SELECT count(*) FROM source.payments),
                    (SELECT count(*) FROM source.inventory)
            """).fetchone()
            assert seeded == (10000, 1000, 50000, 100000, 50000, 1000)

        for dag in (
            "orders_daily",
            "customer_sync",
            "sales_aggregation",
            "inventory_snapshot",
        ):
            asyncio.run(run_and_wait(airflow, dag, "clean"))
        with operator.worker_connection() as worker:
            counts = worker.execute("""
                SELECT (SELECT count(*) FROM staging.orders_clean),
                    (SELECT sum(order_count) FROM analytics.daily_sales),
                    (SELECT sum(gross_sales) FROM analytics.daily_sales) =
                        (SELECT sum(total_amount) FROM source.orders)
            """).fetchone()
            assert counts == (50000, 50000, True)

        operator.set_failure("orders_daily", "unexpected_null")
        failed = asyncio.run(run_and_wait(airflow, "orders_daily", "unexpected-null"))
        log = asyncio.run(airflow.log("orders_daily", failed, "validate_orders"))
        assert "Unexpected NULL" in log["log"]

        operator.set_failure("orders_daily", "schema_drift")
        drift = asyncio.run(run_and_wait(airflow, "orders_daily", "schema-drift"))
        with operator.worker_connection() as worker:
            assert worker.execute(
                "SELECT failure_type FROM control.incident_evidence WHERE run_id=%s",
                (drift,),
            ).fetchone() == ("schema_drift",)

        with TestClient(create_app(config), base_url="http://127.0.0.1") as api:
            assert api.get("/v1/playground/status").status_code == 401
            api.headers.update(headers)
            assert api.get("/v1/playground/status").status_code == 200
            catalog = api.get("/v1/tools").json()
            assert (
                len(
                    [
                        tool
                        for tool in catalog
                        if tool["name"].startswith(("airflow_", "postgres_"))
                        and tool["risk_level"] == "READ_ONLY"
                    ]
                )
                == 10
            )

            response = api.post(
                "/v1/agent/chat", json={"message": "What DAGs are available?"}
            )
            assert response.status_code == 200, response.text
            assert response.json()["tools_called"] == ["airflow_list_dags"]
            assert all(dag in response.json()["answer"] for dag in DAGS)
            response = api.post(
                "/v1/chat/sessions", json={"title": "Playground acceptance"}
            )
            assert response.status_code == 201, response.text
            conversation = response.json()["id"]
            for question, tools, observed in (
                ("Did orders_daily succeed?", ["airflow_get_dag_run"], '"failed"'),
                (
                    "Which task failed?",
                    ["airflow_get_task_instances"],
                    "validate_orders",
                ),
                (
                    "Show me the error from that task.",
                    ["airflow_get_task_logs"],
                    "Schema drift",
                ),
                (
                    "What columns currently exist in source.orders?",
                    ["postgres_describe_table"],
                    "payment_method",
                ),
                ("What is CDC?", [], ""),
            ):
                response = api.post(
                    f"/v1/chat/sessions/{conversation}/messages",
                    json={"message": question},
                )
                assert response.status_code == 201, response.text
                answer = response.json()["assistant"]
                assert answer["tools_called"] == tools, answer
                assert observed in answer["content"], answer
    finally:
        operator.set_failure("orders_daily", None)
        operator.reset()
        if conversation is not None:
            asyncio.run(delete_conversation())
    assert operator.active_failures() == {}
    assert not any(
        row["column"] == "payment_method"
        for row in asyncio.run(MetadataClient(config).table("source", "orders"))
    )
