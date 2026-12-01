# Incident Memory

Phase 5 stores normalized failure groups and distinct observations beside
investigations in the application PostgreSQL database. A group has a versioned
signature and an optional operator-confirmed resolution category. An occurrence
references the original investigation for evidence while that report exists.
Deleting a chat can remove the report without erasing the occurrence.

Signatures are derived from bounded Airflow error evidence. They use a failure
category and, where available, structured details such as HTTP status or an
unexpected column. Environment, source, DAG and task scope the exact key.
The same specific schema or SQL signature on another task or DAG is a related
candidate. Generic errors without a structured detail are skipped. The local
model receives at most five historical matches as category, reason, count and
confirmed cause. Historical logs and operator text stay out of that context.
Current-run facts determine the RCA and its confidence. The UI displays
historical matches separately. Occurrences use the direct Airflow run timestamp
when available and otherwise use the completed investigation timestamp.

A unique execution/task key and transaction-scoped lock prevent concurrent
or repeated reports from inflating recurrence. Group creation and occurrence
insertion commit together. Memory failures leave the investigation usable.

## Security and lifecycle

The memory write path uses an application transaction and a savepoint under
investigation persistence. Revision `0005_incident_memory` adds two tables.
Revision `0006_memory_permissions` adds a PostgreSQL NOLOGIN role granted access
only to those tables. Memory queries activate it with a transaction-local role
switch. The migration principal needs permission to create roles, and the API
principal needs membership in the memory role. No memory operation is
registered as a tool.
The Airflow and workload reader accounts receive no memory grants. PostgreSQL
queries use bound parameters. The shared API bearer authorizes operator
confirmation, deletion, and retention; browser sessions can read the views.
The authorization identity is the shared operator credential, not a named user.

Configure `DATAOPS_MEMORY_ENABLED`, `DATAOPS_MEMORY_ENVIRONMENT`,
`DATAOPS_MEMORY_LIMIT`, and `DATAOPS_MEMORY_RETENTION_DAYS`.
Use `PUT /v1/memory/incidents/{id}/confirmation` for a structured human
confirmation, `DELETE /v1/memory/incidents/{id}` for individual deletion,
and `POST /v1/memory/retention` to prune observations older than the configured
retention window. These actions change memory only. They never modify the
monitored workload. Retention is operator-triggered. Existing chat messages
and Phase 4 reports retain their independent application lifecycle. A later
investigation can record an execution again after its memory has been deleted.

Memory starts empty after migration. Old reports are not backfilled
automatically.

## Rollback

- **Non-destructive feature rollback.** Set `DATAOPS_MEMORY_ENABLED=false` and
  restart the API. Investigation collection and RCA follow the Phase 4 path.
  Memory reads and writes stop while incident and occurrence records remain
  intact. Re-enabling the flag restores access to those records.
- **Destructive database downgrade.** Downgrading Alembic to
  `0004_investigation_chat` removes the memory tables, their data, and the
  dedicated memory role. Back up the memory tables before choosing this path.

## Open security findings

The previously reported Screen Sharing LAN exposure and dependency
vulnerabilities remain open.

## Evaluation

Run the Phase 5 database integration tests after migration with
`DATAOPS_TEST_POSTGRES=1 uv run --locked pytest -s
tests/integration/test_incident_memory.py`. The test uses a unique evaluation
environment and deletes its own records. No external provider or embedding
service is used.


For the live comparison, also set `DATAOPS_TEST_MEMORY_LIVE=1`. It uses archived
Playground runs for HTTP 500, unexpected null, and statement timeout. Each case
is evaluated four times per mode, with the mode order alternated. The synthetic
retrieval labels and live archive runs do not become production incident memory.

## Local benchmark

On December 1, 2026, the nine fixed retrieval cases produced one correct match
and eight correct rejections. Precision and recall were 100% on this sample.
The application database path measured 1.03 ms p50 and 1.38 ms p95 without
memory, and 2.71 ms p50 and 3.89 ms p95 with memory.

RCA classification achieved 12/12 in both modes across three archived
scenarios with four repetitions per scenario. RCA p50 increased from 494 ms to
512 ms, and p95 increased from 614 ms to 696 ms. The Python evaluation process
used 1.64 CPU seconds and reached 172 MiB peak RSS across both modes.

## Evaluation limitations and technical debt

These results demonstrate functional correctness on the evaluated sample.
Production-level generalization remains unverified. Incremental CPU and
memory overhead have not been independently isolated, and a larger blind
holdout evaluation remains outstanding. Retention is operator-triggered,
and historical Phase 4 reports require an explicit re-investigation to enter
memory.
