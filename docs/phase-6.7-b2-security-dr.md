# Phase 6.7-B.2 backend security and recovery

The mobile checkpoint `9a5a456f500de9572b71c38b182ee7e77b983560`
contains backend checkpoint `96bb81c2bda54cc870bbf9186d9ea2c572ca2874`.
The combined regression includes the mobile HALO contract fixture.
This checkpoint qualifies synthetic controls. Production ingestion,
production migrations and deployment remain disabled.

## Storage identities

| Identity | Required permissions |
| --- | --- |
| Bronze | Put Bronze objects only |
| Silver | Get Bronze, put Silver |
| Gold | Get Silver, put Gold |
| Analytics | Get committed Gold objects with read-only credentials |
| Backup writer | Read a consistent source snapshot using separately scoped credentials, then put ciphertext in the independent backup account |
| Recovery | List retained backup versions, read specified versions, decrypt, and restore using separate credentials scoped to a fresh destination |

RustFS supports separate bucket/action permissions. The disposable roles
validated upload and downstream reads through the live workflow. Tests also
denied cross-stage reads, denied an analytics write, and rejected an invalid
and a revoked analytics identity. The production IAM review remains open.

For R2, assign separate buckets and separate read/write credentials per
role and bucket when crossing stages. Long-lived object read/write tokens
also grant object reads within their allowed buckets and cannot enforce a
write-only role. Cloudflare documents action- and path-scoped temporary
credentials. The proposed issuance service must prove its allowed methods,
denied methods and denied paths against the real provider before relying
on those boundaries. The current sandbox adapter uses logical prefixes
inside one bucket, with no security isolation between prefixes. [R2 token
permissions](https://developers.cloudflare.com/r2/api/tokens/) and
[R2 temporary credential capabilities](https://developers.cloudflare.com/r2/api/s3/temporary-credentials/).

The refreshed sandbox dashboard showed public development URL disabled and
no public custom domain. Previously disclosed credentials are exposed.
Do not reuse them as fallbacks during qualification.

### Rotate R2 credentials

1. In Cloudflare, identify the exposed token by its non-secret identifier.
   Review consumers and usage without retrieving or copying the old secret.
2. The operator creates fresh temporary qualification credentials, scoped only
   to the approved sandbox bucket. For production, separate role and bucket
   identities require a new live permissions matrix.
3. Save the new credential JSON in a login Keychain generic-password item
   with service `DataOps AI R2` and an operator-chosen account alias. The
   JSON uses the five existing R2 configuration field names. Enter values
   directly in Keychain Access and avoid shell arguments, transcripts and
   shared clipboard history. Set `DATAOPS_R2_KEYCHAIN_ACCOUNT` to the alias
   in the isolated process. Never place secrets in its launch arguments.
4. Verify the new identity on fresh synthetic objects, then revoke the
   exposed token in Cloudflare. Verify rejection from a fresh request and
   review authentication logs. Record only the result and timestamps.
5. Use the replacement credentials for all retry and rollback paths. An
   encrypted R2 worker requires the Keychain alias. Rotation and live
   cross-bucket tests remain open until fresh credentials are supplied.

## Application encryption

Enable `DATAOPS_LAKE_ENCRYPTION_KEY_VERSION` only in a fresh, isolated
catalog. Store 32 random bytes in base64 under Keychain generic-password
service `DataOps AI Lake Encryption`, account `v<N>`. Grant access only to
the intended service user and validate the Keychain authorization when that
user is logged in. Synthetic tests use transient in-memory keys.

Each protected object or queued batch gets a fresh AES-256-GCM data key.
A versioned AES-256-GCM wrapping key protects the data key. The format
authenticates the version, stage and object identity or batch identity as
associated data, with separate domains for wrapping and payload encryption.
New writes use the active version. Keep older versions available for reads
until all retained references have expired or been migrated and verified.
A missing key, mode mismatch or failed authentication blocks publication.

The queued PostgreSQL batch body is ciphertext in encrypted mode. The
objects' content addresses hash ciphertext. Backup inventories are sealed
under a separate backup key and authenticate every restored file digest.
Catalog routing metadata, quality counts, event freshness, record counts,
audit metadata and process memory can still expose sensitive context.
Production requires a further metadata minimization review and key custody
controls. Rotation does not erase plaintext already present in old
snapshots, logs, WAL or backups. Use a fresh catalog for qualification.

Encrypted objects must be verified and decrypted locally before reading
Parquet. Direct remote DuckDB Parquet scans, predicate pushdown and range
reads cannot operate on this ciphertext format. The qualification reads
verified bytes into Arrow from memory and queries DuckDB with external
access and spilling disabled. The application creates no plaintext scratch
file on this path. Encrypted swap, host crash reporting and OS diagnostics
remain separate controls. Individual objects have a 63 MiB plaintext cap.

## AWS proposal and cost

[CloudFormation proposal](../infra/proposals/independent-backup.yaml) is
for a separate AWS backup account. Local lint passes. The proposal has
private S3, versioning, Object Lock compliance retention for 30 days,
TLS-only access, SSE-KMS, retained bucket and key resources, distinct writer
and restore roles, and an account-level budget alert. The runtime roles
cannot delete versions, clear retention or schedule KMS deletion. Use
single-part PUTs for bounded ciphertext chunks in this design. The restore
identity must read exact version IDs from verified receipts. Validate the
role assumptions, explicit denials and independent key administration
before deployment. Account administration and KMS deletion also need
organization-level protection. A budget alerts and does not cap charges.

Illustrative US East Standard monthly cost before free tiers and tax is
about USD 1.34 for 10 GB stored across all versions, 10,000 PUTs, 10,000
GETs, one customer-managed KMS key and 20,000 KMS requests. Retention growth,
egress, monitoring, inspection and additional requests can increase costs.
No AWS resources were provisioned. [S3 pricing](https://aws.amazon.com/s3/pricing/)
and [KMS pricing](https://aws.amazon.com/kms/pricing/).

Once approved, capture a consistent PostgreSQL snapshot and immutable lake
catalog cutoff. Encrypt database backup chunks before uploading, using an
independent envelope key and a separately recoverable key escrow. Seal the
inventory and publish it only after verifying the acknowledged versions.
Restore into a fresh isolated database and destination, verify cryptographic
checksums, Alembic revision, table counts, manifest lineage, checkpoints and
object contents. Measure RPO from the latest committed source cutoff to the
latest verified recovered cutoff and RTO from restore initiation to an
authenticated recovered query. The source R2 bucket and local disks are not
the independent destination. Independent restore is blocked and RPO/RTO are
unmeasured.

## Controlled cold-boot plan

1. Schedule a separate operator-approved window with physical console access.
   Verify backups, staged rollback instructions, service activity, Git SHA,
   container IDs, migration and row counts, storage UUID, local/private
   readiness and security controls. Record wall-clock timestamps.
2. Shut down normally and verify the host powered off. Power on manually
   after the approved interval. Record boot start, manual FileVault session
   unlock, DataOpsLake unlock and Keychain unlock separately.
3. Observe launchd, Docker, PostgreSQL, Airflow, native Ollama and FastAPI.
   Record automatic readiness and any manual supervisor retry. Verify that
   lake workers fail closed until the expected storage and keys are ready.
4. Recheck authenticated private HTTPS from the MacBook, all 12 controls,
   data consistency and no duplicate service processes. On failure preserve
   evidence and restore only the previously verified core configuration.
   Abort if storage errors recur. This test requires fresh reboot approval.

`OPERATIONAL_READY=NOT_READY`.
`INDEPENDENT_DISASTER_RECOVERY_STATUS=BLOCKED`.

## Qualification record

- Disposable PostgreSQL and RustFS reconciled 18 initial records across
  two key versions. Authenticated local Ollama analytics completed in
  1.921 seconds. Successful replay retained a single acknowledgment.
- Two attempts with a missing key generated one Incident Memory incident
  and two occurrences. A subsequent injected interruption after upload
  preserved the previous manifests. Restoring the key and replaying
  committed 27 records with no duplicate publication. The live synthetic
  sequence took 29.468 seconds. R2 authentication and download circuit
  behavior were also exercised with injected SDK errors.
- The in-memory backup fixture verified encrypted manifest integrity,
  rejected an altered inventory and rejected a different key. DuckDB
  reconciled the authenticated fixture to 42. This was a local test.
- The combined Python suite passed 320 tests with four opt-in live fixtures
  skipped. Ruff, mypy, JavaScript syntax and Git checks passed. The Mac Mini
  uses Command Line Tools, so Xcode tests were not rerun.
- All 12 deployed security checks passed. Authenticated private HTTPS
  returned HTTP 200 in 58 ms. The deployed revision remained `3ce08c2`.
