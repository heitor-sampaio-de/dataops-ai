# RustFS 1.0.7 ARM64 security assessment

**Date** — 2026-12-01
**Decision** — NOT_READY. Preserve the HIGH gate.

## Artifact and provenance

The latest stable RustFS release returned by the upstream API was 1.0.7.
The official Linux ARM64 image is
`docker.io/rustfs/rustfs@sha256:cbe0f3db10595b7b5a9020f80b31430e9d92f69db7914e2d11fc5c14add0c25d`.
Upstream publishes a signed source commit, release SBOM and provenance.
The release is Apache 2.0. Image signature trust and release-to-image
attestation verification remain pending. No newer stable patched ARM64 tag
or official alternative variant was confirmed.
[Release and artifacts](https://github.com/rustfs/rustfs/releases/tag/1.0.7)
[Official Dockerfile](https://github.com/rustfs/rustfs/blob/1.0.7/Dockerfile)

The extracted runtime reports Alpine 3.24.4. The initial Grype report
identifies `libssl3` and `libcrypto3` at `3.5.9-r1` and lists each CVE
against both packages. The table describes the OpenSSL component affected.
This is package-level evidence. Per-process reachability requires separate
verification and does not waive the image gate.

## Findings

OpenSSL rates all five items Low in its advisories and lists the
3.5-series fix in 3.5.10. The scanner classifies the image's package
findings as HIGH. The Alpine v3.24 ARM64 package index currently advertises
3.5.9-r2 for both packages. The Alpine security database records two of
these five fixes at r2. A missing fix entry means the distro fix could not be
confirmed from the checked sources.

| CVE | Affected OpenSSL component | Verified Alpine v3.24 fix | Required application behavior and runtime applicability |
| --- | --- | --- | --- |
| CVE-2026-107494 | QUIC in libssl | No verified fixed APK | Application uses OpenSSL QUIC. RustFS's versioned HTTP/3 dependency uses Quinn with rustls. OpenSSL QUIC use in its S3 listener was not established. |
| CVE-2026-124709 | QUIC server in libssl | 3.5.9-r2 | Application serves QUIC using OpenSSL. The reviewed RustFS HTTP/3 path uses Quinn with rustls. No matching server path was identified. |
| CVE-2026-121482 | X.509/CRL verification in libcrypto | No verified fixed APK | Application verifies untrusted certificates or signed objects through OpenSSL with CRL checking enabled. That configuration was not established for the service or helper. |
| CVE-2026-84786 | DANE TLS client in libssl | No verified fixed APK | Application enables OpenSSL DANE with the relevant PKIX and DANE trust modes. No matching client configuration was established. |
| CVE-2026-107493 | Caller-owned PEM/X.509 stack in libcrypto | 3.5.9-r2 | Caller supplies a pre-existing stack to the affected PEM API and then uses or frees it after a failed parse. Ordinary OpenSSL TLS CA loading does not use that pattern, and no matching caller was established in RustFS. |

[OpenSSL November 24 advisory](https://openssl-library.org/news/secadv/20261124.txt)
[OpenSSL November 17 advisory](https://openssl-library.org/news/secadv/20261117.txt)
[OpenSSL 3.5 fixes](https://openssl-library.org/news/vulnerabilities-3.5/)
[Alpine security database v3.24](https://secdb.alpinelinux.org/v3.24/main.json)
[Alpine ARM64 package index](https://dl-cdn.alpinelinux.org/alpine/v3.24/main/aarch64/APKINDEX.tar.gz)

Both `rustfs` and `rc` were extracted from a stopped disposable
container and identified as statically linked AArch64 ELF executables.
They do not dynamically link the Alpine OpenSSL shared libraries. Static
linking of any other TLS implementation cannot be inferred from that
inspection alone. The pinned source selects rustls and aws-lc for TLS.
The image also ships curl and calls it from optional bootstrap logic. No
candidate was started, so process maps, helper linkage and feature-specific
runtime reachability were not exercised.
[Versioned RustFS manifest](https://github.com/rustfs/rustfs/blob/1.0.7/rustfs/Cargo.toml)
[Workspace TLS features](https://github.com/rustfs/rustfs/blob/1.0.7/Cargo.toml)

## Scan and remediation disposition

The initial immutable Grype scan failed HIGH. Grype confirmed updating
its vulnerability database. The rescanning process and a separate reusable
cache population were stopped when internal headroom dropped below the
12 GiB critical floor. There is no completed refreshed verdict, and no
Trivy result. The new investigation's temporary cache was relocated to
the encrypted SSD. No pre-existing images, volumes, or caches were
deleted. The official candidate was pulled for offline inspection and
retained. No RustFS service was started.

Internal headroom was about 15 GiB before investigation, reached 7.9 GiB,
and was about 10 GiB after stopping the scans and relocating the cache.
Plan to bind scanner databases and temporary files to the external SSD
before retrying. A binary-based patched overlay is estimated to need a
further 0.5–1.5 GiB of peak internal image and build space, excluding scanner
databases. A full Rust rebuild would have larger and unmeasured requirements.
No build was started. Recover the 12 GiB floor plus the measured or budgeted
build margin before attempting qualification.

The Alpine r2 backport alone leaves three findings without a confirmed
distro fix. A future stable image refresh, or a digest-pinned hardened
build using a maintained fully patched base and verified official binaries,
must pass both the unchanged HIGH gate and runtime compatibility checks.
Upstream OpenSSL 3.5.10 is a source-level remediation path. It does not
establish a maintained Alpine image or approved package automatically.
No confirmed upstream RustFS image refresh schedule was found.

S3, DuckDB, TLS/SSE, backup/restore and application integration remain
gated. No exception, threshold change, release tag, commit or push was made.

## Minimal runtime feasibility after storage review

The release tag resolves to `03c8a1733d57a6ffc3095f63f765d396f5d04a3a`. The
ARM64 musl ZIP, CycloneDX SBOM and SLSA provenance statement matched the
upstream release asset SHA-256 digests. The provenance statement identifies
the versioned ZIP and its digest. The ZIP contained only `rustfs`. Its
executable SHA-256 `554839c3d963eb44a7c20390d859dabcdae3659a3aa6bf3881a833dfdc96e7a7`
matches the executable extracted from the official OCI image. GitHub
attestation verification returned HTTP 404 for the ZIP. Signed artifact
provenance and the Distroless base signature remain to be verified. The
1,152-component upstream SBOM includes rustls 0.23.46, aws-lc-rs 1.19.0,
aws-lc-sys 0.47.0, and the Quinn family. Compare compiled features and
embedded dependencies against current advisories before accepting the image.
The upstream inventory does not establish the final candidate's SBOM or
which features are compiled in.

| Runtime | Feasibility |
| --- | --- |
| Distroless static Debian 13 nonroot ARM64 | Preferred candidate. Maintained base supplies CA certificates, tzdata and a non-root identity. Pinned build recipe in `rustfs-distroless.Dockerfile`. |
| Scratch | Possible for the static executable, with independent provisioning and patching of the CA bundle, timezone files, required directories and user identity. More maintenance than Distroless. |
| Maintained minimal distribution | Can preserve shell-based bootstrap and probes. Requires a fully patched and independently scanned base and toolchain, including any curl/TLS packages. The Alpine candidate above remains disqualified. |

The Distroless recipe is designed for single-node operation and execs the
server directly. Before building, verify the base signature and verify the
binary hash immediately before staging it in the build context. Before
running, pre-provision the external data directory for UID 65532, require a
verified bind mount with automatic path creation disabled, and restrict
network access. Qualify in a disposable environment with explicit
credentials and TLS configuration. Check CA trust for outbound TLS, inbound
TLS and DNS, permissions, required configuration files, UTC/timezone data,
SSE, SIGTERM shutdown and restart persistence. No capability additions or
privileged mode are needed in the qualification design.

The shell entrypoint also performs optional bucket bootstrap. An external
provisioner must perform verified TLS readiness probing and enforce the
expected bucket policy and public access block before marking the service
ready for application workloads. Test failure handling and idempotency.
Provisioning with separately scoped credentials remains to be qualified.
The `rc` binary is separate from the checked release ZIP and is absent
from the image recipe.

The internal disk remains below the 12 GiB floor. The candidate was neither
built nor started. No final image digest or candidate SBOM exists, no new
Grype or Trivy verdict exists, and no runtime tests have run. See
`docker-desktop-external-storage-migration.md` for the recovery dependency.
[Distroless runtime contents](https://github.com/GoogleContainerTools/distroless/blob/main/base/README.md)

## Distroless qualification results, 2026-12-01 through 2026-12-02

The 12 GiB internal floor was met after moving Ollama models to DataOpsLake.
The local ARM64 image was built from the pinned Dockerfile, and Cosign verified
the Distroless digest against the publisher identity. The RustFS ZIP signature
attestation remains unavailable. The local image index digest is
`sha256:2cd4a76afc25aa48d94ee9c9950a05ac1c3357d0a5cf94acb9bb60ab1a098b3f`.
The ARM64 manifest digest is
`sha256:806f4ff7e900ae9b2805acb3f1cd742d3a8129cb8997b16fbdf242badfc694af`.
The Syft CycloneDX SBOM lists 952 components and hashes to
`495721d01f31b7f61732cadef967b2ddd75142cda7326e07d8096291df6e13be`.
Artifacts and reports are in
`/Volumes/DataOpsLake/dataops-ai/build-artifacts/rustfs-distroless-1.0.7`.

Grype 0.122.1 with its updated December 1 database and Trivy 0.76.2 with its
updated database reported zero HIGH or CRITICAL findings in the candidate
image and in the upstream Cargo SBOM. Trivy's image scan detected six Debian
packages and did not detect a language manifest. The separate upstream SBOM
scans cover Cargo dependency versions, with the usual caveats about optional
features and third-party inventory accuracy. Published upstream RustFS
HIGH/CRITICAL affected ranges reviewed on December 2 did not include 1.0.7.
The five HIGH findings on the official Alpine image remain open for that image.

The disposable loopback instance ran as UID/GID 65532 with a read-only root
filesystem, all capabilities dropped, no-new-privileges and a 768 MiB limit.
Verified TLS readiness, boto3 S3 operations, range reads, multipart completion,
anonymous rejection, public bucket policy rejection, a scoped IAM reader
and direct DuckDB Parquet read all passed. Restart and container replacement
preserved synthetic objects. An incomplete multipart upload remained invisible
after restart and could be aborted. SSE-C passed with the customer key and
rejected reads without it. SSE-KMS and SSE-S3 passed with an explicitly
provisioned key and default key configuration, respectively. Known plaintext
markers were absent from the persisted SSE-KMS and SSE-S3 object files.
An encrypted synthetic object export was decrypted and restored to a separate
bucket on the same SSD. A post-restart snapshot was 0.05% CPU and 19.67 MiB
memory. The instance exited with code 0 and its container was removed.

Final qualification remains NOT_READY. Independent encrypted restore remains
untested. The synthetic bind mount used permissive mode within a private test
directory. Deployment permissions, absence/replacement of the SSD at runtime,
production bootstrap and application fail-closed integration still require
validation. No application deployment or real ingestion occurred.
