# Phase 6.1–6.5 synthetic pipeline

The synthetic pipeline uses the preserved RustFS ARM64 image, PyArrow, a
bounded DuckDB process and a PostgreSQL publication ledger. The existing
application and Playground deployments continue to use their existing
configuration. Enable the lake only in an isolated synthetic environment.

## Running the workflow

Install the project's data extra on the Mac worker. Set
`DATAOPS_LAKE_ENABLED=true`, `DATAOPS_LAKE_VOLUME_UUID` and the isolated
PostgreSQL settings. Run Alembic against that database. Configure a private
external runtime directory containing `data`, `tls` and a mode-0600
`credentials.env`. Provision the verified TLS certificate and a local KMS
key. The operator CLI `dataops lake start-synthetic-storage` uses the
preserved image ID and loopback port 19090 after APFS preflight.

Set `DATAOPS_LAKE_S3_ENDPOINT` to the loopback HTTPS endpoint and
`DATAOPS_LAKE_S3_CA` to the trusted CA file. For each worker profile, supply
its `DATAOPS_LAKE_<ROLE>_ACCESS_KEY` and
`DATAOPS_LAKE_<ROLE>_SECRET_FILE`. Bronze receives Bronze and Quarantine
credentials. Silver, Gold and the quality worker receive Silver, Gold and
Analytics credentials, respectively. Configure those variables only in the
worker environment.

On a native Mac Airflow worker with the data extra installed, load the DAGs
from `lake_airflow/dags`. Execute the four manual DAGs in this order.

1. `personal_health_ingestion`
2. `personal_health_silver`
3. `personal_health_gold`
4. `personal_health_data_quality`

The ingestion DAG accepts a cursor range and defaults to `[0, 100000)`.
Subsequent ranges must extend the committed checkpoint. The operator can
execute the same worker stages manually with `dataops lake run-synthetic`.
The worker only generates synthetic samples.

## Data and recovery model

The deterministic source models seven sample kinds in a common schema.
Gold stores fixed per-kind counts and sums. Each output object is named by its
content hash. Uploads request a SHA-256 checksum and SSE-S3. Reads verify the
hash before decoding Parquet. The analytical query is fixed SQL with its input
registered in memory. It uses two threads, a 256 MB DuckDB memory budget and
up to 512 MB of spill in the verified external temporary directory.

Migration `0007_lake_catalog` adds datasets and freshness, schema versions,
manifests with cursor-window partitions, object references and lineage, quality
counts, checkpoints and run outcomes. Publication locks the dataset checkpoint
and writes the manifest and checkpoint in one transaction. A storage failure
before commit rolls those writes back. A retry of a committed batch leaves
the references unchanged. Unreferenced uploaded objects can be identified
against an operator-supplied inventory. Reconciliation does not delete them.
Late records are retained and counted. Duplicates within a batch are discarded,
and records outside the input window are excluded. Well-shaped invalid records
go to Quarantine. Malformed input contributes to the quality count without
escaping into the analytical relation.

The agent can inspect bounded catalog metadata only. The lake RCA path
classifies a blocked publication from redacted catalog evidence and can retain
its fingerprint and occurrence in Incident Memory. History does not alter the
classification. The LLM receives no object references, health rows, credentials
or SQL interface.

## Validation and production limits

The 100,000-record flow passed in disposable PostgreSQL, RustFS and Airflow
environments. All four Airflow DAG tests reached success. PostgreSQL applied
the migration from base through revision 0007. Fault injection after upload
rolled back publication and checkpoint advancement. The blocked run produced
RCA and an Incident Memory occurrence. Query interruption, retry, schema
version evolution, late records, duplicate handling and quarantine passed.

Independent encrypted restoration, physical unmount and recovery, and
production credential and key operations remain required for operational
readiness. These are synthetic worker DAGs, with manual sequencing and
per-stage worker identities. No changes to production storage, Docker
Desktop's disk image or the existing Playground volumes are needed to test them.

## Checkpoint and skipped tests

Phase 6.1–6.5 synthetic implementation is **COMPLETE**. Operational readiness
is **NOT_READY**. Independent encrypted disaster recovery is **PENDING**.
Real personal data ingestion is **NOT_AUTHORIZED**. Phase 6.6 is
**NOT_STARTED**.

The checkpoint suite passed 190 tests and skipped ten opt-in tests.

| Opt-in | Skipped in standard suite | Isolation requirement |
| --- | ---: | --- |
| `DATAOPS_TEST_POSTGRES` | 6 | Migrated disposable PostgreSQL for chat history, schema and four Incident Memory tests |
| `DATAOPS_TEST_MEMORY_LIVE` | 1 | Archived synthetic Playground failure runs and native Ollama |
| `DATAOPS_TEST_INVESTIGATIONS` | 2 | Prepared synthetic Airflow runs and a migrated disposable application database |
| `DATAOPS_TEST_PLAYGROUND` | 1 | Isolated Playground with DAG triggering, mutable synthetic fixtures and native Ollama |

The six PostgreSQL opt-ins passed separately in the disposable database.
The one live Incident Memory test remained skipped in that run. Neither
the Playground acceptance test nor the two live investigation tests ran
against the existing volumes. The new synthetic lake's four DAGs and
its storage-failure RCA and Incident Memory occurrence were tested separately.
The established application database remains at `0006_memory_permissions`
with zero lake tables. The existing Airflow database retained its four DAGs
and 100 execution records.

### Command sequence for an isolated reproduction

Use a new PostgreSQL container with a disposable volume and a separate
loopback port, and a fresh Airflow home on the encrypted SSD. Export the
isolated database and worker settings described above before running these
commands. The qualified OCI archive is a local prerequisite.

```sh
uv sync --locked --extra data
uv run --locked alembic upgrade 0007_lake_catalog
uv run --locked alembic current
uv run --locked dataops lake preflight
uv run --locked dataops lake start-synthetic-storage "$SYNTHETIC_RUSTFS_RUNTIME"
```

Provision the private Bronze, Silver, Gold and Quarantine buckets with
public access blocked and the six IAM identities described in the
[operational gates](phase-6-operational-gates.md). Use the policy templates
from `dataops_ai.lake.iam.policy_for` with the RustFS administrator CLI.
Run the following using native Airflow 3.2.2 and a separate Airflow home.
Each `dags test` invocation uses only its corresponding worker profile.

```sh
export AIRFLOW__CORE__LOAD_EXAMPLES=false
export AIRFLOW__CORE__DAGS_FOLDER="$PWD/lake_airflow/dags"
airflow db migrate
airflow dags test personal_health_ingestion -c '{"start":0,"stop":100000}'
airflow dags test personal_health_silver
airflow dags test personal_health_gold
airflow dags test personal_health_data_quality
```

The expected catalog cursor is 100,000 in each layer, with a total sample
count of 100,000 across seven Gold aggregates. Run the ingestion DAG again
with the same range to verify that the existing publication is reused.
