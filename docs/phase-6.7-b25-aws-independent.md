# AWS-independent HALO qualification

Candidate: `cba2e049ffae0e0212000dbe5a6fd034aaca4db8`. The qualification
uses disposable PostgreSQL and Airflow, the previously approved RustFS image,
and the verified internal qwen2.5:3b model. The PostgreSQL and RustFS Docker
ports and the isolated Ollama listener bind to loopback. The FastAPI request
path is tested through its ASGI test client. No public listener is needed.

The production RustFS volume preflight rejects an unavailable mount. To exercise
the local storage contract, the disposable harness substitutes only the
APFS volume identity gate. TLS checks, RustFS stage permissions, application
encryption, transactional publication and catalog checks remain active.
The API and Airflow harness denies reads from /Volumes/DataOpsLake. Synthetic
encryption keys exist in memory and cross an owner-only Unix socket for the
disposable Airflow workers. Empty AWS SDK configuration files ensure that RustFS
uses only its temporary local S3 credentials.

## Measured results

The isolated setup and workload took 56.052 seconds wall clock. The disposable
database reached Alembic 0008_health_ingestion. All 12 Airflow task executions
passed over three cycles. The two batches carried nine initial records plus a
late upsert and a tombstone. Initial submissions returned 201 and duplicate
submissions returned 200. Exactly two publications per Bronze, Silver and Gold
were present after the replay. Authenticated local Ollama analytics returned
evidence for all six metrics. Synthetic schema drift produced one incident
with two linked occurrences. RustFS quarantine was provisioned, and this
fixture had no quarantine publication.

The combined regression passed 348 tests with four skips. Ruff, mypy,
JavaScript syntax, Swift syntax with bare-slash regex enabled, and Git diff
checks passed. Swift syntax validation does not build or run the iOS target.
Server-side replay compatibility passed. Physical iPhone offline queue and
relaunch remain untested. All 12 stable security checks passed. Mac Mini stable
revision remains 3ce08c2 and remote main remains 8353d50.

## Private HTTPS proposal and MacBook handoff

The iOS allowlist accepts a tailnet FQDN of the form
`https://dataops-qualification.<tailnet>.ts.net/` with no path or query.
Reserve that exact hostname with a separate Tailscale Service if supported
on the host, or use an approved dedicated tailnet node with that name.
The temporary routing change is authorized for this exercise. Advertise it
only after the isolated backend passes its unmodified storage preflight.
The backend stays on a dedicated loopback port. Keep the stable Serve route
and Funnel settings intact. Restrict reachability to the approved MacBook and
iPhone, validate the certificate chain and hostname with normal TLS checks,
and confirm device enrollment and cross-device access rejection. Rollback
removes only the approved qualification endpoint and stops its isolated
backend.

MacBook handoff after the operator supplies the verified HTTPS endpoint
and the published qualification ref:

1. Fetch that ref and check out
   the exact published qualification SHA in an isolated worktree.
   Verify with `git rev-parse HEAD`.
2. Open `apps/ios/DataOpsHealthCollector/DataOpsHealthCollector.xcodeproj`
   in full Xcode, select scheme `DataOpsHealthCollector`, the approved
   development signing team, and the connected physical iPhone. Build and
   run tests, then install the candidate.
3. Join the approved tailnet and configure the exact qualification HTTPS
   hostname. Use **Enroll synthetic device** with a disposable one-time code.
   Keep the built-in synthetic mode. Check that missing credentials fail on
   authenticated routes and the device can fetch its capabilities.
4. Use **Generate synthetic event** to exercise heart rate, oxygen saturation,
   sleep stages, body temperature, steps and HRV RMSSD. Queue another event
   while disconnected, background and reopen the app, then reconnect and
   retry twice. Compare queue state, batch acknowledgment, correlation ID
   and cursor. Verify one publication and no lost records.
5. Reconcile PostgreSQL, Bronze, Silver, Gold and quarantine. Verify
   authenticated analytics for all six metrics. Report the SHA, iOS version,
   result counts and timings using synthetic identifiers only. Revoke the
   disposable device identity and remove the qualification endpoint after
   the test.

## Handoff gate

The external preflight rejected the real internal APFS volume in 108.6 ms.
The explicit `internal-synthetic` profile now validates the internal Data
volume UUID, APFS, FileVault and encryption using diskutil. It requires a
dedicated owner-only internal directory, authenticated loopback API, a
named disposable PostgreSQL database and synthetic ingestion. The stable app
selects external mode explicitly. There is no automatic provider fallback.

The internal profile requires an owner-only
`/private/tmp/dataops-internal-qualification-<16 lowercase hex digits>`
with `objects`, `query-tmp` and an isolated circuit state at `state`.
The preflight checks the disk floor, rejects symlinks and other devices,
and blocks further processing above 512 MiB or 20,000 entries in the two
storage directories. The isolated API permits at most 32 new batches
and continues to honor acknowledged replays. Use a loopback-only RustFS
TLS endpoint separate from the standard RustFS port. Stop the isolated
run if it reaches a budget. The 512 MiB check is a preflight threshold,
not a filesystem quota.

Live checks using the unmodified profile guards returned authenticated
HTTP 200 readiness in 412.2 ms and HTTP 401 for anonymous and invalid
credentials. One-time synthetic enrollment succeeded once, replay returned
401, and the test identity was revoked. RustFS, PostgreSQL and Ollama were
isolated on loopback, with an initialized disposable Airflow catalog.
The host rejected Tailscale Service advertisement because the stable
node is untagged. The stable route and Funnel configuration remain unchanged.
Physical-device handoff requires a separate tagged service host or separately
authorized tailnet configuration that can provide the required HTTPS hostname.

Once the private route is verified, issue a fresh one-time enrollment code
via the authenticated operator API. Deliver it only to the operator via a
private local channel. After testing, revoke the disposable device, remove
only the qualification HTTPS service, stop the isolated API, Airflow, Ollama,
PostgreSQL and RustFS, then reconfirm stable Serve, Funnel and all 12 controls.
Preserve evidence separately from temporary credentials.

## Scope boundaries

Local results leave AWS STS renewal, scheduled 15-minute backup publication,
AWS recovery-point freshness and alert delivery open. The prior AWS security
and restore evidence remains valid for its measured scope. Credential and
identifier retention, controlled cold boot, and physical iPhone execution
remain separate operational gates. Previously exposed R2 credentials await
consumer-reviewed revocation. R2 is outside the AWS qualification critical path.
