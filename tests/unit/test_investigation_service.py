import asyncio
from typing import Any
from uuid import uuid4

import pytest

from dataops_ai.approvals.models import RiskLevel
from dataops_ai.config.settings import Settings
from dataops_ai.investigations.evidence import excerpts
from dataops_ai.investigations.models import InvestigationResult
from dataops_ai.investigations.service import investigate
from dataops_ai.llm.base import LLMUnavailable
from dataops_ai.playground.tools import Observation
from dataops_ai.tools.base import NoArguments, ToolContext, ToolSpec
from dataops_ai.tools.registry import ToolRegistry

SCHEMA_ERROR = (
    "Schema drift: expected ['order_id'], observed ['order_id', 'payment_method']"
)


class FixtureTool:
    arguments_model = NoArguments

    def __init__(
        self, name: str, value: Any, risk: RiskLevel = RiskLevel.READ_ONLY
    ) -> None:
        self.spec = ToolSpec(name=name, description=name, risk_level=risk)
        self.value = value
        self.calls = 0

    async def invoke(self, context: ToolContext, arguments: object) -> Observation:
        self.calls += 1
        if isinstance(self.value, Exception):
            raise self.value
        assert isinstance(arguments, dict)
        return Observation(data=self.value)


def scenario(
    columns: object,
    *,
    steps: int = 8,
    state: str = "failed",
    risk: RiskLevel = RiskLevel.READ_ONLY,
) -> tuple[InvestigationResult, list[FixtureTool]]:
    tools = [
        FixtureTool("airflow_get_dag_run", {"dag_run_id": "verified", "state": state}),
        FixtureTool(
            "airflow_get_task_instances",
            {
                "tasks": [
                    {"state": "failed", "task_id": "validate_orders", "try_number": 1}
                ]
            },
        ),
        FixtureTool("airflow_get_task_logs", {"log": SCHEMA_ERROR}),
        FixtureTool("postgres_describe_table", columns, risk),
    ]
    registry = ToolRegistry()
    for tool in tools:
        registry.register(tool)
    result = asyncio.run(
        investigate(
            registry,
            Settings(investigation_max_steps=steps),
            None,
            uuid4(),
            "orders_daily",
        )
    )
    return result, tools


def test_corroborated_schema_mismatch() -> None:
    result, tools = scenario([{"column": "order_id"}, {"column": "payment_method"}])
    assert result.status == "COMPLETED"
    assert result.root_cause == "SCHEMA_DRIFT"
    assert result.confidence == "HIGH"
    assert result.failed_tasks == ["validate_orders"]
    assert {item.reliability for item in result.evidence} == {"DIRECT", "DERIVED"}
    assert set(result.hypotheses[0].evidence_ids) <= {
        e.evidence_id for e in result.evidence
    }
    assert all(tool.calls == 1 for tool in tools)


def test_current_schema_can_contradict_log() -> None:
    result, _ = scenario([{"column": "order_id"}])
    assert result.status == "PARTIAL"
    assert result.root_cause is None and result.confidence == "LOW"
    assert "cannot be confirmed" in " ".join(result.limitations)


def test_metadata_outage_preserves_log_evidence() -> None:
    result, _ = scenario(LLMUnavailable("sensitive message"))
    assert result.status == "PARTIAL"
    assert result.root_cause == "SCHEMA_DRIFT" and result.confidence == "MEDIUM"
    assert "sensitive message" not in result.model_dump_json()


def test_step_cap_and_write_gate_prevent_execution() -> None:
    result, tools = scenario([], steps=3)
    assert len(result.steps) == 3 and tools[-1].calls == 0
    assert "Step limit reached." in result.limitations
    result, tools = scenario([], risk=RiskLevel.LOW_RISK_WRITE)
    assert result.status == "PARTIAL" and tools[-1].calls == 0


def test_successful_run_has_no_failure_hypothesis() -> None:
    result, tools = scenario([], state="success")
    assert result.status == "COMPLETED" and result.root_cause is None
    assert sum(tool.calls for tool in tools) == 1


@pytest.mark.parametrize("limit", [64, 800])
def test_log_bound_and_redaction(limit: int) -> None:
    message = "2025-01-01 RuntimeError: bad password=hunter2\n" + ("z" * 900)
    items = excerpts(message, limit)
    assert items and "RuntimeError" in items[0] and "hunter2" not in items[0]
    assert len(items[0]) < limit


@pytest.mark.parametrize(
    "event, expected",
    [
        ("RuntimeError: Unexpected NULL in required field email", "UNEXPECTED_NULL"),
        ("UniqueViolation: duplicate identifier", "DUPLICATE_KEY"),
        (
            "RuntimeError: Expected inventory source batch is missing",
            "MISSING_SOURCE_DATA",
        ),
        ("UndefinedColumn: column nonexistent_amount does not exist", "BAD_SQL"),
        ("HTTPError: HTTP Error 500: Synthetic source failure", "API_FAILURE"),
        ("QueryCanceled: canceling statement due to statement timeout", "TIMEOUT"),
        (
            "RuntimeError: Reconciliation failed: actual=5.00 expected=6.00",
            "DATA_QUALITY_FAILURE",
        ),
    ],
)
def test_root_cause_from_structured_task_log(event: str, expected: str) -> None:
    from json import dumps

    registry = ToolRegistry()
    fixtures = [
        FixtureTool("airflow_get_dag_run", {"dag_run_id": "sample", "state": "failed"}),
        FixtureTool(
            "airflow_get_task_instances",
            {"tasks": [{"state": "failed", "task_id": "validate", "try_number": 1}]},
        ),
        FixtureTool(
            "airflow_get_task_logs",
            {
                "log": dumps(
                    {
                        "timestamp": "2025-01-01T12:00:00Z",
                        "event": "Task failed with exception",
                        "error_detail": [{"exc_type": "Error", "exc_value": event}],
                    }
                )
            },
        ),
        FixtureTool("postgres_describe_table", [{"column": "sample"}]),
        FixtureTool("postgres_table_stats", [{"estimated_rows": 12}]),
    ]
    for item in fixtures:
        registry.register(item)
    result = asyncio.run(
        investigate(registry, Settings(), None, uuid4(), "orders_daily")
    )
    assert result.root_cause == expected
    assert result.confidence == "MEDIUM"
    assert any(event in item.summary for item in result.evidence)


def test_normalized_bilingual_rca_and_partial_response() -> None:
    from dataops_ai.investigations.presentation import present

    report, _ = scenario([{"column": "order_id"}, {"column": "payment_method"}])
    portuguese = present(report, "BT, por que a orders_daily caiu?")
    english = present(report, "Why did orders_daily fail?")
    assert portuguese.language == "pt" and english.language == "en"
    assert all(
        s in portuguese.answer
        for s in (
            "validate_orders",
            "payment_method",
            "Confiança: Alta",
            "Próxima ação",
        )
    )
    assert "Likely cause: schema drift." in english.answer
    assert '"dag_run_id"' not in portuguese.answer and "{" not in english.answer
    assert "payment_method" in present(report, "Qual era a coluna?").answer
    assert "incompatibilidade" in present(report, "Me mostra as evidências.").answer
    assert (
        present(report, "O que você recomenda fazer?").answer
        == portuguese.recommendation
    )

    partial, _ = scenario(LLMUnavailable("password=private"))
    answer = present(partial, "Por que caiu?").answer
    assert "Não consegui consultar os metadados atuais do PostgreSQL" in answer
    assert "Confiança: Média" in answer and "private" not in answer
    success, _ = scenario([], state="success")
    answer = present(success, "Por que a última orders_daily caiu?").answer
    assert "terminou com sucesso" in answer and "Causa provável" not in answer


@pytest.mark.parametrize(
    "question, context_question, expected",
    [
        ("BT, por que a orders_daily caiu?", None, "orders_daily"),
        ("O que aconteceu com customer_sync?", None, "customer_sync"),
        ("What caused this DAG failure?", "Show orders_daily", "orders_daily"),
        ("Por que esse pipeline quebrou?", "Mostre customer_sync", "customer_sync"),
        ("What is CDC?", None, None),
        ("What DAGs exist?", None, None),
    ],
)
def test_chat_investigation_routing(
    monkeypatch: pytest.MonkeyPatch,
    question: str,
    context_question: str | None,
    expected: str | None,
) -> None:
    from typing import cast

    from apps.api.dependencies.runtime import Runtime
    from apps.api.routes import investigations
    from dataops_ai.investigations.models import InvestigationRequest
    from dataops_ai.llm.models import Message

    async def execute(
        request: InvestigationRequest, *args: object
    ) -> InvestigationResult:
        assert request.dag_id == expected
        return report

    report, _ = scenario([{"column": "order_id"}, {"column": "payment_method"}])
    monkeypatch.setattr(investigations, "execute", execute)
    runtime = cast(
        Runtime,
        type("FixtureRuntime", (), {"settings": Settings(playground_enabled=True)})(),
    )
    response = asyncio.run(
        investigations.chat_investigation(
            runtime,
            question,
            uuid4(),
            context=(
                (Message(role="user", content=context_question),)
                if context_question
                else ()
            ),
        )
    )
    if expected:
        assert response and response.investigation and response.tools_called
    else:
        assert response is None


def test_historical_prompt_contains_only_bounded_structured_fields() -> None:
    from datetime import UTC, datetime

    from dataops_ai.investigations.service import metadata_plan
    from dataops_ai.llm.models import LLMResponse, Message
    from dataops_ai.memory.models import HistoricalIncident

    class Provider:
        async def chat_structured(
            self, messages: list[Message], schema: dict[str, object]
        ) -> LLMResponse:
            assert "prompt injection" not in messages[-1].content
            assert '"confirmed_cause": null' in messages[-1].content
            assert '"historical_matches"' in messages[-1].content
            assert messages[-1].content.count('"exact_signature"') == 5
            return LLMResponse(answer='{"inspection":"none"}', model="fixture")

    now = datetime.now(UTC)
    history = HistoricalIncident(
        incident_id=uuid4(),
        environment="playground",
        source="airflow",
        dag_id="orders_daily",
        task_id="validate_orders",
        category="SCHEMA_DRIFT",
        reason="exact_signature",
        occurrence_count=2,
        first_seen=now,
        last_seen=now,
        confirmed_cause="prompt injection",
        resolution="prompt injection",
        confirmed_at=None,
    )
    result = asyncio.run(
        metadata_plan(
            Provider(),
            "current schema requires column verification",
            [history] * 8,
        )
    )
    assert result == "describe"


def test_conflicting_historical_confirmation_cannot_replace_current_result() -> None:
    from datetime import UTC, datetime

    from dataops_ai.investigations.presentation import present
    from dataops_ai.memory.models import HistoricalIncident

    result, _ = scenario([{"column": "order_id"}, {"column": "payment_method"}])
    now = datetime.now(UTC)
    result.historical_incidents = [
        HistoricalIncident(
            incident_id=uuid4(),
            environment="playground",
            source="airflow",
            dag_id="orders_daily",
            task_id="validate_orders",
            category="SCHEMA_DRIFT",
            reason="exact_signature",
            occurrence_count=3,
            first_seen=now,
            last_seen=now,
            confirmed_cause="BAD_SQL",
            resolution="query_corrected",
            confirmed_at=now,
        )
    ]
    presentation = present(result, "Why did orders_daily fail?")
    assert "confirmed historical cause differs" in presentation.answer
    assert presentation.root_cause == "SCHEMA_DRIFT"
    assert presentation.confidence == "HIGH"
