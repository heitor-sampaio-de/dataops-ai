# Phase 6.6 isolated Mac Mini handoff

This runbook is for the separate local Mac Mini session. The operator must
approve starting an isolated integration stack and any private HTTPS exposure.
Keep real HealthKit disabled throughout. Leave the stable API, its databases,
existing Airflow home and published RustFS objects in place.

## Source and evidence

Use `feat/phase-6.6-healthkit-collector` and verify that it contains these
exact commits:

- Published mobile checkpoint `288c5acaa2f1af8a703f1162717b31936aa770b5`.
- Stable recovery baseline `3ce08c2e4762501eac7f280768a7a42c468e416e`.
- Integrated runtime source `ca98748696835ad5114a9d3a5735b405135f9a91`.
  This is the merge commit used for runtime validation. A later documentation-only
  commit can carry this handoff without changing the validated runtime source.

Record the checked-out SHA, tool versions, migration revision, image digests
and UTC timestamps with test results. The
[local file inventory](mobile-health.md#exact-file-inventory)
identifies the required source, including mobile API, migration, worker,
DAGs, locked dependencies and tests. Keep runtime secrets and data out of
the transfer.

## Integration verification

The integrated runtime passed 245 Python tests with four live opt-ins skipped
(Incident Memory, two Airflow investigation tests, and Playground). The
iPhone 17 simulator passed nine XCTest tests and one XCUITest. The physical
iPhone 18 Pro Max passed nine app-hosted XCTest tests. Physical UI automation
still needs its runner provisioning profile.

The stable launcher retained `apps.api.server`. With disposable PostgreSQL
at revision 0006, the stable app preserved authentication, disabled mobile
routes even with the mobile environment flag present, and left the database
revision unchanged. The independent `apps.api.disposable` smoke test bound
only to loopback, returned HTTP 204 over trusted TLS, and rejected a hostname
mismatch. Ruff, mypy, plist, JavaScript syntax, and Git whitespace checks
passed. The seven recovery files match the stable baseline.

These are local integration results. Synthetic end-to-end validation,
remote deployment verification, and operational readiness remain pending.

## Preflight and isolation

1. In the separate checkout, verify the approved storage volume UUID and run
   `uv run --extra data --locked dataops lake preflight` with the isolated
   configuration. Verify encrypted external APFS, capacity, storage and spill
   directory ownership, Docker headroom and the Mac Mini's 12 GiB internal
   floor. Confirm the volume path and never fall back to internal storage or
   the unencrypted SSD. Record preflight results without secrets.
2. Use a new PostgreSQL 17 disposable instance and anonymous data volume.
   Generate a fresh `POSTGRES_PASSWORD` and start
   `uv run --extra data --locked dataops start-disposable-postgres --port 55432`.
   Capture the returned container ID. Verify that Docker and `lsof` report
   only `127.0.0.1:55432` and that the connection resolves to this new
   instance before migration. Set `DATAOPS_DB_HOST=127.0.0.1`,
   `DATAOPS_DB_PORT=55432`, `DATAOPS_DB_NAME=dataops`,
   `DATAOPS_DB_USER=dataops` and the matching disposable
   `DATAOPS_DB_PASSWORD`. Use an individually restricted worker role when
   configuring integration beyond the disposable run.
   The guarded launcher caps PostgreSQL at 512 MiB and one CPU.
3. Run `uv run --extra data --locked alembic upgrade 0006_memory_permissions`,
   then `upgrade 0007_lake_catalog` and `upgrade 0008_health_ingestion` with
   the same command prefix. Confirm `alembic current` reports 0008. Never
   pass production database settings to these commands.
4. Verify the preserved RustFS OCI index
   `sha256:2cd4a76afc25aa48d94ee9c9950a05ac1c3357d0a5cf94acb9bb60ab1a098b3f`
   and ARM64 manifest
   `sha256:806f4ff7e900ae9b2805acb3f1cd742d3a8129cb8997b16fbdf242badfc694af`.
   Confirm the exact image is locally loaded before invoking
   `dataops lake start-synthetic-storage <isolated-runtime-directory>`.
   Place runtime files on the verified encrypted volume in a new restricted
   directory. Give the disposable RustFS server its own root, TLS and local
   KMS key. Use new private Bronze, Silver, Gold and Quarantine buckets on
   that **separate instance**. Existing bucket names can be reused there
   because its endpoint, data root and IAM identities are distinct. Reuse
   the role policies from `dataops_ai.lake.iam`. Verify only
   `127.0.0.1:19090` is listening. Never use the stable server or IAM keys.
5. Use native Airflow 3.2.2 with a new `AIRFLOW_HOME` on the verified
   encrypted volume and a dedicated metadata database or local metadata for
   sequential `dags test` runs. Set `AIRFLOW__CORE__LOAD_EXAMPLES=false`
   and point `AIRFLOW__CORE__DAGS_FOLDER` at this checkout's `lake_airflow/dags`.
   Run `airflow db migrate` only in the isolated Airflow environment.
   Use `DATAOPS_LAKE_S3_ENDPOINT=https://127.0.0.1:19090` with a matching
   certificate and `DATAOPS_LAKE_S3_CA`. Supply each stage only its assigned
   `DATAOPS_LAKE_<ROLE>_ACCESS_KEY` and `_SECRET_FILE`. Set both lake and
   synthetic ingestion flags in the worker environment. No Airflow web
   listener is required for sequential DAG tests.
6. Generate separate `DATAOPS_API_TOKEN` and
   `DATAOPS_HEALTH_CREDENTIAL_PEPPER`. In a clean environment without
   production .env files, enable API authentication, lake and health
   ingestion. Keep `DATAOPS_HEALTH_SYNTHETIC_ONLY=true`,
   `DATAOPS_API_PUBLIC_HEALTH=false` and Playground disabled.
   Start the separate loopback TLS API using
   `uv run --extra data --locked python -m apps.api.disposable --cert <cert> --key <key>`.
   The stable `apps.api.main:app` used by `apps.api.server` keeps mobile
   ingestion disabled even if the mobile environment flag is present.
   Use a distinct API port and a trusted cert matching the test hostname.
   The disposable API uses a single server with a concurrency limit of 32.
   A physical iPhone requires a separately authorized private, certificate-
   valid Tailscale HTTPS endpoint for this instance. Configure the exact
   approved `dataops-qualification.<tailnet>.ts.net` origin in the app.
   Do not repoint stable Serve or enable Funnel.
   A proxy must verify upstream TLS and the expected certificate name.
   Keep PostgreSQL, Airflow, RustFS and Ollama unexposed. Verify no redirects,
   correct hostname and CA, expected authentication, and deny a mismatched
   hostname. Test without remote exposure first.

## Execute the acceptance test

1. Confirm the phone is on the synthetic-only build with HealthKit access
   disabled. Use the empty HTTPS probe, then issue one-time enrollment codes
   via the operator route. Enroll two synthetic devices. Generate events on
   the collector, including a second event with a tombstone. Capture counts,
   hashes and correlation IDs rather than payloads or credentials.
2. Force an offline event, relaunch, confirm its queue entry survives, and
   reconnect. Confirm the collector retries the original batch ID and its
   SHA-256. Replay the same authorized batch and verify one accepted row;
   replay a conflicting checksum and verify rejection. Use the second device
   to verify enrollment and batch isolation.
3. Run `airflow dags test mobile_health_ingestion`, then
   `mobile_health_silver`, `mobile_health_gold`, and
   `mobile_health_data_quality`, in order with each stage's credential.
   Check PostgreSQL acceptance and publication cursors, referenced object
   checksums and counts, manifests, and the DuckDB aggregate in the latest
   committed Gold snapshot. The tombstoned record must leave the aggregate.
4. In the disposable worker only, inject a failure after an object is written
   and before catalog commit. Confirm readers cannot see the incomplete
   manifest, checkpoints stay unchanged, and restart/retry publishes once.
   Inspect redacted RCA and Incident Memory evidence; credentials, raw health
   records and private object paths must be absent. Never unplug the
   stable host's shared storage to simulate a failure.
5. Timestamp event detection, local persistence, upload, acknowledgement,
   Bronze, Silver and Gold. Record CPU, RSS, disk and spill with and without
   the synthetic load. Start with small batches and one active DAG at a time.
   Keep the PostgreSQL container within its configured cap, RustFS within
   768 MiB and two CPUs, and DuckDB within 256 MiB and two threads. Stop
   if storage falls below its floor or the stable services regress.
6. Run all 12 existing checks with `dataops security-check` using the intended
   host configuration in its own session. Capture the settings context for
   the checks. The disposable TLS-only harness lacks stable Serve and
   Ollama listeners and does not substitute for these deployment checks.

The deployment-host checklist covers:

1. Loopback API bind and authentication enabled.
2. Strong API token format.
3. Tailscale HTTPS proxy target restricted to loopback and Funnel off.
4. Effective API listener restricted to loopback.
5. PostgreSQL target and listener restricted to loopback.
6. Ollama target and listener restricted to loopback.
7. CORS origins without wildcards.
8. Public health probes disabled.
9. FastAPI debug off.
10. Live authenticated access and restricted API documentation.
11. Restricted local environment file permissions.
12. Git excludes sensitive and runtime files.

## Stop and clean up

Disable only the authorized integration ingress and stop the dedicated API
and Airflow processes. Verify the exact disposable RustFS and PostgreSQL
container IDs before stopping them. Inspect port listeners and confirm the
integration ports closed. Remove only the new disposable runtime directories
or volumes after reviewing evidence retention. Revoke disposable device
tokens, retire the API token, rotate any reused secret, and clean up the
synthetic app enrollment when approved. Leave stable volumes, schema,
published datasets, launch agents and Tailscale configuration intact.
If testing schema rollback, do it on the disposable database
(`alembic downgrade 0007_lake_catalog` removes mobile tables and their data).
Document the exact rollback result and cleanup scope.
