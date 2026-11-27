from collections.abc import Awaitable, Callable
from time import perf_counter
from typing import Annotated, Any, Literal

from prometheus_client import Counter
from pydantic import BaseModel, Field

from dataops_ai.approvals.models import RiskLevel
from dataops_ai.config.settings import Settings
from dataops_ai.observability.logging import logger
from dataops_ai.playground.clients import AirflowClient, MetadataClient
from dataops_ai.tools.base import NoArguments, ToolContext, ToolSpec
from dataops_ai.tools.registry import ToolRegistry

DagName = Literal[
    "customer_sync", "orders_daily", "sales_aggregation", "inventory_snapshot"
]
SchemaName = Literal["source", "raw", "staging", "analytics"]
Identifier = Annotated[str, Field(pattern=r"^[a-zA-Z0-9_][a-zA-Z0-9_.:+-]{0,249}$")]
Scope = Literal["AIRFLOW_METADATA", "POSTGRES_METADATA"]

CALLS = Counter("playground_tool_calls_total", "Playground tool calls", ["domain"])
ERRORS = Counter("playground_tool_errors_total", "Playground tool errors", ["domain"])


class DagArguments(BaseModel, extra="forbid"):
    dag_id: DagName


class RunsArguments(DagArguments):
    limit: int = Field(default=5, ge=1, le=20)


class RunArguments(DagArguments):
    run_id: Identifier | None = None


class LogArguments(RunArguments):
    task_id: Identifier | None = None


class SchemaArguments(BaseModel, extra="forbid"):
    schema_name: SchemaName


class TableArguments(SchemaArguments):
    table: Annotated[str, Field(pattern=r"^[a-z_][a-z0-9_]{0,62}$")]


class Observation(BaseModel):
    data: Any


class ReadTool[Arguments: BaseModel]:
    def __init__(
        self,
        name: str,
        scope: Scope,
        description: str,
        facts: tuple[str, ...],
        arguments_model: type[Arguments],
        read: Callable[[Arguments], Awaitable[Any]],
    ) -> None:
        self.spec = ToolSpec(
            name=name,
            description=description,
            scope=scope,
            risk_level=RiskLevel.READ_ONLY,
            data_available=facts,
        )
        self.arguments_model = arguments_model
        self.read = read

    async def invoke(self, context: ToolContext, arguments: object) -> Observation:
        args = self.arguments_model.model_validate(arguments)
        fields = {
            "request_id": str(context.request_id),
            "tool": self.spec.name,
            **args.model_dump(include={"dag_id", "run_id"}, exclude_none=True),
        }
        domain = self.spec.name.split("_", 1)[0]
        CALLS.labels(domain).inc()
        start = perf_counter()
        try:
            data = await self.read(args)
        except Exception:
            ERRORS.labels(domain).inc()
            logger.warning("playground_inspection_failed", extra={"fields": fields})
            raise
        if isinstance(data, dict):
            fields.update(
                {
                    key: data[key]
                    for key in ("dag_id", "dag_run_id", "run_id")
                    if key in data
                }
            )
        fields["duration_ms"] = round((perf_counter() - start) * 1000)
        logger.info("playground_inspection_completed", extra={"fields": fields})
        return Observation(data=data)


def register_playground(registry: ToolRegistry, settings: Settings) -> None:
    airflow = AirflowClient(settings)
    postgres = MetadataClient(settings)
    registry.register(
        ReadTool[NoArguments](
            "airflow_list_dags",
            "AIRFLOW_METADATA",
            "List the Playground DAGs.",
            ("dag IDs", "descriptions", "paused state"),
            NoArguments,
            lambda _: airflow.dags(),
        )
    )
    registry.register(
        ReadTool[DagArguments](
            "airflow_get_dag",
            "AIRFLOW_METADATA",
            "Inspect one Playground DAG.",
            ("description", "paused state"),
            DagArguments,
            lambda a: airflow.dag(a.dag_id),
        )
    )
    registry.register(
        ReadTool[RunsArguments](
            "airflow_list_dag_runs",
            "AIRFLOW_METADATA",
            "List recent runs of one DAG.",
            ("run IDs", "states", "timestamps"),
            RunsArguments,
            lambda a: airflow.runs(a.dag_id, a.limit),
        )
    )
    registry.register(
        ReadTool[RunArguments](
            "airflow_get_dag_run",
            "AIRFLOW_METADATA",
            "Get one run or the latest run.",
            ("run ID", "state", "duration"),
            RunArguments,
            lambda a: airflow.run(a.dag_id, a.run_id),
        )
    )
    registry.register(
        ReadTool[RunArguments](
            "airflow_get_task_instances",
            "AIRFLOW_METADATA",
            "Inspect task states and attempts for a DAG run.",
            ("tasks", "states", "attempts"),
            RunArguments,
            lambda a: airflow.tasks(a.dag_id, a.run_id),
        )
    )
    registry.register(
        ReadTool[LogArguments](
            "airflow_get_task_logs",
            "AIRFLOW_METADATA",
            "Read a bounded log for a DAG task attempt.",
            ("run ID", "task ID", "log"),
            LogArguments,
            lambda a: airflow.log(a.dag_id, a.run_id, a.task_id),
        )
    )
    registry.register(
        ReadTool[NoArguments](
            "postgres_list_schemas",
            "POSTGRES_METADATA",
            "List Playground data zones.",
            ("schemas",),
            NoArguments,
            lambda _: postgres.schemas(),
        )
    )
    registry.register(
        ReadTool[SchemaArguments](
            "postgres_list_tables",
            "POSTGRES_METADATA",
            "List relations in a Playground schema.",
            ("tables", "relation types"),
            SchemaArguments,
            lambda a: postgres.tables(a.schema_name),
        )
    )
    registry.register(
        ReadTool[TableArguments](
            "postgres_describe_table",
            "POSTGRES_METADATA",
            "Inspect a Playground table definition.",
            ("columns", "types", "nullability"),
            TableArguments,
            lambda a: postgres.table(a.schema_name, a.table),
        )
    )
    registry.register(
        ReadTool[TableArguments](
            "postgres_table_stats",
            "POSTGRES_METADATA",
            "Inspect approximate row counts and disk usage.",
            ("estimated rows", "bytes"),
            TableArguments,
            lambda a: postgres.stats(a.schema_name, a.table),
        )
    )
