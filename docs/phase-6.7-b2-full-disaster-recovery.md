# Phase 6.7-B.2.3 and B.2.4 — Independent disaster recovery

This synthetic drill uses the existing AWS backup stack in us-east-1 and the retained
snapshots from the B.2.2 pipeline checkpoint. The stable Mac Mini and production
database are outside the recovery boundary. Operational readiness is NOT_READY.

## Recovery procedure

1. Prepare a fresh internal directory with mode 0700. Bootstrap Python and its
   locked dependencies, PostgreSQL of the source major version, the Airflow
   runtime and DAGs, and a verified local Ollama runtime and qwen2.5:3b model.
   These executables, images, the model, and the AWS identity bootstrap are
   external dependencies of the recovery procedure.
2. Assume the dedicated restore role with temporary credentials. Deny access to
   the original database, R2, RustFS, DataOpsLake, application state, AWS profile
   files, and the original Keychain in the recovery process. Permit HTTPS only
   to the approved AWS endpoints for acquisition. Probe the deny rules before
   reading inventories.
3. Use RecoveryReader to discover and authenticate the recovery inventory in
   S3. Fetch parent inventories and artifacts by their exact recorded versions.
   Verify SHA-256 and authenticated decryption before accepting plaintext. Keep
   recovered artifacts in the isolated directory. Reject missing, corrupted or
   conflicting artifacts and incomplete inventory chains.
4. Create a disposable PostgreSQL instance with no original volumes. Use
   pg_restore with --single-transaction, --exit-on-error, --no-owner and --no-acl.
   Verify the archived Alembic revision without upgrading. A custom database
   archive omits cluster roles. Recreate the NOLOGIN dataops_incident_memory
   role using the grant definitions in migration 0006, including its restricted
   schema and table access, before enabling Incident Memory.
5. Reconcile restored Parquet and the database catalog, manifests, lineage,
   registry, checkpoint and quarantine counts. Start FastAPI and Ollama on
   dedicated loopback ports, with new scoped synthetic credentials. Configure
   the explicit restore backend, the disposable database and the owner-only
   restored lake directory. Run the four mobile DAGs using isolated Airflow.
   Keep real records and production scheduling disabled.
6. Verify authenticated readiness, anonymous rejection, restored analytics,
   late arrivals, tombstones, and replay. Record the exact boundaries, event
   times, and resource measurements before marking a recovery as complete.

Rollback consists of stopping the disposable services, discarding their
temporary database and restricting access to retained drill evidence. Leave the
stable services, source lake and retained S3 object versions in place. Use
`recovery_workspace` to stage under a private internal directory. Validate the
disposable database inside the lease, then launch services only after atomic
publication to `ready`. An interrupted attempt leaves no published directory.
Start a clean attempt after terminating the failed disposable database.

## Evidence

| Synthetic rows | Exact-version artifacts | Key and chain (s) | Get, decrypt and write (s) | PostgreSQL restore (s) | Reconciliation (s) | Gold rows | Quarantine |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1,000 | 7 | 0.906 | 1.413 | 0.106 | 0.748 | 999 | 1 |
| 10,000 | 13 | 0.883 | 2.454 | 0.083 | 0.588 | 9,999 | 1 |
| 100,000 | 19 | 0.861 | 4.037 | 0.122 | 0.595 | 99,999 | 1 |
| 100,000 repeat | Same authenticated material | Reused | Reused | 0.134 | 0.611 | 99,999 | 1 |

Inventory discovery took 3.751 seconds. The acquisition timings combine S3,
decryption and local writes. PostgreSQL initialization took 0.797–0.819
seconds. Peak acquisition RSS was 89.62 MB. The disposable PostgreSQL container
peaked at approximately 90.60 MB. These component measurements exclude Airflow,
FastAPI and the local model. Existing benchmark snapshots contain empty
Incident Memory tables. They demonstrate recovery of the empty state and
cannot establish historical incident recovery.

The largest recoverable snapshot covers PostgreSQL consistency boundary
`0000000E-00000003-1` and contains 100,000 input records. Its authenticated
inventory completed at 15:56:50.493027 UTC on 2026-12-08. The first measured
acquisition started at 16:10:25 UTC. Inventory publication age was about
13 minutes 35 seconds at start. Those
archives reconcile with zero missing rows relative to their recorded boundaries.
The timed Incident Memory witness below measures RPO independently.

The initial application exercise restored authenticated readiness and six
HALO analytics. RCA initially returned HTTP 503 because the cluster-level
Incident Memory role was missing. After recreating the role, a fresh exercise
completed at 16:21:05 UTC. Total elapsed time from the first acquisition was
10 minutes 40 seconds, including failed attempts and diagnosis. On the final
attempt, application startup through functional validation took 45 seconds.
Three isolated Airflow cycles succeeded, including replay. The API served all
six synthetic HALO metrics. One late record and one tombstone were reconciled.
RCA created one new incident with two occurrences. The generic pipeline resumed
from restored cursor 100,000 and committed one new input exactly once. This
exercise verified fresh Incident Memory persistence in the recovered runtime.
Historical fidelity was qualified separately with the witness below.

A separate retained AWS recovery inventory yielded two application-key
versions in the isolated process without Keychain access. A deliberately
truncated PostgreSQL archive failed with zero user tables committed. The AWS lost-acknowledgment exercise used the dedicated
restore identity to verify a previously committed exact version and SHA-256.
An identical retry created zero new versions, and a conflicting retry was
rejected.

## Backup write limits

The B.2.2 multipart initiation returned HTTP 403 under the bucket's mandatory
conditional-write policy. The pipeline uses conditional single PUT, limits each
encrypted object to 64 MiB and uses authenticated, bounded PostgreSQL chunks.
A larger individual artifact fails before upload. Lost-write-ack reconciliation
requires the independent restore reader. The writer alone cannot treat a
precondition failure as a receipt.

## Timed Incident Memory recovery witness

A separate disposable PostgreSQL instance had commit timestamps enabled. Two
synthetic schema-drift investigations created one incident with two linked
occurrences. An anonymous confirmation request was rejected. The authenticated
operator request succeeded with HTTP 204 and persisted the cause, resolution and
confirmation time. The source and restored database were compared using the
complete incident, occurrence and investigation records, including UUIDs,
timestamps, foreign-key relationships and confirmation fields. The restored
role was NOLOGIN and non-superuser. It could read the two occurrences and was
denied access to the unrelated witness table.

This database-only witness started with no lake manifests. The source provider
preflight and constructor were isolated test seams. The actual PostgreSQL
snapshot, encryption, conditional S3 upload, exact-version S3 download, KMS
bootstrap and transactional PostgreSQL restore were live. AWS accepted one
encrypted database chunk and one authenticated inventory, 36,245 bytes total.
The source container was removed before the restore process started. Source
access restrictions and the independent restore identity matched the larger
exercise. The operator ledger was used only for reconciliation and timing.

All times are UTC on 2026-12-08.

| Event | Timestamp | Evidence |
| --- | --- | --- |
| Last recoverable source commit | 16:27:31.828099 | PostgreSQL transaction 749, witness IDs 1 and 2 |
| Snapshot consistency boundary | — | Exported PostgreSQL snapshot `00000009-00000003-1` |
| Last source commit after backup | 16:27:35.342855 | PostgreSQL transaction 750, witness IDs 3 and 4 |
| Simulated disaster | 16:27:35.614297 | Independent clock after removal of source container |
| Recovery start | 16:27:35.615373 | Independent clock before AWS acquisition |
| Validated recovery | 16:27:39.557716 | Archived history, revision, permissions and witness rows verified |

The observed RPO was **3.786 s**, measured as age of the last recoverable commit
at the disaster marker. The interval between the recoverable and last source
commits was **3.515 s**. Two committed records were outside the recoverable
boundary, and the restored pre-boundary set was complete. RTO to validated
Incident Memory recovery was **3.943 s**. Both were below 15 minutes. The earlier
full 100,000-record application exercise took **10 min 40 s**. These are results
from manual synthetic exercises. Production scheduling and SLA remain unqualified.

## Faults and resource budget

Live tests blocked source filesystem and Keychain access, kept the restoration
database off the network, rejected a truncated archive with zero user tables
committed, rejected direct AWS KMS decrypt for the writer while allowing the
restore role, and restored the same exact archive again with identical historical
records. Isolated fault tests injected network timeouts, interrupted staging,
overlapping recovery attempts and KMS denial. The staging tests verified no
published state during interrupted or concurrent work. Replay of an already
published destination was rejected with its verified state intact. The
existing tests cover missing inventories, missing versions and tampered data.

Seven host samples during the timed witness showed up to approximately 42.5%
combined CPU utilization and 15 GiB RAM in use at the resolution of macOS top.
Compressed memory peaked at 3,961 MiB. Encrypted swap remained at 307.62 MiB
with no sampled swap-in/out increments. The host remained above 42.8 GiB free,
and the witness evidence occupied up to 100 KiB during timed sampling. The
source PostgreSQL sampled up to 28.95 MiB, 20.54% CPU and 53.4 MB block writes.
Three samples of the independently repeated PostgreSQL restore measured up to
25.01 MiB, 0.04% CPU and 53.3 MB block writes. These are sampled peaks. The
host totals include unrelated workloads and the short replay samples can
miss transient PostgreSQL peaks.

## Next recommended steps

1. Rotate exposed R2 credentials, prove live least privilege and verify that the
   production service account can retrieve the new credentials and key
   versions from Keychain. Complete backup metadata minimization in the same
   review.
2. Consolidate the approved checkpoints before qualifying a single production
   candidate. Validate backup scheduling, monitoring, escalation and restore
   cadence, then use a controlled cold boot to prove the scheduled and core
   services recover with the required operator unlocks. Reuse the existing
   synthetic restore evidence unless a backup or recovery contract changes.
3. Run one physical iPhone end-to-end exercise using synthetic data on that
   candidate. Reconcile all six HALO metrics with the device source, including
   retries, late arrivals and deletions. Obtain separate approval for production
   deployment and real-data ingestion after operational qualification.

Synthetic independent disaster recovery is qualified for the tested scope.
Operational readiness remains NOT_READY pending the production gates above.
