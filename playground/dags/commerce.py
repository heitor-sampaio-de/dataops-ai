"""Manually triggered, reproducible commerce DAGs."""

# mypy: ignore-errors
from datetime import UTC, datetime, timedelta

from airflow.sdk import dag, get_current_context, task
from playground_pipeline import STEPS, run_step


def create_dag(dag_id: str):
    @dag(
        dag_id=dag_id,
        schedule=None,
        start_date=datetime(2025, 1, 1, tzinfo=UTC),
        catchup=False,
        max_active_runs=1,
        tags=["dataops-playground"],
        default_args={"retries": 0, "execution_timeout": timedelta(minutes=2)},
    )
    def commerce():
        @task
        def step(step_name: str) -> None:
            context = get_current_context()
            run_step(dag_id, context["run_id"], step_name)

        previous = None
        for step_name in STEPS[dag_id]:
            current = step.override(task_id=step_name)(step_name)
            if previous is not None:
                previous >> current
            previous = current

    return commerce()


for name in STEPS:
    globals()[name] = create_dag(name)
