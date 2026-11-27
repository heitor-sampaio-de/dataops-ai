"""Operator-only provisioning and writes in the disposable playground database."""

import json
import os
from pathlib import Path
from secrets import token_hex
from typing import Any

import psycopg
from dotenv import dotenv_values
from psycopg import sql

from dataops_ai.config.settings import Settings

DATABASE = "dataops_playground"
AIRFLOW_DB = "dataops_airflow"
WRITER = "dataops_playground_worker"
READER = "dataops_playground_reader"
AIRFLOW_ROLE = "dataops_airflow_owner"
OPERATOR_ENV = Path(".env.playground-operator")
READER_ENV = Path(".env.playground")
PASSWORD_FILE = Path(".playground-runtime/passwords.json")
SEED = Path(__file__).resolve().parents[3] / "playground/sql/seed.sql"
FAILURES = {
    "customer_sync": {"api_failure", "timeout", "unexpected_null"},
    "orders_daily": {
        "schema_drift",
        "unexpected_null",
        "duplicate_key",
        "missing_source_data",
    },
    "sales_aggregation": {"bad_sql", "data_quality_failure"},
    "inventory_snapshot": {"unexpected_null", "missing_source_data"},
}


def private_write(path: Path, value: str) -> None:
    path.parent.mkdir(mode=0o700, exist_ok=True)
    with os.fdopen(
        os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w"
    ) as file:
        file.write(value)


def connect(
    dbname: str, user: str, password: str, *, autocommit: bool = False
) -> psycopg.Connection[tuple[Any, ...]]:
    settings = Settings()
    return psycopg.connect(
        dbname=dbname,
        user=user,
        password=password,
        host=settings.db_host,
        port=settings.db_port,
        connect_timeout=4,
        autocommit=autocommit,
    )


def worker_connection() -> psycopg.Connection[tuple[Any, ...]]:
    values = dotenv_values(OPERATOR_ENV)
    password = values.get("PLAYGROUND_WORKER_PASSWORD")
    if not password:
        raise ValueError("Run dataops playground setup first.")
    return connect(DATABASE, WRITER, password)


def setup() -> None:
    if Settings().db_name in {DATABASE, AIRFLOW_DB}:
        raise ValueError(
            "The application database must be separate from the playground."
        )
    if not OPERATOR_ENV.exists():
        worker, reader, airflow, admin, viewer, jwt, api_key = (
            token_hex(32) for _ in range(7)
        )
        private_write(
            OPERATOR_ENV,
            (
                f"PLAYGROUND_UID={os.getuid()}\nPLAYGROUND_WORKER_PASSWORD={worker}\n"
                f"PLAYGROUND_READER_PASSWORD={reader}\nPLAYGROUND_AIRFLOW_PASSWORD={airflow}\n"
                f"PLAYGROUND_AIRFLOW_ADMIN={admin}\nPLAYGROUND_AIRFLOW_VIEWER={viewer}\n"
                f"PLAYGROUND_DATA_DSN=postgresql://{WRITER}:{worker}@postgres:5432/{DATABASE}\n"
                "AIRFLOW__DATABASE__SQL_ALCHEMY_CONN="
                f"postgresql+psycopg2://{AIRFLOW_ROLE}:{airflow}@postgres:5432/{AIRFLOW_DB}\n"
                f"AIRFLOW__API_AUTH__JWT_SECRET={jwt}\nAIRFLOW__API__SECRET_KEY={api_key}\n"
            ),
        )
    values = dotenv_values(OPERATOR_ENV)
    worker = values.get("PLAYGROUND_WORKER_PASSWORD") or ""
    reader = values.get("PLAYGROUND_READER_PASSWORD") or ""
    airflow = values.get("PLAYGROUND_AIRFLOW_PASSWORD") or ""
    admin = values.get("PLAYGROUND_AIRFLOW_ADMIN") or ""
    viewer = values.get("PLAYGROUND_AIRFLOW_VIEWER") or ""
    if not all((worker, reader, airflow, admin, viewer)):
        raise ValueError("The operator credential file is incomplete.")
    if not PASSWORD_FILE.exists():
        private_write(
            PASSWORD_FILE,
            json.dumps({"playground-admin": admin, "dataops-viewer": viewer}),
        )
    if not READER_ENV.exists():
        private_write(
            READER_ENV,
            (
                "DATAOPS_PLAYGROUND_ENABLED=true\n"
                f"DATAOPS_PLAYGROUND_DB_PASSWORD={reader}\n"
                f"DATAOPS_PLAYGROUND_AIRFLOW_PASSWORD={viewer}\n"
            ),
        )

    settings = Settings()
    with connect(
        settings.db_name,
        settings.db_user,
        settings.db_password.get_secret_value(),
        autocommit=True,
    ) as admin_db:
        for role, password in (
            (WRITER, worker),
            (READER, reader),
            (AIRFLOW_ROLE, airflow),
        ):
            if not admin_db.execute(
                "SELECT 1 FROM pg_roles WHERE rolname=%s", (role,)
            ).fetchone():
                admin_db.execute(
                    sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(
                        sql.Identifier(role), sql.Literal(password)
                    )
                )
        for name, owner in ((DATABASE, WRITER), (AIRFLOW_DB, AIRFLOW_ROLE)):
            row = admin_db.execute(
                "SELECT pg_get_userbyid(datdba) FROM pg_database WHERE datname=%s",
                (name,),
            ).fetchone()
            if row is None:
                admin_db.execute(
                    sql.SQL("CREATE DATABASE {} OWNER {}").format(
                        sql.Identifier(name), sql.Identifier(owner)
                    )
                )
            elif row[0] != owner:
                raise ValueError("An existing database has an unexpected owner.")
            admin_db.execute(
                sql.SQL("REVOKE CONNECT, TEMP ON DATABASE {} FROM PUBLIC").format(
                    sql.Identifier(name)
                )
            )
        admin_db.execute(
            sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(
                sql.Identifier(DATABASE), sql.Identifier(READER)
            )
        )
        admin_db.execute(
            sql.SQL(
                "ALTER ROLE {} IN DATABASE {} SET default_transaction_read_only TO on"
            ).format(sql.Identifier(READER), sql.Identifier(DATABASE))
        )

    with worker_connection() as db:
        if db.execute("SELECT to_regclass('source.customers')").fetchone() == (None,):
            db.execute(SEED.read_text())
        for schema in ("source", "raw", "staging", "analytics", "control"):
            db.execute(
                sql.SQL("GRANT USAGE ON SCHEMA {} TO {}").format(
                    sql.Identifier(schema), sql.Identifier(READER)
                )
            )
        db.execute(
            sql.SQL("GRANT SELECT ON control.incident_evidence TO {}").format(
                sql.Identifier(READER)
            )
        )


def set_failure(dag_id: str, scenario: str | None) -> None:
    if dag_id not in FAILURES or (
        scenario is not None and scenario not in FAILURES[dag_id]
    ):
        raise ValueError("Unsupported DAG and failure combination.")
    with worker_connection() as db:
        if dag_id == "orders_daily":
            if scenario == "schema_drift":
                db.execute(
                    "ALTER TABLE source.orders ADD COLUMN IF NOT EXISTS "
                    "payment_method text"
                )
            else:
                db.execute(
                    "ALTER TABLE source.orders DROP COLUMN IF EXISTS payment_method"
                )
        if scenario is None:
            db.execute("DELETE FROM control.failures WHERE dag_id=%s", (dag_id,))
        else:
            db.execute(
                "INSERT INTO control.failures VALUES (%s,%s) ON CONFLICT (dag_id) "
                "DO UPDATE SET failure_type=excluded.failure_type",
                (dag_id, scenario),
            )


def reset() -> None:
    with worker_connection() as db:
        db.execute(SEED.read_text())


def active_failures() -> dict[str, str]:
    with worker_connection() as db:
        return dict(
            db.execute("SELECT dag_id, failure_type FROM control.failures").fetchall()
        )
