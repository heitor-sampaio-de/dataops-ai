"""Trusted worker code for synthetic data. Never imported by the agent."""

# mypy: ignore-errors
import os
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread
from urllib.request import urlopen

import psycopg2

STEPS = {
    "customer_sync": ("extract_customers", "validate_customers", "load_customers"),
    "orders_daily": (
        "extract_orders",
        "validate_orders",
        "transform_orders",
        "load_orders",
    ),
    "sales_aggregation": (
        "check_orders_ready",
        "aggregate_daily_sales",
        "validate_totals",
        "publish_sales",
    ),
    "inventory_snapshot": ("extract_inventory", "validate_inventory", "build_snapshot"),
}
EXPECTED_ORDERS = [
    "order_id",
    "customer_id",
    "status",
    "order_date",
    "total_amount",
    "currency",
]


class SyntheticSourceError(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        self.send_error(500, "Synthetic customer source failure")

    def log_message(self, format: str, *args: object) -> None:
        return


def probe_failed_source() -> None:
    with HTTPServer(("127.0.0.1", 0), SyntheticSourceError) as server:
        worker = Thread(target=server.handle_request, daemon=True)
        worker.start()
        try:
            with urlopen(f"http://127.0.0.1:{server.server_port}/customers", timeout=2):
                raise RuntimeError("Synthetic source unexpectedly succeeded")
        finally:
            worker.join(timeout=2)


def execute_step(cursor, step: str, scenario: str) -> None:
    if step == "extract_customers":
        if scenario == "api_failure":
            probe_failed_source()
        cursor.execute("TRUNCATE raw.customers")
        cursor.execute("INSERT INTO raw.customers SELECT * FROM source.customers")
    elif step == "validate_customers":
        if scenario == "timeout":
            cursor.execute("SET LOCAL statement_timeout='250ms'")
            cursor.execute("SELECT pg_sleep(1)")
        cursor.execute(
            "SELECT count(*) FILTER (WHERE email IS NULL), "
            "count(*) FILTER (WHERE email NOT LIKE '%%@example.invalid') FROM ("
            "SELECT CASE WHEN %s AND customer_id=1 THEN NULL ELSE email END AS email "
            "FROM raw.customers) AS batch",
            (scenario == "unexpected_null",),
        )
        missing, invalid = cursor.fetchone()
        if missing:
            raise RuntimeError(
                f"Unexpected NULL in required field email ({missing} rows)"
            )
        if invalid:
            raise RuntimeError("Customer email validation failed")
    elif step == "load_customers":
        cursor.execute("TRUNCATE staging.customers_clean")
        cursor.execute(
            "INSERT INTO staging.customers_clean SELECT * FROM raw.customers"
        )
    elif step == "extract_orders":
        if scenario == "missing_source_data":
            raise RuntimeError("Expected orders source batch is missing")
        cursor.execute("TRUNCATE raw.orders")
        cursor.execute("ALTER TABLE raw.orders DROP COLUMN IF EXISTS payment_method")
        if scenario == "schema_drift":
            cursor.execute("ALTER TABLE raw.orders ADD COLUMN payment_method text")
        cursor.execute("INSERT INTO raw.orders SELECT * FROM source.orders")
        if scenario == "unexpected_null":
            cursor.execute("UPDATE raw.orders SET customer_id=NULL WHERE order_id=1")
        if scenario == "duplicate_key":
            cursor.execute(
                "INSERT INTO raw.orders SELECT * FROM raw.orders WHERE order_id=1"
            )
    elif step == "validate_orders":
        cursor.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema='raw' AND table_name='orders' ORDER BY ordinal_position"
        )
        columns = [row[0] for row in cursor.fetchall()]
        if columns != EXPECTED_ORDERS:
            raise RuntimeError(
                f"Schema drift: expected {EXPECTED_ORDERS}, observed {columns}"
            )
        cursor.execute("SELECT 1 FROM raw.orders WHERE customer_id IS NULL LIMIT 1")
        if cursor.fetchone():
            raise RuntimeError("Unexpected NULL in required field customer_id")
        cursor.execute(
            "SELECT order_id FROM raw.orders GROUP BY order_id "
            "HAVING count(*)>1 LIMIT 1"
        )
        if cursor.fetchone():
            raise RuntimeError("Duplicate order_id in raw.orders")
    elif step == "transform_orders":
        cursor.execute(
            "UPDATE raw.orders SET status=lower(trim(status)), currency=upper(currency)"
        )
    elif step == "load_orders":
        cursor.execute("TRUNCATE staging.orders_clean")
        cursor.execute("INSERT INTO staging.orders_clean SELECT * FROM raw.orders")
    elif step == "check_orders_ready":
        cursor.execute("SELECT 1 FROM staging.orders_clean LIMIT 1")
        if not cursor.fetchone():
            raise RuntimeError("No staged orders. Run orders_daily first.")
    elif step == "aggregate_daily_sales":
        cursor.execute("TRUNCATE staging.daily_sales")
        if scenario == "bad_sql":
            cursor.execute(
                "SELECT nonexistent_amount FROM staging.orders_clean LIMIT 1"
            )
        cursor.execute(
            "INSERT INTO staging.daily_sales "
            "SELECT order_date,count(*),sum(total_amount) "
            "FROM staging.orders_clean GROUP BY order_date"
        )
        if scenario == "data_quality_failure":
            cursor.execute(
                "UPDATE staging.daily_sales SET gross_sales=gross_sales-0.01 "
                "WHERE order_date=(SELECT min(order_date) FROM staging.daily_sales)"
            )
    elif step == "validate_totals":
        cursor.execute("SELECT sum(quantity*unit_price) FROM source.order_items")
        source_total = cursor.fetchone()[0]
        cursor.execute("SELECT sum(gross_sales) FROM staging.daily_sales")
        staged_total = cursor.fetchone()[0]
        if source_total != staged_total:
            raise RuntimeError(
                f"Reconciliation failed: staged gross_sales actual={staged_total}, "
                f"order-item total expected={source_total}"
            )
    elif step == "publish_sales":
        cursor.execute("TRUNCATE analytics.daily_sales")
        cursor.execute(
            "INSERT INTO analytics.daily_sales SELECT * FROM staging.daily_sales"
        )
    elif step == "extract_inventory":
        if scenario == "missing_source_data":
            raise RuntimeError("Expected inventory source batch is missing")
        cursor.execute("TRUNCATE raw.inventory")
        cursor.execute("INSERT INTO raw.inventory SELECT * FROM source.inventory")
    elif step == "validate_inventory":
        cursor.execute(
            "SELECT 1 FROM raw.inventory WHERE on_hand<0 OR warehouse IS NULL LIMIT 1"
        )
        if cursor.fetchone() or scenario == "unexpected_null":
            raise RuntimeError("Inventory required warehouse field is missing")
    elif step == "build_snapshot":
        cursor.execute("TRUNCATE analytics.inventory_snapshot")
        cursor.execute(
            "INSERT INTO analytics.inventory_snapshot SELECT * FROM raw.inventory"
        )
    else:
        raise ValueError("Unknown playground task")


def run_step(dag_id: str, run_id: str, step: str) -> None:
    connection = psycopg2.connect(os.environ["PLAYGROUND_DATA_DSN"], connect_timeout=4)
    scenario = ""
    try:
        with connection, connection.cursor() as cursor:
            cursor.execute(
                "SELECT failure_type FROM control.failures WHERE dag_id=%s", (dag_id,)
            )
            row = cursor.fetchone()
            scenario = row[0] if row else ""
            execute_step(cursor, step, scenario)
    except Exception:
        if scenario:
            with connection, connection.cursor() as cursor:
                cursor.execute(
                    "INSERT INTO control.incident_evidence "
                    "(dag_id,run_id,failure_type) "
                    "VALUES (%s,%s,%s) ON CONFLICT DO NOTHING",
                    (dag_id, run_id, scenario),
                )
        raise
    finally:
        connection.close()
