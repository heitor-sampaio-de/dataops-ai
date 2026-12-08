"""Manual DR backup with an opt-in synthetic scheduling qualification."""

# mypy: ignore-errors
import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta

from airflow.sdk import DAG, get_current_context, task
from airflow.timetables.interval import CronDataIntervalTimetable


def isolated_schedule_enabled() -> bool:
    return (
        os.environ.get("DATAOPS_BACKUP_TEST_SCHEDULE") == "1"
        and os.environ.get("DATAOPS_HEALTH_SYNTHETIC_ONLY") == "true"
        and os.environ.get("DATAOPS_DB_HOST") == "127.0.0.1"
        and os.environ.get("DATAOPS_DB_NAME")
        in {"dataops_backup_qualification", "dataops_aws_primary_qualification"}
        and (port := os.environ.get("DATAOPS_DB_PORT", "")).isascii()
        and port.isdecimal()
        and 1024 < int(port) <= 65535
        and int(port) != 5432
    )


with DAG(
    dag_id="dataops_independent_backup",
    schedule=(
        CronDataIntervalTimetable("*/15 * * * *", timezone="UTC")
        if isolated_schedule_enabled()
        else None
    ),
    catchup=False,
    start_date=datetime(2026, 1, 1, tzinfo=UTC),
    max_active_runs=1,
    dagrun_timeout=timedelta(minutes=14) if isolated_schedule_enabled() else None,
    tags=["synthetic", "backup"],
) as dataops_independent_backup:

    @task(
        do_xcom_push=False,
        retries=1 if isolated_schedule_enabled() else 0,
        retry_delay=timedelta(minutes=2),
    )
    def publish() -> None:
        context = get_current_context()
        run = context["dag_run"]
        if run.run_type == "scheduled":
            if not isolated_schedule_enabled():
                raise RuntimeError(
                    "Scheduled backup requires the isolated synthetic runtime."
                )
            identifier = context["data_interval_end"].in_timezone("UTC")
            config = {
                "snapshot_id": identifier.strftime("scheduled-%Y%m%dT%H%M%SZ"),
                "mode": "incremental",
            }
        else:
            config = run.conf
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
            timeout=540 if run.run_type == "scheduled" else 1800,
        )

    publish()
