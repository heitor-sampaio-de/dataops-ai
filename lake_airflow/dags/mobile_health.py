"""Manual synthetic mobile-health DAGs for a future isolated deployment."""

# mypy: ignore-errors
from datetime import UTC, datetime

from airflow.sdk import DAG, task

from dataops_ai.lake.mobile_worker import run_mobile


def workflow(name: str, stage: str) -> DAG:
    with DAG(
        dag_id=name,
        start_date=datetime(2026, 1, 1, tzinfo=UTC),
        schedule=None,
        catchup=False,
        max_active_runs=1,
        tags=["synthetic", "mobile", "lake"],
    ) as dag:

        @task(do_xcom_push=False)
        def execute() -> None:
            run_mobile(stage)

        execute()
    return dag


mobile_health_ingestion = workflow("mobile_health_ingestion", "bronze")
mobile_health_silver = workflow("mobile_health_silver", "silver")
mobile_health_gold = workflow("mobile_health_gold", "gold")
mobile_health_data_quality = workflow("mobile_health_data_quality", "quality")
