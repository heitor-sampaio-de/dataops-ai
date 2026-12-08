# Phase 6.7-B.2.2 independent synthetic backup pipeline

## Scope and infrastructure

The branch starts at AWS DR checkpoint `927a8099c310f07c0947ab7e692ce4d61ee8cc8a`.
The existing AWS stack, bucket, KMS key and budget remain in place. The
reviewed CloudFormation change set updated only `BackupKey.KeyPolicy` and
the two runtime inline policies. It showed no replacements and reached
`UPDATE_COMPLETE`. S3 conditional writes, Object Lock, and the existing
S3-mediated KMS grants were preserved.

The writer may call KMS Encrypt. The restore reader may call KMS Decrypt.
Direct calls require the existing key ARN and exactly four context fields:
`Project=DataOpsAI`, `Workload=DisasterRecovery`,
`Purpose=ApplicationKeyWrapping`, and `Environment=synthetic`.
No direct reverse operation, key administration or grant management is
allowed for either runtime role.

## Inventory and consistency

The manual-only Airflow DAG is `dataops_independent_backup`. It uses a
short-lived writer session, one active DAG run and a local flock in a
private internal state directory. An explicit provider and isolated
database are mandatory. The database must be
`dataops_backup_qualification` or `dataops_r2_qualification` on a non-default
loopback port. Workers fail closed when the selected provider cannot be
verified. RustFS needs a separate source role with read access to the four
layer buckets. R2 uses the selected qualification namespace, with no
automatic failover.

The worker exports a PostgreSQL repeatable-read snapshot and reads the
committed lake object registry inside that transaction. The custom-format
`pg_dump --snapshot` runs while the exporting transaction is open. The
archive contains catalog, manifests, checkpoints, schemas, lineage,
Incident Memory, and Alembic metadata. PostgreSQL owners, grants and
external service credentials require separate operator configuration.
Keep storage providers and credentials out of the logical archive.

The worker validates source object digests. It encrypts compressed dump
chunks and lake artifacts before transmission, with no plaintext scratch
file. PostgreSQL chunks are 4 MiB. The job caps submitted ciphertext at
256 MiB and 1,024 objects. A full mode copies all referenced objects.
Incremental mode captures a fresh logical database archive and reuses
still-retained lake object versions from the local owner-protected
receipt journal. Restore follows the authenticated inventories of the
previous snapshots for keys protecting reused objects. Receipts include
a default-retention floor computed from the 30-day policy. Restore checks
the actual S3 version's `RetainUntilDate`.

Every write uses a checksum, the dedicated SSE-KMS key and
`If-None-Match: *`. The encrypted recovery inventory is the final
publication. It describes the cutoff, migration version, mode, exact
versions, checksums, artifact sizes, dependencies and completion status.
The snapshot ID is deterministic within a run identifier and isolation
namespace. Failed attempts cannot advance the local successful pointer or
replace an existing remote inventory. Successfully acknowledged runs
replay without writes. A 412 without a locally recorded acknowledgment
requires operator reconciliation through the restore identity. Do not
relax the writer's role to bypass that condition. Interrupted runs may
leave encrypted artifacts retained under Object Lock.

## Application keys and independent recovery

The inventory wraps versioned application keys and each snapshot's artifact
key against KMS. It uses an unrelated random AES-256-GCM key to seal the
inventory. The outer envelope contains that key's KMS ciphertext, the
nonce, and the authenticated inventory ciphertext. Associated data binds
the envelope to the KMS key ARN and its precise S3 object key. The restore
reader obtains the bootstrap key from KMS before opening the inventory.
No original Mac Keychain entry is needed for restore. Only ciphertext key
material and encrypted payloads are written to S3.

A live qualification verified two synthetic application-key versions
after active-key rotation, along with the prior SSE-KMS version. The key
qualification inventory was 1,506 bytes and the sealed write, rotation
and exact-version verification sequence took 2.091 seconds. Writer
decryption, reader encryption, an unauthorized principal, and missing,
incorrect or extra context were denied. Tampered KMS ciphertext and
inventory substitution were rejected.

## Manual qualification

Prepare disposable PostgreSQL and Airflow metadata. Select the provider,
configure the approved bucket and source credentials, set
`DATAOPS_BACKUP_NAMESPACE` to an isolated 32-hex identifier, and use a
mode-0700 directory for `DATAOPS_BACKUP_STATE_DIR`. Use a matching
`pg_dump` client. Inject short-lived AWS writer credentials as process
configuration and keep them out of logs and Airflow run parameters.
An operator can trigger the isolated DAG with JSON containing
`snapshot_id` and `mode` set to `full` or `incremental`. Scheduling is
disabled and no stable Airflow configuration is changed.

Use the separate restore identity to retrieve the inventory by exact S3
version. Verify its ciphertext checksum, recover the bootstrap and open
the inventory, then verify each artifact version before restoring it.
Assemble compressed PostgreSQL chunks in order and use `pg_restore` in a
fresh isolated database. Reconcile the catalog and only then restore its
referenced lake objects. For operational rollback, stop the disposable
DAG jobs and preserve the previous committed inventory and all locked
versions. After a destination outage, inspect and probe under the intended
writer credentials before authorizing a circuit recovery. An unknown
receipt must be reconciled against S3 by the restore operator.

## Measurements

Live RustFS, PostgreSQL, Airflow and S3 qualification used full snapshots
immediately before one additional synthetic row at each scale. Every
incremental run reused committed layer objects. Every replay wrote zero
objects and returned its exact previous receipt.

| Records after increment | Full seconds | Incremental seconds | Full and incremental bytes | Full and incremental PUTs | Reused objects |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 1,000 | 8.593 | 9.107 | 61,441 / 52,612 | 6 / 5 | 4 |
| 10,000 | 12.459 | 10.925 | 214,613 / 93,960 | 12 / 5 | 10 |
| 100,000 | 18.072 | 14.583 | 1,694,452 / 453,465 | 18 / 5 | 16 |

The full runs processed roughly 116, 803 and 5,533 source rows per second
including Airflow invocation. At 100,000 the incremental PostgreSQL
archive was 426,562 bytes with a 5.198:1 ratio versus emitted SQL. Ratios
at the two smaller incremental scales were 1.205:1 and 3.152:1. The
benchmark parent peak RSS was 287.7 MB. A separate local 100,000-row
snapshot probe observed 110.9 MB peak in the PostgreSQL container, 102.4 MB
Python peak, and 0.170 container CPU-seconds over its 0.152-second
concurrent window. Median synthetic SQL latency was 2.741 ms before
and 2.633 ms during the probe. These single-run samples do not establish
peak CPU or production database impact. Internal free space sampled
during the benchmark was about 43.0 GiB.

The six benchmark snapshots retained 2,570,543 additional ciphertext
bytes in 51 objects. The 100,000-row archive restored into a separate
disposable PostgreSQL container. It contained 100,000 fixture rows, 19
catalog objects and Alembic revision `0008_health_ingestion`. The latest
verified snapshot cutoff was `0000000E-00000003-1`. A separate controlled
snapshot probe excluded a transaction that committed after the exported
cutoff, while the source advanced to 100,001 rows. Exact-version checks
covered all six archives and representative encrypted lake artifacts.
The 7.391-second verification includes those reads and the isolated
PostgreSQL restore. It is not an end-to-end RTO measurement.

At the prior 10 GB scenario, projected monthly cost remains USD 1.344
before allowances and transfer. These retained benchmark objects add
about USD 0.00006 per month at Standard rates. The 51 writes add about
USD 0.00026 before allowances. Six committed inventories require 12
direct wrapping calls for their bootstrap and artifact keys. SSE-KMS
calls and verification reads add fractions of a cent. These are modeled
request charges rather than a measured AWS bill.
[S3 pricing](https://aws.amazon.com/s3/pricing/) ·
[KMS pricing](https://aws.amazon.com/kms/pricing/).

## Failure qualification and remaining gates

Targeted tests injected connection timeout, throttling, expired credentials,
checksum and ciphertext tampering, missing source objects, unavailable
source storage, an unavailable NVMe volume, a failed dump, and concurrent
execution. Repeated destination failures opened the dedicated circuit.
The previous commit was preserved through failed attempts and explicit
recovery. Disposable PostgreSQL verified sanitized RCA and two Incident
Memory occurrences. This implementation uses bounded conditional
single-part PUTs. AWS rejected multipart initiation with HTTP 403 before any
bytes were sent. The qualification exercised interruption between complete
chunks. No live R2 client session was used. The RustFS route was qualified
live and the R2 adapter is explicitly selected without switching.

`READY_FOR_FULL_INDEPENDENT_RESTORE` applies to the next isolated restore
drill. `OPERATIONAL_READY=NOT_READY`. No complete recovery of the
application and all lake data was executed. RPO and RTO remain unmeasured.
No production scheduling or Phase 6.7-B.3 work was started.
