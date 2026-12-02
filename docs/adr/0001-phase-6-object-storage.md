# ADR 0001 — Provider-neutral S3 storage for Phase 6

**Date** — 2026-12-01
**Status** — S3 architecture accepted. The hardened ARM64 image passed image
security and synthetic S3, DuckDB and encryption qualification. Operational
readiness remains NOT_READY, independent disaster recovery is PENDING, and
real personal data ingestion is NOT_AUTHORIZED. See the
[RustFS assessment](rustfs-1.0.7-security-assessment.md) for image evidence and
the [operational gates](phase-6-operational-gates.md) for remaining work.

## Context and decision

The Phase 6.1–6.5 scope calls for private local storage for synthetic objects.
RustFS is the selected S3-compatible backend. The MinIO replacement proposal
is closed. The qualified RustFS artifact is the Distroless ARM64 build
described in the linked security assessment.

Use a provider-neutral S3 boundary. RustFS administration stays outside
ingestion and analytical application code. The proposed configuration is
`OBJECT_STORAGE_PROVIDER`, `S3_ENDPOINT_URL`, `S3_REGION`,
`S3_ACCESS_KEY_ID`, `S3_SECRET_ACCESS_KEY`, `S3_ADDRESSING_STYLE`, and
`S3_TLS_ENABLED`. Application operations cover upload, download, metadata,
listing, existence, checksums and controlled deletion. PostgreSQL commits
the references visible to readers after object integrity checks pass.
Uncommitted objects remain invisible to analytical consumers and are candidates
for explicit reconciliation. This contract should also work with AWS S3, subject
to endpoint, policy, lifecycle, and encryption conformance testing.

The proposed client is boto3 for S3 operations and DuckDB for bounded,
parameterized reads of committed Parquet objects. Use PyArrow for serialization,
a separately scoped read identity for queries, and separate writer identities
for Bronze, Silver, Gold, and Quarantine. Airflow orchestration and PostgreSQL
catalog integration remain in scope after qualification. No dependency versions
were selected for deployment during capacity discovery.

## Candidate evidence

- Stable candidate `rustfs/rustfs:1.0.7`, released November 26, 2026 under
  Apache 2.0. Upstream maintains a supported stable release line and publishes
  security advisories. The release publishes an SBOM and provenance for its
  release artifacts. The verified GitHub commit signature is distinct from
  verification of the container's signature and provenance.
  [Release](https://github.com/rustfs/rustfs/releases/tag/1.0.7)
  [License and platforms](https://docs.rustfs.com/en/installation)
  [Security policy](https://github.com/rustfs/rustfs/security)
- OCI index SHA-256
  `69bd3c4d8d79b74723bfd68c9fbd9085155d4d4b44a5a136d87502f3075cc68c`.
  The official registry advertises a Linux ARM64 manifest at SHA-256
  `cbe0f3db10595b7b5a9020f80b31430e9d92f69db7914e2d11fc5c14add0c25d`
  and an associated attestation manifest. This was registry metadata inspection.
  Native execution, signature trust, artifact-to-source verification and
  vulnerability scanning remain pending.
- Upstream has documented historical issues in policy enforcement, retention
  and encryption. Review applicability to the pinned artifact and scan it
  before starting a qualification instance. A single node has no physical
  disk redundancy. [Advisories](https://github.com/rustfs/rustfs/security/advisories)
  [Container deployment](https://docs.rustfs.com/en/installation/container)

## Capacity and cleanup proposal

The internal APFS container was **95.9% allocated**, with **9.4 GiB** available
to the data volume. It needs approximately **20.6 GiB** more free space to
reach the 30 GiB target.

Docker volumes reside in the Linux VM at `/var/lib/docker/volumes`; the current
VM disk is in Docker Desktop's internal user data directory under
`Library/Containers/com.docker.docker/Data/vms/0/data/Docker.raw`. This sparse
file had a 228 GiB logical size and occupied 4.3 GiB on APFS. Space freed inside
the VM may not be returned to APFS immediately.

| Category | Candidate or protected asset | Observed size or potential recovery |
| --- | --- | --- |
| Low-risk candidates after approval | Homebrew download cache, pytest cache, reviewed regenerable temp files | About 12 MiB from the download cache and 36 KiB from pytest. All of the inspected temporary directory was 740 KiB, which is an upper bound, not a deletion list. |
| Requires validation | Unattached PostgreSQL base image and Grype scanner image | About 234 MB of unique layers combined. Keep if required for rollback or scanning. |
| Requires validation | Unattached hello-world image and unshared Docker build cache | About 17 kB and 12 kB, respectively. Shared build cache sizes should not be added to this estimate. |
| Requires validation | Previously benchmarked Ollama models `llama3.1:8b` and `qwen2.5:7b` | 9.6 GB combined reported model size, about 8.9 GiB before blob sharing. Neither was loaded during inspection. Actual reclaim may be lower. |
| Protect | Default `qwen2.5:3b`, active Airflow and PostgreSQL containers and images, named volumes, logs and backups | PostgreSQL named volume about 391 MB. Application, Airflow metadata, and Playground databases accounted for about 8,270 kB, 12 MB, and 27 MB respectively. Airflow reported 3.4 MiB under its task log directory. No stopped containers appeared in the inventory. |

The uv package cache and the installed virtual environment were identified,
but their recursive size measurements did not complete. Neither contributes
to the reclaim estimate. The active virtual environment is protected.

Even the combined nominal recoverable image, model and small-cache candidates
would bring free space only to about 18.6 GiB before sharing and sparse-file
effects. Additional user-approved relocation or cleanup is necessary.

Planning estimate only: reserve 2–4 GiB for artifacts and analytical tooling,
5–12 GiB for synthetic tables, staging, compaction and independent restore
copies, and 12–15 GiB for remaining host headroom. Re-measure actual peak disk
use during a small pilot before scaling. Defer the 10-million-record benchmark.

After separate user approval, the 4 TB external SSD was erased and
recreated as the encrypted APFS volume `DataOpsLake`. The mounted volume has
about 3.6 TiB free and contains private `dataops-ai/objects` and
`dataops-ai/query-tmp` directories. Docker successfully read the mount in an
isolated test. macOS verified the recovery passphrase stored in the login
Keychain. The internal volume still has approximately 16 GiB free, so measure
internal image, build and Docker VM growth before scaling a pilot. An
independent encrypted backup destination still needs qualification.

## Qualification still required

After the capacity gate passes, verify the ARM64 runtime and pinned artifact,
run dependency and image vulnerability scans, and exercise supported S3
operations with the selected client and DuckDB. Test identity isolation,
interrupted uploads, lifecycle and versioning, restart persistence, Parquet
pushdown and pruning, and bounded resource use with concurrent reads.

Verify loopback-only exposure, disabled alternate protocol listeners, TLS,
server-side encryption and key recovery. FileVault protects the existing host
data volume. Object-level SSE, encryption in transit, and encrypted backup and
restore require separate active checks. An SSE setting or volume encryption
alone cannot establish recoverable backups.

Host-volume encryption was verified during the initial host inspection.

## Initial qualification run

The host preflight checks the operator-supplied APFS UUID, exact mount,
encryption, filesystem device, ownership and private modes. It returns a
structured blocking code without creating directories. The optional Docker
probe uses an already-present image without networking. Run the preflight
before any future qualification startup:

```bash
dataops lake preflight --volume-uuid <expected-APFS-UUID>
```

The tested host had approximately 14.7 GiB of usable internal capacity,
3.6 TiB externally and 207 GiB reported free in the Docker VM filesystem.
Docker VM capacity is logical and shares the smaller physical internal limit.
The preflight has provisional critical and warning floors in GiB per resource:
internal 12/20, external 16/32, object path 12/24, query temporary path 4/8,
and Docker VM 8/16. The external path checks share the APFS allocation and
do not reserve or cap bytes. Calibrate these thresholds before scaling.
The internal storage warning was active during the run.

A disposable unprivileged Docker container wrote private synthetic files
to the two bind paths. A fresh container read both files. The host verified
their contents, filesystem device, and mode. Only those test files were
removed. The SSD remained mounted. No unlock credential was retrieved.

The initial security gate rejected the official Alpine RustFS ARM64 image. Grype
scanned its immutable registry digest and returned exit code 2 at the
HIGH severity threshold. Alpine packages `libcrypto3` and `libssl3`
version `3.5.9-r1` were flagged for CVE-2026-107494, CVE-2026-124709,
CVE-2026-121482, CVE-2026-84786 and CVE-2026-107493. No RustFS process
was started from the Alpine image. The subsequent Distroless synthetic
qualification and integration are documented in the
[synthetic execution procedure](phase-6-synthetic-pipeline.md).

Use a separate encrypted device or approved independent encrypted backup
target. Preserve the object snapshot, corresponding PostgreSQL manifest
checkpoint, and separate key-recovery material. Verify checksums and referential
consistency by restoring to an isolated destination. APFS encryption on the
primary volume does not establish SSE, TLS, backup encryption or recoverability.
The full unmount-and-unlock exercise and independent restore were not run.
