"""Manual synthetic DAGs for an isolated macOS Airflow worker deployment."""

# mypy: ignore-errors
from datetime import UTC, datetime

from airflow.sdk import DAG, get_current_context, task

from dataops_ai.lake.worker import run


def workflow(name: str, stage: str) -> DAG:
    with DAG(
        dag_id=name,
        start_date=datetime(2026, 1, 1, tzinfo=UTC),
        schedule=None,
        catchup=False,
        max_active_runs=1,
        tags=["synthetic", "lake"],
    ) as dag:

        @task(do_xcom_push=False)
        def execute() -> None:
            config = get_current_context()["dag_run"].conf or {}
            run(stage, int(config.get("start", 0)), int(config.get("stop", 100_000)))

        execute()
    return dag


personal_health_ingestion = workflow("personal_health_ingestion", "bronze")
personal_health_silver = workflow("personal_health_silver", "silver")
personal_health_gold = workflow("personal_health_gold", "gold")
personal_health_data_quality = workflow("personal_health_data_quality", "quality")
