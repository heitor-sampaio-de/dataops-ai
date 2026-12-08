"""Manual-only independent DR backup."""

# mypy: ignore-errors
import os
import subprocess
import sys
from datetime import UTC, datetime

from airflow.sdk import DAG, get_current_context, task

with DAG(
    dag_id="dataops_independent_backup",
    schedule=None,
    catchup=False,
    start_date=datetime(2026, 1, 1, tzinfo=UTC),
    max_active_runs=1,
    tags=["synthetic", "backup"],
) as dataops_independent_backup:

    @task(do_xcom_push=False)
    def publish() -> None:
        config = get_current_context()["dag_run"].conf
        env = {
            **os.environ,
            "DATAOPS_BACKUP_RUN": config["snapshot_id"],
            "DATAOPS_BACKUP_MODE": config["mode"],
        }
        subprocess.run(
            [
                os.environ.get("DATAOPS_BACKUP_PYTHON", sys.executable),
                "-m",
                "dataops_ai.lake.independent_backup",
            ],
            env=env,
            check=True,
            timeout=1800,
        )

    publish()
