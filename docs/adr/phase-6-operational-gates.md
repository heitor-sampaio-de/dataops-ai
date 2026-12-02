# Phase 6 operational gates

| Gate | Status |
| --- | --- |
| Qualified ARM64 image security | PASS |
| Synthetic S3 compatibility | PASS |
| Synthetic DuckDB compatibility | PASS |
| Synthetic encryption | PASS |
| Operational readiness | NOT_READY |
| Real personal data ingestion | NOT_AUTHORIZED |
| Independent encrypted disaster recovery | PENDING |

## Artifact preservation

The saved OCI archive and Docker Desktop local store contain the qualified
index `sha256:2cd4a76afc25aa48d94ee9c9950a05ac1c3357d0a5cf94acb9bb60ab1a098b3f`.
Docker Desktop accepts that exact local image ID with `--pull never`.
The ARM64 platform manifest inside the index is
`sha256:806f4ff7e900ae9b2805acb3f1cd742d3a8129cb8997b16fbdf242badfc694af`.
It is an OCI manifest digest with no published repository reference.
The manifest, config and every selected layer digest were reverified from
the saved archive. The config uses UID/GID 65532, /usr/bin/rustfs and /data.
The binary and CycloneDX checksums match the recorded values. The Grype and
Trivy image and upstream SBOM reports still contain zero reported findings
at their configured thresholds. The archived Distroless signature verification,
source revision, upstream provenance statement and digest-pinned Dockerfile
provide the current provenance evidence. The RustFS binary's independently
signed release attestation remains unavailable.

## Fail-closed behavior

The Mac host preflight verifies mount identity, encryption, filesystem
permissions and capacity at the time of the check. RustFS was started for
disposable qualification only, after a host preflight, with explicit bind
mounts, a loopback-published S3 port, console disabled, the pinned local
image and TLS verified by the client. The existing Ollama LaunchAgent
independently guards the external model directory before starting Ollama.

Setting `DATAOPS_LAKE_ENABLED=true` includes lake storage in the API's
readiness decision. Configure `DATAOPS_LAKE_VOLUME_UUID` and, if needed,
`DATAOPS_LAKE_MOUNT`. A missing or invalid volume returns HTTP 503 with
a stable reason code. Existing deployments retain their previous readiness
behavior while the feature is disabled.

The guarded operation helpers check storage before work and before releasing
query results or publishing staged objects. Fault injection verifies that
a simulated disconnect during either operation blocks its result, leaves a
publication callback uncalled and allows a subsequent retry after recovery.
These tests do not validate a running Airflow worker or a PostgreSQL catalog
transaction. Those call sites and RCA/Incident Memory evidence capture remain
to be wired. The actual deployment bind mounts, runtime loss detection, and
the host-to-Airflow trust boundary still require validation before proceeding
to the synthetic pipeline.

## Synthetic IAM

The permission matrix was tested against a disposable RustFS instance using
six separate credentials, verified TLS, four private buckets and synthetic
encrypted objects. All identities were tested for object reads, listing,
writes and deletion across every bucket. The storage administrator also
created buckets and configured and read back their public access blocks.

| Identity | Read and list | Write | Administration |
| --- | --- | --- | --- |
| Storage administration | None | None | Four named buckets |
| Bronze ingestion | None | Bronze | None |
| Silver transformation | Bronze | Silver | None |
| Gold transformation | Silver | Gold | None |
| Quarantine management | Quarantine | Quarantine | None |
| Analytics | Gold | None | None |

No identity can delete objects. Bucket-object resource suffixes allow
generated batch keys within the named bucket. No wildcard actions or
global resources are granted. The application policies do not contain
root credentials. The RustFS-specific admin encryption action names are
defined by RustFS 1.0.7. The IAM provisioning and tests used synthetic
credentials in an isolated instance, which was shut down and removed.
Deployment credential distribution, rotation and redacted audit logging
remain pending.

## Encryption and recovery

The qualified instance used TLS and a synthetic local KMS. SSE-S3, SSE-C,
SSE-KMS and retention of encrypted objects after restart passed earlier
synthetic tests. The IAM matrix also validated that unauthorized identities
could not retrieve SSE-S3 objects. A same-SSD encrypted synthetic object
restore passed. Key rotation and independently recoverable key copies remain
open. Independent encrypted backup and restoration are mandatory for final
operational acceptance, irreplaceable data and Docker Desktop relocation.
Disposable synthetic development remains permitted within the operational
gates. No real personal data is authorized.

## Remaining implementation

The provider-neutral S3 client, catalog migration, Airflow ingestion,
DuckDB worker, checkpoint transaction, lineage, data quality and
RCA/Incident Memory integrations have not been deployed. The 100,000-record
pipeline benchmark remains pending. Do not advance to 1 million records
until the initial benchmark validates resource headroom.

## Synthetic implementation update

See [synthetic pipeline validation](phase-6-synthetic-pipeline.md) for the
implementation and the isolated Airflow and PostgreSQL results that follow
the initial operational-gate assessment above.
