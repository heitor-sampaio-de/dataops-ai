import re
from typing import Any
from urllib.parse import quote

import httpx
import psycopg
from psycopg.rows import dict_row

from dataops_ai.config.settings import Settings
from dataops_ai.llm.base import LLMUnavailable

DAGS = ("customer_sync", "orders_daily", "sales_aggregation", "inventory_snapshot")
SCHEMAS = ("source", "raw", "staging", "analytics")
RUN_FIELDS = (
    "dag_id",
    "dag_run_id",
    "logical_date",
    "start_date",
    "end_date",
    "state",
    "duration",
    "run_type",
)
TASK_FIELDS = (
    "task_id",
    "state",
    "start_date",
    "end_date",
    "duration",
    "try_number",
    "max_tries",
)
SENSITIVE_LOG = re.compile(r"(?i)postgres(?:ql)?://\S+|bearer\s+[\w.\-]+")
MAX_LOG_BYTES = 16_384


def select_fields(data: dict[str, Any], keys: tuple[str, ...]) -> dict[str, Any]:
    return {key: data[key] for key in keys if key in data}


class AirflowClient:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    async def get(
        self,
        path: str,
        *,
        params: dict[str, str | int] | None = None,
        log: bool = False,
    ) -> Any:
        if self.settings.playground_airflow_url.host not in {
            "127.0.0.1",
            "localhost",
            "::1",
        }:
            raise LLMUnavailable("Airflow inspection requires a loopback address.")
        password = self.settings.playground_airflow_password
        try:
            async with httpx.AsyncClient(
                base_url=str(self.settings.playground_airflow_url),
                timeout=6,
                trust_env=False,
                follow_redirects=False,
            ) as client:
                token = await client.post(
                    "/auth/token",
                    json={
                        "username": "dataops-viewer",
                        "password": password.get_secret_value(),
                    },
                )
                token.raise_for_status()
                headers = {"Authorization": f"Bearer {token.json()['access_token']}"}
                if log:
                    headers["Accept"] = "application/x-ndjson"
                    async with client.stream(
                        "GET", f"/api/v2/{path}", params=params, headers=headers
                    ) as response:
                        response.raise_for_status()
                        content = bytearray()
                        async for chunk in response.aiter_bytes(chunk_size=4096):
                            available = MAX_LOG_BYTES - len(content)
                            if len(chunk) > available:
                                content.extend(chunk[:available])
                                content.extend(b"\n[log truncated]")
                                break
                            content.extend(chunk)
                        return SENSITIVE_LOG.sub(
                            "[redacted]", content.decode(errors="replace")
                        )
                response = await client.get(
                    f"/api/v2/{path}", params=params, headers=headers
                )
                response.raise_for_status()
                return response.json()
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 404:
                raise LLMUnavailable(
                    "The requested Airflow resource was not found."
                ) from None
            raise LLMUnavailable("Airflow is currently unavailable.") from None
        except (httpx.HTTPError, ValueError, KeyError):
            raise LLMUnavailable("Airflow is currently unavailable.") from None

    async def dags(self) -> list[dict[str, Any]]:
        payload = await self.get("dags", params={"limit": 50})
        return [
            select_fields(row, ("dag_id", "description", "is_paused"))
            for row in payload["dags"]
            if row["dag_id"] in DAGS
        ]

    async def dag(self, dag_id: str) -> dict[str, Any]:
        return select_fields(
            await self.get(f"dags/{dag_id}"),
            ("dag_id", "description", "is_paused", "next_dagrun_logical_date"),
        )

    async def runs(self, dag_id: str, limit: int) -> list[dict[str, Any]]:
        data = await self.get(
            f"dags/{dag_id}/dagRuns",
            params={
                "limit": limit,
                "order_by": "-start_date",
            },
        )
        return [select_fields(row, RUN_FIELDS) for row in data["dag_runs"]]

    async def run(self, dag_id: str, run_id: str | None) -> dict[str, Any] | None:
        if run_id is None:
            runs = await self.runs(dag_id, 1)
            return next(iter(runs), None)
        return select_fields(
            await self.get(f"dags/{dag_id}/dagRuns/{quote(run_id, safe='')}"),
            RUN_FIELDS,
        )

    async def tasks(self, dag_id: str, run_id: str | None) -> dict[str, Any]:
        run = await self.run(dag_id, run_id)
        if run is None:
            return {"dag_id": dag_id, "run_id": None, "tasks": []}
        run_id = run["dag_run_id"]
        payload = await self.get(
            f"dags/{dag_id}/dagRuns/{quote(run_id, safe='')}/taskInstances",
            params={"limit": 50},
        )
        tasks = [select_fields(row, TASK_FIELDS) for row in payload["task_instances"]]
        return {
            "dag_id": dag_id,
            "run_id": run_id,
            "state": run.get("state"),
            "duration": run.get("duration"),
            "failed_tasks": [
                task["task_id"] for task in tasks if task["state"] == "failed"
            ],
            "retry_count": sum(
                max((task.get("try_number") or 1) - 1, 0) for task in tasks
            ),
            "tasks": tasks,
        }

    async def log(
        self, dag_id: str, run_id: str | None, task_id: str | None
    ) -> dict[str, Any]:
        run = await self.tasks(dag_id, run_id)
        task = next(
            (
                row
                for row in run["tasks"]
                if (row["task_id"] == task_id if task_id else row["state"] == "failed")
            ),
            None,
        )
        if task is None or not task.get("try_number"):
            raise LLMUnavailable("No matching task attempt has a log.")
        run_id = quote(run["run_id"], safe="")
        task_id = quote(task["task_id"], safe="")
        attempt = task["try_number"]
        log = await self.get(
            f"dags/{dag_id}/dagRuns/{run_id}/taskInstances/{task_id}/logs/{attempt}",
            params={"full_content": "true"},
            log=True,
        )
        return {
            "dag_id": dag_id,
            "run_id": run["run_id"],
            "task_id": task["task_id"],
            "try_number": attempt,
            "log": log,
        }


class MetadataClient:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    async def query(
        self, statement: str, parameters: tuple[object, ...]
    ) -> list[dict[str, Any]]:
        config = self.settings
        try:
            async with await psycopg.AsyncConnection.connect(
                dbname="dataops_playground",
                user="dataops_playground_reader",
                password=config.playground_db_password.get_secret_value(),
                host=config.db_host,
                port=config.db_port,
                connect_timeout=3,
                options="-c default_transaction_read_only=on -c statement_timeout=2500",
                row_factory=dict_row,
            ) as connection:
                cursor = await connection.execute(statement, parameters)
                return await cursor.fetchall()
        except psycopg.Error:
            raise LLMUnavailable(
                "Playground PostgreSQL metadata is currently unavailable."
            ) from None

    async def schemas(self) -> list[dict[str, Any]]:
        return await self.query(
            "SELECT nspname AS schema FROM pg_catalog.pg_namespace "
            "WHERE nspname=ANY(%s) ORDER BY nspname",
            (list(SCHEMAS),),
        )

    async def tables(self, schema: str) -> list[dict[str, Any]]:
        return await self.query(
            "SELECT c.relname AS table, c.relkind AS kind FROM pg_catalog.pg_class c "
            "JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace "
            "WHERE n.nspname=%s AND c.relkind IN ('r','v','m','p') "
            "ORDER BY c.relname LIMIT 50",
            (schema,),
        )

    async def table(self, schema: str, table: str) -> list[dict[str, Any]]:
        return await self.query(
            "SELECT a.attname AS column, pg_catalog.format_type("
            "a.atttypid,a.atttypmod) "
            "AS type, NOT a.attnotnull AS nullable "
            "FROM pg_catalog.pg_attribute a JOIN pg_catalog.pg_class c ON c.oid="
            "a.attrelid "
            "JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace "
            "WHERE n.nspname=%s AND c.relname=%s "
            "AND a.attnum>0 AND "
            "NOT a.attisdropped "
            "ORDER BY a.attnum LIMIT 100",
            (schema, table),
        )

    async def stats(self, schema: str, table: str) -> list[dict[str, Any]]:
        return await self.query(
            "SELECT c.relname AS table, s.n_live_tup AS estimated_rows, "
            "pg_catalog.pg_total_relation_size(c.oid) AS bytes "
            "FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n "
            "ON n.oid=c.relnamespace "
            "LEFT JOIN pg_catalog.pg_stat_user_tables s ON s.relid=c.oid "
            "WHERE n.nspname=%s AND c.relname=%s "
            "AND c.relkind IN ('r','m','p')",
            (schema, table),
        )
