"""Opt-in acceptance against operator-prepared synthetic Airflow runs."""

import asyncio
import json
import os
from time import perf_counter
from uuid import uuid4

import httpx
import pytest

from dataops_ai.config.settings import Settings
from dataops_ai.investigations.service import investigate
from dataops_ai.llm.ollama import OllamaProvider
from dataops_ai.playground.clients import AirflowClient
from dataops_ai.playground.tools import DagName, register_playground
from dataops_ai.tools.registry import ToolRegistry

CASES: tuple[tuple[DagName, str, str, str], ...] = (
    ("orders_daily", "schema-drift", "validate_orders", "SCHEMA_DRIFT"),
    ("customer_sync", "unexpected-null", "validate_customers", "UNEXPECTED_NULL"),
    ("orders_daily", "duplicate-key", "validate_orders", "DUPLICATE_KEY"),
    (
        "inventory_snapshot",
        "missing-source-data",
        "extract_inventory",
        "MISSING_SOURCE_DATA",
    ),
    ("sales_aggregation", "bad-sql", "aggregate_daily_sales", "BAD_SQL"),
    ("customer_sync", "api-failure", "extract_customers", "API_FAILURE"),
    ("customer_sync", "timeout", "validate_customers", "TIMEOUT"),
    (
        "sales_aggregation",
        "data-quality-failure",
        "validate_totals",
        "DATA_QUALITY_FAILURE",
    ),
)


@pytest.mark.skipif(
    os.getenv("DATAOPS_TEST_INVESTIGATIONS") != "1",
    reason="Requires controlled Airflow runs with the documented run ID prefixes",
)
def test_live_rca_evaluation() -> None:
    async def evaluate() -> dict[str, float]:
        config = Settings(ollama_model="qwen2.5:3b")
        airflow = AirflowClient(config)
        registry = ToolRegistry()
        register_playground(registry, config)
        run_hits = task_hits = cause_hits = unsupported = claims = coverage = steps = 0
        latencies: list[float] = []
        async with httpx.AsyncClient(
            base_url=str(config.ollama_url), trust_env=False, timeout=15
        ) as client:
            provider = OllamaProvider(client, config.ollama_model, 15)
            for dag, slug, task, cause in CASES:
                runs = await airflow.runs(dag, 20)
                known = next(
                    (
                        run
                        for run in runs
                        if run["state"] == "failed"
                        and run["dag_run_id"].startswith(f"phase4-{slug}-")
                    ),
                    None,
                )
                assert known is not None, f"Prepare a synthetic {dag}/{slug} run first."
                start = perf_counter()
                result = await investigate(
                    registry, config, provider, uuid4(), dag, run_id=known["dag_run_id"]
                )
                latencies.append((perf_counter() - start) * 1000)
                facts = " ".join(item.summary.lower() for item in result.evidence)
                if cause == "UNEXPECTED_NULL":
                    assert "email" in facts
                if cause == "API_FAILURE":
                    assert "500" in facts and "try_number" in facts
                if cause == "TIMEOUT":
                    assert all(
                        field in facts
                        for field in ("timeout", "duration", "try_number")
                    )
                if cause == "DATA_QUALITY_FAILURE":
                    assert "actual=" in facts and "expected=" in facts
                run_hits += result.run_id == known["dag_run_id"]
                task_hits += task in result.failed_tasks
                cause_hits += result.root_cause == cause
                steps += len(result.steps)
                evidence_tools = {item.tool for item in result.evidence}
                coverage += len(
                    evidence_tools
                    & {
                        "airflow_get_dag_run",
                        "airflow_get_task_instances",
                        "airflow_get_task_logs",
                    }
                )
                claims += (result.run_id is not None) + len(result.failed_tasks)
                unsupported += (
                    result.run_id is not None and result.run_id != known["dag_run_id"]
                ) + sum(item != task for item in result.failed_tasks)
                assert all(
                    set(hypothesis.evidence_ids)
                    <= {e.evidence_id for e in result.evidence}
                    for hypothesis in result.hypotheses
                )
        count = len(CASES)
        return {
            "failed_run_accuracy": run_hits / count,
            "failed_task_accuracy": task_hits / count,
            "root_cause_accuracy": cause_hits / count,
            "unsupported_claim_rate": unsupported / max(claims, 1),
            "evidence_recall": coverage / (count * 3),
            "mean_steps": steps / count,
            "mean_latency_ms": sum(latencies) / count,
            "p95_latency_ms": sorted(latencies)[-1],  # nearest rank for eight runs
        }

    scores = asyncio.run(evaluate())
    print(json.dumps(scores, indent=2))
    assert scores["failed_run_accuracy"] >= 0.95
    assert scores["failed_task_accuracy"] >= 0.95
    assert scores["root_cause_accuracy"] >= 0.85
    assert scores["unsupported_claim_rate"] <= 0.05


@pytest.mark.skipif(
    os.getenv("DATAOPS_TEST_INVESTIGATIONS") != "1",
    reason="Requires a migrated application database and prepared synthetic runs",
)
def test_investigation_api_and_context(monkeypatch: pytest.MonkeyPatch) -> None:
    from uuid import UUID

    from fastapi.testclient import TestClient
    from sqlalchemy import delete
    from sqlalchemy.ext.asyncio import AsyncSession

    from apps.api.main import create_app
    from dataops_ai.db.models import ChatSession, InvestigationRecord
    from dataops_ai.db.session import create_engine
    from dataops_ai.llm.base import LLMUnavailable
    from dataops_ai.playground.clients import MetadataClient

    settings = Settings(
        playground_enabled=True, api_auth_enabled=True, ollama_model="qwen2.5:3b"
    )
    headers = {"Authorization": f"Bearer {settings.api_token.get_secret_value()}"}
    reports: list[UUID] = []
    sessions: list[UUID] = []

    async def cleanup() -> None:
        engine = create_engine(settings)
        try:
            async with AsyncSession(engine) as db, db.begin():
                await db.execute(
                    delete(InvestigationRecord).where(
                        InvestigationRecord.id.in_(reports)
                    )
                )
                await db.execute(
                    delete(ChatSession).where(ChatSession.id.in_(sessions))
                )
        finally:
            await engine.dispose()

    try:
        with TestClient(create_app(settings), base_url="http://127.0.0.1") as api:
            assert api.get("/v1/investigations").status_code == 401
            api.headers.update(headers)
            response = api.post(
                "/v1/investigations",
                json={"query": "Why did the latest successful orders_daily run fail?"},
            )
            assert response.status_code == 201, response.text
            result = response.json()
            reports.append(UUID(result["investigation_id"]))
            assert result["status"] == "COMPLETED"
            assert "success" in result["summary"]
            assert result["root_cause"] is None and not result["failed_tasks"]

            runs = asyncio.run(AirflowClient(settings).runs("orders_daily", 20))
            drift_id = next(
                row["dag_run_id"]
                for row in runs
                if row["dag_run_id"].startswith("phase4-schema-drift-")
            )

            response = api.post(
                "/v1/investigations", json={"query": "Why did orders_daily fail?"}
            )
            assert response.status_code == 201, response.text
            full = response.json()
            reports.append(UUID(full["investigation_id"]))
            assert full["run_id"] == drift_id
            assert full["root_cause"] == "SCHEMA_DRIFT" and full["confidence"] == "HIGH"
            assert "validate_orders" in full["failed_tasks"]
            assert {item["tool"] for item in full["evidence"]} >= {
                "postgres_describe_table",
                "airflow_get_task_logs",
            }

            response = api.post(
                "/v1/agent/chat", json={"message": "BT, por que a orders_daily caiu?"}
            )
            assert response.status_code == 200, response.text
            turn = response.json()
            view = turn["investigation"]
            reports.append(UUID(view["investigation_id"]))
            assert view["language"] == "pt" and view["confidence"] == "HIGH"
            assert view["root_cause"] == "SCHEMA_DRIFT"
            assert all(
                text in turn["answer"]
                for text in (
                    "validate_orders",
                    "payment_method",
                    "Confiança",
                    "Próxima ação",
                )
            )
            assert "{" not in turn["answer"] and '"dag_run_id"' not in turn["answer"]
            assert "airflow_get_task_logs" in turn["tools_called"]

            async def unavailable(
                client: MetadataClient, schema: str, table: str
            ) -> object:
                raise LLMUnavailable("metadata source unavailable")

            monkeypatch.setattr(MetadataClient, "table", unavailable)
            result = api.post(
                "/v1/investigations",
                json={"query": "Why did orders_daily fail?", "run_id": drift_id},
            )
            assert result.status_code == 201, result.text
            partial = result.json()
            identity = partial["investigation_id"]
            reports.append(UUID(identity))
            assert partial["status"] == "PARTIAL"
            assert partial["root_cause"] == "SCHEMA_DRIFT"
            assert partial["confidence"] == "MEDIUM"
            assert "postgres_describe_table" in " ".join(partial["limitations"])
            assert api.get(f"/v1/investigations/{identity}").json() == partial
            assert (
                api.get(f"/v1/investigations/{identity}/evidence").json()
                == partial["evidence"]
            )

            session = api.post(
                "/v1/chat/sessions", json={"title": "Phase 4 acceptance"}
            )
            assert session.status_code == 201, session.text
            sessions.append(UUID(session.json()["id"]))
            path = f"/v1/chat/sessions/{sessions[-1]}/messages"
            response = api.post(
                path, json={"message": f"Why did orders_daily fail? run_id: {drift_id}"}
            )
            assert response.status_code == 201, response.text
            assistant = response.json()["assistant"]
            assert assistant["investigation"]["type"] == "investigation"
            follow_up = api.post(path, json={"message": "Which task failed?"})
            assert follow_up.status_code == 201, follow_up.text
            assistant = follow_up.json()["assistant"]
            assert "validate_orders" in assistant["content"]
            assert assistant["tools_called"] == []

            customer_runs = asyncio.run(
                AirflowClient(settings).runs("customer_sync", 20)
            )
            null_id = next(
                row["dag_run_id"]
                for row in customer_runs
                if row["dag_run_id"].startswith("phase4-unexpected-null-")
            )
            api_id = next(
                row["dag_run_id"]
                for row in customer_runs
                if row["dag_run_id"].startswith("phase4-api-failure-")
            )
            response = api.post(
                path, json={"message": f"Por que customer_sync caiu? run_id: {null_id}"}
            )
            assert response.status_code == 201, response.text
            assistant = response.json()["assistant"]
            assert assistant["investigation"]["root_cause"] == "UNEXPECTED_NULL"
            assert "campo obrigatório email" in assistant["content"]
            response = api.post(
                path,
                json={
                    "message": f"Mostre a execução de customer_sync. run_id: {api_id}"
                },
            )
            assert response.status_code == 201, response.text
            response = api.post(
                path, json={"message": "O que aconteceu com essa execução?"}
            )
            assert response.status_code == 201, response.text
            assistant = response.json()["assistant"]
            assert assistant["investigation"]["root_cause"] == "API_FAILURE"
            assert "HTTP 500" in assistant["content"]
            assert "Tentativas adicionais" in assistant["content"]
    finally:
        asyncio.run(cleanup())
