# DataOps Playground

Airflow 3.2.2 runs in one container with LocalExecutor, two execution slots,
one API worker, and one DAG parser. The host-facing API binds to loopback port
8081. The native DataOps AI app remains the remote access boundary. PostgreSQL
hosts three separate databases for application data, Airflow metadata, and the
synthetic commerce workload. The native Ollama model remains `qwen2.5:3b`.

## Start and inspect

```bash
make playground-up
# Restart the native API to load .env.playground.
uv run dataops playground status
uv run dataops playground dags
uv run dataops playground failure list
uv run dataops security-check
```

The operator can trigger a manually scheduled pipeline from the locally
authenticated Airflow dashboard at `http://127.0.0.1:8081` or use its CLI:

```bash
docker compose --env-file .env --env-file .env.playground-operator \
  -f docker-compose.yml -f docker-compose.playground.yml \
  exec airflow airflow dags trigger orders_daily
```

Airflow holds task logs in its named Docker volume. The Playground web tab
shows latest run IDs, states, durations, and failed tasks.

## Synthetic workload

| Domain | Source rows |
| --- | ---: |
| Customers | 10,000 |
| Products | 1,000 |
| Orders | 50,000 |
| Order items | 100,000 |
| Payments | 50,000 |
| Inventory | 1,000 |

Deterministic SQL generates the records, including synthetic
`example.invalid` email addresses. PostgreSQL uses `source`, `raw`,
`staging`, and `analytics` schemas. Run `orders_daily` before
`sales_aggregation` to populate the aggregate input.

| DAG | Workload | Failure switches |
| --- | --- | --- |
| `customer_sync` | Extract, validate, and publish customers | `api_failure`, `timeout` |
| `orders_daily` | Extract, validate, transform, and load orders | `schema_drift`, `unexpected_null`, `duplicate_key`, `missing_source_data` |
| `sales_aggregation` | Check inputs, aggregate sales, reconcile totals, and publish | `bad_sql`, `data_quality_failure` |
| `inventory_snapshot` | Extract and validate stock, then publish a snapshot | `unexpected_null`, `missing_source_data` |

```bash
uv run dataops playground failure set orders_daily schema_drift
# Run orders_daily, inspect the results, then clear the failure.
uv run dataops playground failure clear orders_daily
make playground-reset
make playground-down
```

Failure switches apply to subsequent runs. Avoid changing switches or resetting
while runs are active. Reset restores the deterministic source data, clears
derived data, failure switches, and incident evidence, and preserves Airflow
run history, task logs, and application chat/history.

## Observation and incident evidence

The Airflow tools list DAGs, inspect a DAG, list runs, get a run, inspect tasks,
and fetch bounded task logs. The PostgreSQL tools list schemas and tables,
describe columns, and report estimated rows and relation size. All ten are
typed, read-only tools. Airflow uses a Viewer account and PostgreSQL uses a role
without grants to query commerce rows or change the schema. The agent renders
retrieved data and reports backend errors when a lookup fails.

Try “What DAGs are available?”, “Did orders_daily succeed?”, “Which task
failed?”, “Show me the error from that task”, and “What columns currently exist
in source.orders?”. Follow-ups in chat use the most recent explicit pipeline
reference. Exact run IDs can be provided as `run_id: <id>`.

Controlled failures record `dag_id`, `run_id`, `failure_type`, and
`detected_at` in `control.incident_evidence`. The DAG and run ID serve as the
association keys for an incident. To associate this evidence with an existing
incident, record both keys with the failure type and detection timestamp in
its description. The Playground does not write incident records.

The Airflow container is limited to 3 GB and 2 CPUs. Pipeline scheduling is
manual to avoid background load. The API exports Playground tool call and
error counters by domain, and logs tool calls with request, DAG, and run IDs
where available.

## Live validation

The local acceptance test exercises all four successful DAGs, unexpected-null
and schema-drift failures, the Airflow Viewer write denial, the PostgreSQL
reader write denial, and the six agent scenarios. It clears failure switches
and resets the disposable commerce data. Run it only against the local
Playground with no other Playground runs in progress. A separate local
smoke run confirmed the other six failure types through actual task logs
and stored incident evidence.

```bash
DATAOPS_TEST_POSTGRES=1 DATAOPS_TEST_PLAYGROUND=1 uv run --locked pytest
uv run --locked ruff check .
uv run --locked mypy .
```

On November 27, 2026, after exercising the native API with Ollama loaded,
Airflow used 869 MiB and PostgreSQL used 130 MiB. Ollama reported a 2.1 GB
model footprint, with inference on the GPU. macOS reported 27% system-wide
memory free and 6.84 GiB of swap in use. An earlier sample with Airflow running
and the model unloaded showed 39% free and 5.77 GiB swapped. These are system-wide
point-in-time readings. Airflow's marginal memory effect was not isolated.
