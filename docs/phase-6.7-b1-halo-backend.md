# Phase 6.7-B.1 synthetic HALO backend

## Baselines and scope

This backend starts at `a83b2bce187a970de378a8f8d00020efd290c63c` and
uses the six operator-observed identifiers from the HALO Discovery checkpoint
`d6db0a35b57ad348dcac9b17981cb9632f49f390`. The wire source remains
`synthetic.health`. The identifier mapping describes the observed contracts
without copying operator data. Native collection and production ingestion
remain disabled.

| HealthKit type | Canonical synthetic metric | Gold representation |
| --- | --- | --- |
| `HKQuantityTypeIdentifierHeartRate` | `heart_rate`, count/min | UTC time series |
| `HKQuantityTypeIdentifierOxygenSaturation` | `oxygen_saturation`, 0–100 percent | UTC time series |
| `HKCategoryTypeIdentifierSleepAnalysis` | `sleep`, stage intervals | Disjoint UTC intervals and stage durations in seconds |
| `HKQuantityTypeIdentifierBodyTemperature` | `body_temperature`, degC | UTC time series |
| `HKQuantityTypeIdentifierStepCount` | `steps`, count | Disjoint intervals with prorated counts |
| `HKQuantityTypeIdentifierHeartRateVariabilityRMSSD` | `hrv_rmssd`, ms | UTC time series |

SDNN and RMSSD have distinct metric identifiers. The wire accepts canonical UTC.
The analytics response projects those instants into a caller-selected IANA
timezone with offsets intact through daylight-saving transitions.

## Storage and reconciliation

Version 1.0 batches remain readable. Version 1.1 introduces the three new
quantity identifiers and requires positive-duration sleep and step intervals.
Version mismatches, unsupported units and malformed batches fail before
acknowledgment. PostgreSQL still commits acceptance and audit information
together. An identical replay returns the original acknowledgment.

Bronze and Silver retain normalized event rows. Gold schema version 2 stores
time-series points and disjoint metric intervals. A repeated logical record
is collapsed and a tombstone suppresses later replays of its target. Watermarks
are compared against prior published batches per metric, so a record in the
same batch cannot make its peers late.

Matching step rates count once across overlaps. Different rates mark the
segment as conflicting and contribute zero to the total. Counts are prorated
uniformly within intervals. Sleep conflicts retain their duration as evidence
and contribute to no sleep-stage total. Unspecified stages are reported
separately. Analysts can see excluded conflicts rather than silently adding
ambiguous intervals to derived metrics.

R2 and RustFS are selected explicitly and share the same publication code.
A provider outage fails closed. The designated R2 namespace remains bound
to the disposable PostgreSQL catalog. Issuing a different provider
configuration against an incompatible catalog cannot redirect publication.

## Operational evidence

- Route logs and the synthetic benchmark measure ingestion request latency.
- The read-only sync metadata tool reports counts and record totals by batch
  status, replay rate, quarantine batch rate and mean acceptance-to-Gold
  processing latency. Authenticated `GET /v1/agent/analytics/operations`
  exposes these aggregate checks and publication failure counts. Invalid
  wire contracts are rejected before storage.
- Gold manifest quality reports source event freshness, late arrivals,
  duplicates, tombstones, suppressed rows and interval conflicts. The
  reconciliation invariant covers every event read from Silver.
- An incompatible definition under the same schema version records
  `schema_drift` without advancing the checkpoint. RCA and Incident Memory
  use catalog evidence and separate occurrence identities.
- Authenticated `POST /v1/agent/analytics` accepts a typed metric and IANA
  timezone. The read-only ToolRegistry returns deterministic evidence.
  Loopback Ollama summarizes that evidence separately. Requests use the
  existing chat rate limit.

## Reproduce safely

Create a disposable PostgreSQL instance on a non-default loopback port and
run Alembic there. Use separate Airflow metadata and an approved disposable
RustFS instance or a private R2 qualification namespace. Select the provider
explicitly and enable synthetic-only ingestion. Point Ollama at loopback and
select `qwen2.5:3b`. Keep the stable deployment, production ingestion and
production migrations untouched.

Submit fixtures derived from `tests/unit/test_halo_contract.py` through the
device enrollment and batch endpoints, and repeat each batch with its original
idempotency key. Run `mobile_health_ingestion`, `mobile_health_silver`,
`mobile_health_gold` and `mobile_health_data_quality` in order through the
isolated Airflow CLI. Reconcile record counts in PostgreSQL, verify committed
Gold analytics through the authenticated API, and inspect the RCA evidence
when replaying a disposable drift scenario.

Stop only the disposable services after the run. No new database migration is
required by this phase. The pre-existing migration head is
`0008_health_ingestion` in isolation.

## Operational status

`INDEPENDENT_DISASTER_RECOVERY_STATUS=BLOCKED`.
`OPERATIONAL_READY=NOT_READY`.

Independent encrypted storage, a recovery key and a full observed restore
remain required. Real HealthKit ingestion and Phase 6.7-B.2 are outside
this checkpoint.

## Mac Mini qualification

Both providers reconciled 1,000 deterministic records across five accepted
batches and five identical replays. Each committed five Bronze, five Silver
and one Gold manifest, with all six metrics represented. The test mixed
wire versions 1.0 and 1.1, included the four observed sleep stages and used
an HTTP test client through the actual FastAPI middleware and route stack.
The Airflow commands executed the DAG tasks using isolated metadata.

| Provider | API ingestion and replay | Airflow task time | Authenticated Ollama query |
| --- | ---: | ---: | ---: |
| R2 | 1.735 s | 27.41 s | 1.899 s |
| RustFS | 1.890 s | 28.21 s | 2.565 s |

The largest stage in each run was Silver (10.63 s on R2 and 10.72 s on
RustFS), close to Bronze. Both stages publish per batch with multiple
storage checks. The run does not isolate network versus serialization CPU
time or establish production throughput. Gold rebuilds from committed Silver
history. Larger runs should profile that scan and interval overlap density
before optimization. Internal free storage was approximately 47.8 GiB
after both runs, with zero swap-ins or swap-outs.

A live R2 checkpoint test attempted an incompatible same-version schema
twice. Both attempts preserved the committed snapshot. RCA classified
schema drift and Incident Memory recorded one incident and two occurrences.
The original definition then published successfully. The next Gold snapshot
reconciled 1,002 events into 1,000 live records with one deletion and one
tombstone event. Repeating Gold did not advance the manifest.

The combined disposable PostgreSQL suite passed 312 tests with four
opt-in live Playground fixtures skipped. Ruff, mypy, JavaScript syntax and
Git whitespace checks passed. All 12 stable security controls passed.
