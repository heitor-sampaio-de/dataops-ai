# Phase 6.7-B.2.5 AWS primary candidate

The candidate is based on `e8606d2`. AWS S3 is selectable with
`DATAOPS_LAKE_BACKEND=aws` and can only use the designated disposable
PostgreSQL database with synthetic mode and application encryption enabled.
RustFS remains the default for existing installations. R2 remains explicitly
selectable for separate qualification. The AWS path does not load R2 secrets or
use the external volume for Parquet processing. Rotate or revoke exposed R2
tokens separately after identifying their consumers.

## Storage and identities

`dataops-ai-primary-storage` in us-east-1 contains one versioned private
bucket, its bucket policy and five named runtime roles. The policy denies
non-TLS requests and puts without an explicit AES256 header. Block Public
Access has all four settings enabled. Bucket-owner enforcement disables ACLs.

Bronze can write Bronze and Quarantine. Silver can read Bronze and write
Silver and Quarantine. Gold can read Silver and write Gold. Analytics reads
Gold only. BackupSource reads all four primary layers. Read/write stages can
also read their own outputs for processing and reconciliation. None of the
roles can delete objects, administer IAM or KMS, or edit bucket policy. IAM
policies separate layer prefixes. They do not isolate different qualification
namespaces within a permitted layer. The catalog binds one disposable
database to one namespace and rejects manifest provider or namespace changes.

In an isolated runtime choose a fresh 32-character lowercase hexadecimal
`DATAOPS_AWS_PRIMARY_NAMESPACE`, the approved account ID through
`DATAOPS_AWS_PRIMARY_ACCOUNT`, and a private internal state path through
`DATAOPS_AWS_PRIMARY_STATE_DIR`. Set the designated database name
`dataops_aws_primary_qualification`, a nonstandard loopback port, and the
synthetic flags. Configure the application key version in
`DATAOPS_LAKE_ENCRYPTION_KEY_VERSION`. Launch each Airflow stage with its own
role. Run the API analytics under the Analytics role. For backup, configure
`DATAOPS_AWS_PRIMARY_PROFILE` to resolve a scoped BackupSource session while
the backup process uses the existing dedicated DR writer for the destination.
Preserve both the backup state's private directory and its namespace.
Do not configure the AWS path with a deployment administrator profile.

The existing approved AWS principal can assume the roles for this isolated
qualification. Workers receive temporary STS credentials. The adapter
rejects long-lived credentials and validates the exact account and primary
role returned by STS. Use a dedicated workload credential provider before
operational deployment. The independent writer and restore reader remain
separate from the five primary roles.

Application encryption authenticates Parquet in addition to S3 encryption
at rest. AWS object names use the layer, an opaque namespace and a ciphertext
digest. Dataset names, source IDs, collection timestamps and measurement
values are absent from S3 user metadata and object paths. Backup inventories
preserve authenticated reconciliation details inside the encrypted body.
The KMS encryption context used for DR is unchanged. DuckDB evaluates a
parameterized metric predicate over decrypted Arrow data in memory with
external access and spill disabled.

## Cost boundary

The 10 GB primary scenario assumes 10,000 writes, 10,000 reads and up to
10 GB of separately chargeable transfer in a month. At S3 Standard rates,
storage is USD 0.23, writes USD 0.05, reads USD 0.004, and the transfer
allowance is USD 0.90. The previous 10 GB DR model adds USD 1.344,
for a projected combined **USD 2.528/month**. Storage assumptions include
retained versions. There is no new primary KMS key and no new compute
resource. Recalculate against observed retained bytes and request cadence
before production scheduling. This estimate is not a spending cap.

- [Amazon S3 pricing](https://aws.amazon.com/s3/pricing/)
- [AWS KMS pricing](https://aws.amazon.com/kms/pricing/)

## Disaster recovery scope

The existing DR bucket, dedicated KMS key, Object Lock and exact-version
inventory remain unchanged. AWS primary and DR share an AWS account and
region. A regional outage, account suspension or sufficiently privileged
account compromise can affect both. This design exercise establishes
logical role and bucket separation. It supplies no cross-account,
cross-region or cross-provider availability guarantee.

## Qualification evidence

CloudFormation reported CREATE_COMPLETE. AWS returned all four Block Public
Access flags, IsPublic=false, enabled versioning and AES256 encryption.
Anonymous HTTPS and HTTP probes both returned 403. The bucket policy enforces
TLS, and the live IAM matrix verified allowed layer operations and rejected
cross-layer operations, the immutable DR bucket, IAM and KMS list operations,
bucket policy reads, and writes without the required encryption header.

Three isolated Airflow cycles exercised the mobile DAGs. Two accepted batches
and retry acknowledgments advanced the pipeline twice. The third cycle
replayed the workload without a new manifest. The latest committed Gold
snapshot produced six metric responses through DuckDB and qwen2.5:3b.
A late arrival and a tombstone were reflected in the quality counters.
Synthetic schema drift generated one RCA incident and two memory occurrences.
The test used a synthetic application key in memory and a private local key
socket for the disposable Airflow processes. It reused the existing loopback
Ollama model and did not qualify an unattended key provider.

A separate isolated backup copied six exact primary ciphertext objects and
one 42,176-byte PostgreSQL archive into the existing DR bucket. The eight
written artifacts totaled 78,924 bytes including encryption and inventory.
The restore identity verified and decrypted the exact backup versions.
Transactional restore into PostgreSQL with networking disabled recovered
revision 0008_health_ingestion, two batches, six manifests, one incident and
two occurrences. The source reader, backup writer and restore reader used
separate temporary identities.

A live read-only inspection checked all 26 qualification objects. All names
matched the opaque naming contract, all user metadata was empty, and all
objects used SSE-S3. Synthetic display-name, late-record and tombstone
canaries were absent from sampled API and Airflow logs. PostgreSQL metadata
retention and the production pipeline's credential and logging boundaries
remain subject to the operational review.

The synthetic circuit test injected three endpoint failures and verified that
the fourth attempt failed closed without contacting AWS. The existing
publication interruption regression verifies that a partially processed
manifest cannot advance the committed checkpoint. The private production
endpoint, complete boot with external storage unavailable, scheduled backup
freshness, alert delivery and operator/device sign-off remain open.

## Operational closure attempt

The approved dataopsai credential source was rejected by STS
(`InvalidClientTokenId`). AWS MCP independently reported invalid or expired
authentication. The isolated broker could not mint its first role session.
The scheduler therefore stopped before the seed snapshot and before starting
Airflow. The disposable PostgreSQL container was released. This demonstrates
failure before issuing workload credentials or publishing data. It does not
measure rollover of a valid STS session, alert delivery, cadence or freshness.
Resume those tests after the operator reauthorizes the same approved account
using short-lived credentials. Keep the workload and source identities separate.

A disposable PostgreSQL rehearsal confirmed random device UUIDs, rejection of
enrollment-code replay and revoked device credentials, and absence of a
synthetic display-name canary in the enrollment response and sampled API logs.
The device credential is stored as a verifier. The display-name canary
remained in plaintext in PostgreSQL after revocation, and the consumed
challenge persisted. Current expiry and revocation enforce access boundaries
without establishing a purge boundary. Keep metadata qualification open until
display-name minimization and lifecycle limits are approved and verified.

Stable revision 3ce08c2 and all 12 security checks were reconfirmed. The
combined regression suite passed 348 tests with four skips. Previously
exposed R2 credentials still require consumer-reviewed revocation.

## Next recommended steps

- Qualify scheduled AWS backups across real consecutive slots, alert delivery,
  freshness, and runtime credential renewal. Use the operational qualification
  runbook and keep production scheduling off.
- Obtain separate operator approval for the controlled reboot and qualify
  the complete internal-runtime startup with the external NVMe unavailable.
- Prepare the isolated private HTTPS endpoint with valid hostname and device
  authentication under separate routing authorization when needed. Use
  the existing MacBook handoff with the new candidate SHA and approved test
  hostname. Keep HealthKit synthetic and validate on the physical device.
