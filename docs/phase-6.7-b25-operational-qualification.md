# Phase 6.7-B.2.5 operational qualification

The release candidate combines the full DR checkpoint with mobile security
using a merge. The other six approved revisions are already ancestors of
the DR checkpoint. The roadmap conflict was resolved by preserving the DR
history and the detailed mobile security record. Backend regression used
disposable PostgreSQL. The existing stable deploy remains at `3ce08c2`.

## Metadata review

| Surface | Finding and remaining qualification |
| --- | --- |
| R2 and S3 object naming | AWS backup keys use a hashed snapshot ID and fixed purpose labels. Lake keys reveal dataset, partition and batch grouping even when the Parquet body is encrypted. Treat these attributes as sensitive where they reveal collection timing or dataset category. |
| Tags and object metadata | The independent writer sends ciphertext, its checksum and the KMS key reference. Recheck live R2 metadata with freshly scoped credentials. |
| PostgreSQL | Health payload encryption is configurable for isolated qualification. Device display names, device UUIDs, batch IDs, timing and processing state remain available in SQL. Keep display names synthetic and qualify retention and pseudonymization before real ingestion. |
| Airflow | Use deterministic UTC interval IDs and a fixed backup mode. Capture only sanitized job and error codes. Review failure, callback and retry output with a synthetic canary before operational approval. |
| RCA and Incident Memory | Identifiers and diagnostic evidence are needed to reconcile incidents. Use synthetic evidence and verify identifiers and payloads do not cross the response or log boundary unnecessarily. |
| API and Ollama | Verify device and operator views separately, and inspect model requests with synthetic canaries. Keep the local analytics model on loopback. |
| Backup inventories and KMS | The inventory is authenticated and encrypted. KMS context uses fixed service and purpose labels. Exact version IDs and ciphertext checksums remain operational metadata. |

## Isolated scheduling

The DAG remains manual unless the explicit test flag and synthetic disposable
database conditions are all satisfied. An authorized isolated worker uses
`DATAOPS_BACKUP_TEST_SCHEDULE=1`, an internal private state directory,
`DATAOPS_HEALTH_SYNTHETIC_ONLY=true`, database
`dataops_backup_qualification`, and a dedicated nonstandard loopback port.
First commit a full snapshot using that namespace. Then enable the test
scheduler. Scheduled runs are UTC incremental backups with one active run,
no catchup, one retry, and a stable ID derived from the interval end. The
scheduled subprocess has a nine-minute timeout and the DAG has a fourteen-minute
timeout. The installed Airflow runtime reproduced three fifteen-minute interval
ends, the same retry identifier, and denial for the stable PostgreSQL port.
The test substituted the subprocess boundary. Actual scheduled AWS commits,
freshness across consecutive slots, failure alert delivery, and a monthly
retained-bytes projection for the cadence remain pending. The earlier timed
manual exercise remains valid evidence for the recovery path.

Before enabling scheduler qualification, point the worker only at disposable
resources with the dedicated writer identity, and independently observe the
retained inventory through the restore identity. For each slot record source
commit, consistency boundary, inventory version, and availability timestamp.
Interrupt one synthetic attempt before inventory publication and verify there
is no incomplete ready snapshot. Retry and confirm one published inventory.
Record one positive alert, one failed alert-delivery probe, and measured lag.
Calculate cost from measured retained bytes over the Object Lock period,
requests and KMS operations. Stop before exceeding the monthly limit.

## Cold-boot procedure

1. After separate operator approval, record the existing listeners, container
   identities, runtime paths, volumes, migration, API readiness and security
   results. Confirm physical console access and FileVault, external-volume and
   Keychain unlock access without retrieving credentials.
2. Use the controlled procedure in the infrastructure recovery ADR. Keep stable
   maintenance configuration, services and both encryption systems in place.
   Record boot and each human unlock timestamp separately.
3. Verify Docker and PostgreSQL recovery and then Airflow, supervisor, persistent
   API and Ollama. In the isolated configuration, with the external-volume
   dependency unavailable to that configuration, check that internal Python
   and Ollama work, storage operations fail closed, and provider selection
   never silently switches. Verify maintenance persistence and explicit retry.
4. Require authenticated private readiness, intact databases, and all 12
   controls. Restore the previous test configuration and compare the baseline.
   Keep production scheduling disabled. Prior controlled reboot evidence does
   not count as cold boot for this candidate.

## MacBook handoff

Use the reviewed candidate SHA and the approved private HTTPS host supplied by
the Mac Mini operator. Wait for confirmation that this host reaches the
isolated backend and is accessible from the enrolled iPhone on Tailscale. On
the MacBook, with full Xcode selected, run:

```sh
git fetch origin refs/heads/codex/phase-6.7-operational-release-candidate
git worktree add --detach ../dataops-ai-halo-operational FETCH_HEAD
cd ../dataops-ai-halo-operational
git rev-parse HEAD
xcodebuild -list -project apps/ios/DataOpsHealthCollector/DataOpsHealthCollector.xcodeproj
xcodebuild -project apps/ios/DataOpsHealthCollector/DataOpsHealthCollector.xcodeproj \
  -scheme DataOpsHealthCollector -showdestinations
```

Compare the SHA against the handoff. In Xcode, select the matching physical
iPhone destination and approved development signing team, run build and tests,
then install the candidate. Use **Enroll synthetic device** with a disposable
enrollment code obtained through the authenticated operator endpoint. Keep
synthetic mode enabled and do not approve real HealthKit ingestion. Verify the
private hostname, valid TLS, anonymous rejection and device authentication.
Use **Generate synthetic event** to check heart rate, oxygen saturation, sleep
stage intervals, body temperature, steps and HRV RMSSD. Disconnect the iPhone
from the test endpoint, queue an event, reconnect, sync twice and compare the
batch acknowledgement and cursor. Verify Bronze, Silver, Gold and quarantine
counts, no duplicate publication, and authenticated DuckDB and local Ollama
results for each metric. Record the build SHA, device/OS version, synthetic
batch IDs, statuses and counts without including credentials. Revoke the
disposable device identity after the exercise.
