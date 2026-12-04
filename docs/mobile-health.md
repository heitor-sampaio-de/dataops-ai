# Phase 6.6 native iOS health collector

## Safety and status

Phase 6.6 is synthetic-only. The mobile API defaults off, the iOS HealthKit
adapter rejects authorization and collection, and the running Mac Mini is
unchanged. Do not set `DATAOPS_HEALTH_SYNTHETIC_ONLY=false`; settings validation
rejects that configuration while this phase is active.

The Xcode project is at
`apps/ios/DataOpsHealthCollector/DataOpsHealthCollector.xcodeproj`. It provides
Overview, Synchronization, Activity, and Settings tabs. Status and queue fields
come from the synchronization engine. Metric cards are explicitly labeled demo
data. The screenshots were captured by XCUITest on iPhone 17 running iOS
27.2. [Overview](screenshots/phase-6.6-overview.png),
[Synchronization](screenshots/phase-6.6-synchronization.png),
[Activity](screenshots/phase-6.6-activity.png), and
[Settings](screenshots/phase-6.6-settings.png).

## Canonical protocol

Schema `1.0` uses discriminated quantity, sleep-session, sleep-stage, workout,
and deletion records. All timestamps are ISO 8601 UTC. Quantity units are
allowlisted per metric. Phase 6.6 batch acceptance requires the
`synthetic.health` source, synthetic identifiers, and empty metadata.
GPS and unrestricted HealthKit metadata are excluded.

The shared fixture is `tests/fixtures/health/quantity_v1.json`. Python and Swift
sort keys, omit absent optional fields, emit UTC dates, use shortest integral
number encoding, and SHA-256 the resulting UTF-8 JSON. Steps and energy are not
added across overlapping sources. A logical sample is identified by source,
source application, and source record ID; the collecting device is not part of
that identity. Sleep intervals remain typed intervals rather than numeric
samples. Source-priority resolution is deferred until actual source
availability is authorized and measured.

Upsert replaces the current logical record. Delete is a tombstone referencing
the stable source record ID. Duplicate identical batches are safe. Conflicting
reuse of a batch ID is rejected. Late and out-of-order accepted records are
reduced by logical identity when Gold is rebuilt; current implementation does
not claim event-time conflict resolution between different source apps.

## Queue and background behavior

SQLite uses WAL and full synchronous writes. Enqueue and anchor advancement are
one immediate transaction. States are `PENDING`, `IN_FLIGHT`, `ACKNOWLEDGED`,
`RETRY_SCHEDULED`, `FAILED`, and `QUARANTINED`. Interrupted in-flight work is
recovered to retry, and exponential backoff has deterministic bounded jitter.
Capacity exhaustion pauses collection without advancing the anchor.
Acknowledged queue entries are pruned on a later synchronization after seven
days or beyond the 100 most recent acknowledgements. Unacknowledged work
survives automatic pruning.

The queue directory uses iOS
`completeUntilFirstUserAuthentication` protection and is excluded from backup.
This supports background work after first unlock while keeping data unavailable
before first unlock after reboot. BGAppRefreshTask is registered, persists work
before expiration, and cancels cleanly. iOS chooses execution timing; manual
synchronization is the reliable fallback. Simulator behavior does not validate
physical-device background delivery.

## API and enrollment

Operator routes:

- `POST /api/v1/health/enrollment-codes`
- `POST /api/v1/health/devices/revoke`
- `POST /api/v1/health/devices/rotate`

Enrollment/device routes:

- `POST /api/v1/health/devices/enroll`
- `POST /api/v1/health/batches`
- `GET /api/v1/health/batches/{batch_id}`
- `GET /api/v1/health/sync/status`
- `GET /api/v1/health/datasets`
- `GET /api/v1/health/capabilities`

The app defaults to `https://localhost:8443/` for isolated development.
Configure a TLS certificate trusted by the test device and valid for the
configured hostname. Keep the private key outside the checkout.
Use a disposable simulator and import the development CA for that simulator
with `xcrun simctl keychain <simulator-id> add-root-cert <ca.pem>`. Run
`uv run --extra data --locked python -m apps.api.disposable --cert <cert.pem> --key <key.pem>`
with `DATAOPS_API_HOST=127.0.0.1`, `DATAOPS_API_PORT=8443`, and a non-default
loopback PostgreSQL port. The disposable API binds and checks the IPv4
loopback socket before handing that same socket to Uvicorn.
Create an enrollment code using the operator bearer against the HTTPS
enrollment-code route. Enter only the single-use code in the app. Keep the
operator token, device token and certificate key out of command history,
screenshots and logs. Use the existing external-volume preflight for real
object storage. The local PostgreSQL tests substitute that guard explicitly.

The batch route requires `Authorization`, `Idempotency-Key`, and
`X-Payload-SHA256`. It returns only after the PostgreSQL transaction commits.
Status distinguishes accepted, Bronze, Silver, Gold, rejected, and quarantined.
Cross-device status lookup returns no batch. Device tokens are stored only in
Keychain; UserDefaults holds the non-secret device ID and backend URL.

## Local build and tests

```sh
xcodebuild -project apps/ios/DataOpsHealthCollector/DataOpsHealthCollector.xcodeproj \
  -scheme DataOpsHealthCollector -sdk iphonesimulator \
  -destination 'platform=iOS Simulator,name=iPhone 17,OS=27.2' \
  CODE_SIGNING_ALLOWED=NO build

xcodebuild test \
  -project apps/ios/DataOpsHealthCollector/DataOpsHealthCollector.xcodeproj \
  -scheme DataOpsHealthCollector -sdk iphonesimulator \
  -destination 'platform=iOS Simulator,name=iPhone 17,OS=27.2' \
  CODE_SIGNING_ALLOWED=NO

uv run --extra data --locked pytest
uv run --locked ruff check .
uv run --extra data --locked mypy .
```

For PostgreSQL, use a disposable database, set the ordinary `DATAOPS_DB_*`
variables, run `uv run --locked alembic upgrade head`, then run
`DATAOPS_TEST_POSTGRES=1 uv run --locked pytest
tests/integration/test_health_postgres.py`. Revision `0008_health_ingestion`
depends on `0007_lake_catalog`. Downgrade to `0007_lake_catalog` removes only
the four health ingestion tables. Never run this migration against the current
Mac Mini database without separate authorization and a verified backup.

## Physical iPhone preparation

The bundle identifier is `com.heitorsampaio.DataOpsHealthCollector`, deployment
target is iOS 17, and the project includes HealthKit entitlement and read-only
usage text. In Xcode:

1. Open Signing & Capabilities and select the intended Team.
2. Keep Automatically manage signing enabled and confirm Xcode creates a
   profile containing HealthKit for this bundle ID.
3. Unlock and connect the iPhone, enable Developer Mode, trust the Mac, and
   select the device run destination.
4. Install and launch only in synthetic mode. Do not grant Health permissions.

The detected iPhone 12 is currently unavailable to Xcode, and installed
profiles inspected on the MacBook did not contain the HealthKit entitlement.
No physical-device installation or HealthKit capability claim has been made.
The unsigned device build verifies compilation independently of provisioning.

## Future Mac Mini deployment procedure

This is preparation, not authorization to deploy.

1. Create an encrypted database backup and record restore evidence. Confirm the
   external volume UUID, capacity gates, RustFS image, IAM roles, and loopback
   TLS endpoint. Do not change RustFS.
2. Select an approved Phase 6.6 checkpoint from the feature branch. Review the
   dependency lock, migration SQL, environment diff, and security results.
3. Create a high-entropy `DATAOPS_HEALTH_CREDENTIAL_PEPPER` outside Git. Require
   `DATAOPS_API_AUTH_ENABLED=true`. Set `DATAOPS_HEALTH_INGESTION_ENABLED=true` and keep
   `DATAOPS_HEALTH_SYNTHETIC_ONLY=true`.
4. Apply `0007` and `0008` only in the authorized maintenance window. Add the
   four manual mobile Airflow DAGs and the existing least-privilege RustFS
   identities. Do not expose PostgreSQL, RustFS, Airflow, or Ollama.
5. Verify Tailscale HTTPS certificate and hostname, Funnel disabled, exact CORS,
   enrollment, authenticated acceptance, storage fail-closed behavior, Bronze
   through Gold, freshness, RCA, and redacted audit events.
6. Roll back by disabling the health feature flag, removing the mobile DAGs,
   reverting application code, and downgrading `0008` only if no accepted data
   must be retained. Restore the encrypted backup if schema rollback is unsafe.

### Qualified artifact for isolated testing

The qualified ARM64 RustFS image was absent from the MacBook's local Docker
image cache. In a separately authorized transfer session, locate the qualified
OCI artifact described in
[the qualification record](adr/rustfs-1.0.7-security-assessment.md). Copy the
archive over the private tailnet without credentials or data volumes. Compare
the archive SHA-256 on both hosts and verify its OCI index and ARM64 manifest
against the two recorded digests before importing. Recheck the imported image
against the approved manifest. Use a new disposable storage root, loopback
trusted TLS, and newly issued credentials. Reuse the existing IAM policy
boundaries and keep the API, database, scheduler, and object storage separate
from the stable deployment.

## Privacy, deletion, and limitations

No raw record is sent to Ollama, agent evidence, logs, or Incident Memory.
Operational evidence contains bounded counts, status, lag, timestamps, and
correlation IDs. Local removal deletes the local credential and queue but does
not represent server revocation. An operator must revoke the server device.

Deletion is logical in the queue, acceptance ledger, and active lake snapshots.
Physical removal from immutable objects requires a separately authorized
retention/compaction process. Historical object versions and encrypted backups
remain until their retention periods expire. Immediate physical erasure is not
claimed.

Remaining operational gates include encrypted independent backup/restore,
external SSD disconnect recovery, production credential rotation and key
recovery, deployment authorization, physical-device entitlement/background
validation, explicit consent, real HealthKit authorization, and Phase 6.7 Halo
source validation. The upstream RustFS ZIP attestation limitation remains open.

## Local verification and performance

The branch is `feat/phase-6.6-healthkit-collector` from approved checkpoint
`92b814a1a95a5817af6d99f7abc123bbdb2e9a1d`. Xcode 27.2 and Swift 6.4.2
built for Simulator and generic iOS. Five XCTest tests and one XCUITest passed.
The UI test covers the unenrolled synthetic experience and disabled real
collection. It does not exercise live enrollment or upload.

The Python suite finished with 216 passed and four skipped. Ruff, mypy,
JavaScript syntax and Git whitespace checks passed. PostgreSQL 17 tests used
a disposable loopback database. The migration chain
was exercised from `0006_memory_permissions` to `0008_health_ingestion` and
back. Real PostgreSQL and PyArrow/DuckDB tests used an in-memory object store
to verify manifest visibility, replay, Gold output, storage-failure RCA,
and retrieval of a prior failure from Incident Memory. The guarded Gold reader
also suppressed results when simulated storage disappeared during retrieval.

The MacBook Pro used Apple M5, 24 GiB RAM, macOS 27.2, and Docker Desktop
29.7.2. API timing used FastAPI TestClient in process, PostgreSQL in Docker,
250 synthetic quantity records per batch, and a simulated storage guard.
End-to-end elapsed time for API acceptance was 1.068 s for 1,000 records
(937 records/s), and 4.212 s for 10,000 (2,374 records/s). Mean acceptance
latency per batch was 243 ms and 92 ms, respectively. Generation,
validation, serialization and hashing took 0.096 s and 0.538 s. The Python
process peak RSS was 128.4 MiB, excluding PostgreSQL and Docker.

In a separate Bronze-to-Gold run using an in-memory catalog and object store,
PyArrow and DuckDB processed 1,000 records in 0.126 s and 10,000 in 0.163 s.
Parquet output across all layers totaled 116,652 bytes and 1,153,520 bytes.
These single local runs exclude TLS transport, RustFS, Airflow, iOS queue
growth, and production resource contention. No 100,000-record mobile
benchmark was run.

The Mac Mini hostname matched the reachable Tailscale peer. The existing
`/health` route returned HTTP 401 over verified TLS and a certificate
expiring 2027-02-24. No operator token was sent. The existing host security
command passed 10 of 12 checks against the disposable MacBook API. The
Tailscale Serve/Funnel and Ollama listener checks did not pass in that
topology. Remote deployment readiness and production security validation
remain open.

## Final qualification follow-up

### Event-driven sync audit

- **HealthKit observer and anchored query**. `HKObserverQuery` and
  `HKAnchoredObjectQuery` are implemented. The app delegate invokes the
  registration entry point during startup. Its compile-time gate returns
  before HealthKit registration, authorization, or reads in Phase 6.6.
- **Background delivery**. Both entitlement keys are in the source. The
  dormant observer requests hourly delivery for quantity metrics and
  immediate delivery for sleep and workouts. iOS controls actual delivery.
  The callbacks complete after local staging. Entitlements and callback
  timing remain unverified on physical hardware.
- **Anchors, inserts, deletes, and outbox**. The guarded HealthKit path
  separates metric anchors and writes changes with the next anchor in one
  transaction, including empty pages. It has a distinct local-only database.
  The synthetic transport and server independently reject real records.
  Simulator tests exercise isolated metric scopes and transactional synthetic
  staging. HealthKit insert and delete callbacks have not run.
- **Automatic synthetic sync**. The persisted toggle defaults off.
  Enrollment with the toggle enabled and the explicit synthetic event action
  can stage fresh work. Foreground entry, network restoration, the next
  eligible retry, and BGTaskScheduler reconcile queued work without collecting
  another batch. Manual collection and manual retry remain available.
  BGTaskScheduler execution timing and retries after actual device sleep
  require physical-device testing.
- **Background URLSession**. Incomplete. Scheduled reconciliation currently
  uses an ephemeral session with redirects refused. Foundation background
  sessions automatically follow redirects and cannot call the redirect
  delegate. A background-safe upload protocol must preserve the authorized
  destination before enabling it for authenticated uploads.
  [Apple Foundation documentation](https://developer.apple.com/documentation/foundation/urlsessiontaskdelegate/urlsession(_:task:willperformhttpredirection:newrequest:completionhandler:))

### PostgreSQL listener incident

On 2026-12-02 the initial disposable database used Docker's implicit host
address. The Docker Desktop backend logged forwarding from
`0.0.0.0:55432` at **12:59:40.006451 BRT** and removed it at
**13:04:25.674595 BRT**, an elapsed **4 min 45.668 s**. The removal log
also shows the underlying listener as `[::]:55432`. A short-lived
reservation began about 137 ms before the database forward was established.
The loopback-only replacement was established at 13:04:25.839888 BRT.
Docker events corroborate container start, stop and removal.

The listener could have been reached from interfaces allowed by the
MacBook's network and firewall at the time. Internet reachability was not
established. The initial container used a disposable test database and
password, no production mount and synthetic fixtures. A successful login
could have exposed or modified the synthetic rows, schema, and credential
verifiers stored during that test. The inspected host logs document the
forwarding lifecycle but do not provide complete database connection or
network-flow auditing. No unauthorized database session was identified from
the available evidence, and unauthorized access cannot be ruled out.
The instance was removed and the password is retired.

For subsequent tests, set a fresh disposable `POSTGRES_PASSWORD` outside
the checkout and run `uv run --extra data --locked dataops start-disposable-postgres`.
This command and the guarded RustFS launcher validate Docker's declared
bindings before start, then inspect effective bindings and the macOS
listener. Unexpected ports, wildcard listeners and all IPv6 publications
are rejected. A post-start check failure removes only the just-created
container. Qualification confirmed `127.0.0.1:55432` in both Docker and
`lsof`. The local TLS smoke check also confirmed `127.0.0.1:18443`,
trusted-host HTTP 401, and certificate hostname mismatch rejection.
An additional HTTPS smoke test enrolled a synthetic device into the disposable
PostgreSQL, accepted its scoped credential, and rejected a valid authenticated
batch with HTTP 503 `volume_identity_unconfigured` using the real storage
preflight. Code creation plus enrollment took 49.1 ms in one local run.
The full regression suite passed 227 tests with four skipped.

### Remaining gates

The iPhone 12 was detected as unavailable. The exact approved RustFS
index was absent from Docker Desktop, and the encrypted DataOpsLake volume
was absent from the MacBook. No alternate object store was used for
acceptance. The Mac Mini refused the read-only SSH connection, so its
capacity gate, the full 12 deployment-host security checks and production
resource impact remain unverified. The local checks do not close those
gates. End-to-end latency and per-stage CPU, memory and disk measurements
must be repeated against the complete isolated stack after the preserved
artifact is available. Previous local segment timings are retained above.

The four backend opt-ins still skipped are one live Incident Memory test,
two controlled Airflow investigation tests, and one Playground acceptance
test. They need prepared isolated services and fixtures. No test ran
against stable production storage or services.

The final signed-simulator run passed **eight XCTest tests and one XCUITest**,
with no skips. It exercised the automatic toggle and confirmed that the
real HealthKit control remained disabled. The Keychain test passed across
separate store instances on the simulator. The SQLite test reopened the
outbox and replayed the same batch after a simulated offline error. The
unsigned generic iOS build also succeeded. Simulator signing is not evidence
of developer provisioning or physical-device HealthKit capability.

Acceptance status remains `NOT_READY`. `BUILD_VERIFIED`,
`SIMULATOR_VERIFIED`, and bounded `BACKEND_VERIFIED` have local evidence.
`EVENT_DRIVEN_IMPLEMENTATION_VERIFIED` is partial because native background
URLSession upload remains incomplete. `DEVICE_VERIFIED`,
`SYNTHETIC_E2E_VERIFIED`, `REMOTE_DEPLOYMENT_READY` and
`OPERATIONAL_READY` remain open.

## Local closure

### Incident containment and credential reuse

The root cause was the Docker argument `-p 55432:5432`. The omitted host
address requested a wildcard listener. The affected PostgreSQL 17 database
and role were both named `dataops` and used a disposable password for host
connections. The original container was auto-removed, so its HBA file and
connection logs are unavailable. A guarded reproduction using the same
image and initialization mode confirmed `scram-sha-256` on its catch-all
host rule. That verifies the reproduced defaults.

The exposed password was reused in the loopback-only replacement and a
later disposable run. Those containers were removed. Later guarded
launches used fresh values. No active match was found in the inherited
environment, known runtime files (none present), or running local
containers (none present) at the closure check. That search does not
establish non-reuse on another host or in a secret store. If the retired
value is found elsewhere, isolate that service, generate a new database
role password, update its consumers through the secret store, retire old
sessions after coordinating downtime, and verify the old password fails.
If there is evidence of a database read, revoke or rotate affected
enrollment and device credentials and replace any reused API secret.

The MacBook application firewall was disabled when inspected. Local
Tailscale was running and reported no Serve or Funnel configuration.
That snapshot cannot establish historical firewall or tailnet state,
router forwarding, external access, or the absence of unauthorized use.
No network settings changed. The listener was contained by stopping and
removing the exact disposable container, then verifying the replacement
on loopback and retiring the reused password.

The development Make targets verify rendered Compose configuration and
effective listeners. The guarded PostgreSQL and RustFS launchers remove
only the newly created container if post-start validation fails.
`make ollama-dev` overrides `OLLAMA_HOST` to IPv4 loopback and validates
the exact listener and process. These checks cover repository launch paths.
Ollama was absent locally. Airflow's rendered configuration passed; an
Airflow runtime was not started in this closure.

### Foreground uploads and origin policy

Native background URLSession uploads are **deferred**. An HTTPS certificate
authenticates the host reached but does not authorize a redirect to a
different valid HTTPS origin. The background transfer API does not invoke
the redirect delegate, and checking the final URL occurs after sending.
No alternative was demonstrated that preserves destination and credential
boundaries. The ephemeral foreground session still refuses redirects.
Uploads may pause when iOS suspends the app. The outbox, manual sync and
BGTaskScheduler reconciliation remain available.
[Apple Foundation background transfer limits](https://developer.apple.com/documentation/foundation/downloading-files-in-the-background)

The app accepts credential-free HTTPS origins on local IPv4 loopback or a
separate Tailscale DNS endpoint named `dataops-qualification.<tailnet>.ts.net`.
The stable endpoint is outside that allowlist. The project leaves the signing
team unset. Select a local team in Xcode or supply `DEVELOPMENT_TEAM` on the
build command line. Neither the actual tailnet hostname nor the local signing
team setting is included in the source checkpoint. Authentication tests generate
their disposable secrets at runtime.
The default remains localhost. The unauthenticated collector probe returns
an empty 204 response when enabled, with no database query, identifiers or
data. Settings distinguish network path, HTTPS reachability and
authenticated API status.

### Physical iPhone and handoff

The physical candidate was the connected, paired iPhone 18 Pro Max with
Developer Mode enabled. The iPhone 12 was unavailable. An existing local
profile signed the app; DeviceCtl installed and launched the signed bundle.
Both HealthKit entitlement keys were verified in the signature. Real
HealthKit access remained disabled.

For physical UI automation, open the project in Xcode, select the
`DataOpsHealthCollectorUITests` target, and open **Signing & Capabilities**.
Choose the app's development team, enable automatic signing for the test
runner, and approve any runner registration prompt yourself. For app-hosted
tests, unlock the iPhone and keep it awake and connected. Select
`DataOpsHealthCollectorDeviceUnitTests` and run **Product → Test**. If
pairing is lost, use **Window → Devices and Simulators**, connect over USB,
and accept the Trust prompt on the intended iPhone. Developer Mode is
under **Settings → Privacy & Security → Developer Mode**. No HealthKit
permission is needed for these tests.

The separate [Mac Mini integration handoff](phase-6.6-mac-mini-handoff.md)
contains the isolation, migration, immutable image, TLS, E2E, resource and
cleanup procedure. This closure made no SSH attempt and changed no Mac Mini
service.

### Intermediate checkpoint evidence

- `LOCAL_IMPLEMENTATION_READY_FOR_CHECKPOINT`. Phase 6.6 overall remains
  `NOT_READY`. This records local qualification before checkpoint publication.
- Simulator iPhone 17 passed nine XCTest and one XCUITest with zero skips.
  Its XCUITest visited all four tabs and checked the automatic toggle,
  enrollment guidance and disabled HealthKit access.
- The iPhone 18 Pro Max passed all nine app-hosted XCTest tests with zero
  skips, including Keychain persistence, durable queue reopen, offline
  retry using a simulated network failure, the origin policy and disabled
  real collection. The signed app was relaunched afterward. The separate
  UI runner profile is missing, so four-tab verification is simulator-only.
  End-to-end enrollment and uploads from the physical device remain open.
- With a fresh guarded PostgreSQL instance, Python passed 234 tests and
  skipped four live opt-ins described above. Compose rendering, Ruff,
  mypy, JavaScript syntax and `git diff --check` passed. The existing
  security command passed 10 of 12 checks on the disposable MacBook setup.
  Its Serve/Funnel configuration and Ollama listener checks were not met
  there. These results do not qualify the Mac Mini.
- The RustFS/Airflow end-to-end test, physical UI automation, Mac Mini
  integration and deployment-host checks remain open. Native background
  URLSession upload is explicitly deferred.

### Exact file inventory

The following files are changed or added on the feature branch.

```text
.env.example
.gitignore
Makefile
README.md
apps/api/dependencies/auth.py
apps/api/dependencies/limits.py
apps/api/disposable.py
apps/api/main.py
apps/api/routes/health_ingestion.py
apps/api/routes/investigations.py
apps/cli/development_network.py
apps/cli/main.py
apps/ios/DataOpsHealthCollector/DataOpsHealthCollector.xcodeproj/project.pbxproj
apps/ios/DataOpsHealthCollector/DataOpsHealthCollector.xcodeproj/project.xcworkspace/contents.xcworkspacedata
apps/ios/DataOpsHealthCollector/DataOpsHealthCollector.xcodeproj/xcshareddata/xcschemes/DataOpsHealthCollector.xcscheme
apps/ios/DataOpsHealthCollector/DataOpsHealthCollector.xcodeproj/xcshareddata/xcschemes/DataOpsHealthCollectorDeviceUnitTests.xcscheme
apps/ios/DataOpsHealthCollector/DataOpsHealthCollector/App/AppModel.swift
apps/ios/DataOpsHealthCollector/DataOpsHealthCollector/App/BackgroundCoordinator.swift
apps/ios/DataOpsHealthCollector/DataOpsHealthCollector/App/DataOpsHealthCollectorApp.swift
apps/ios/DataOpsHealthCollector/DataOpsHealthCollector/App/RootView.swift
apps/ios/DataOpsHealthCollector/DataOpsHealthCollector/Core/Configuration/AppConfiguration.swift
apps/ios/DataOpsHealthCollector/DataOpsHealthCollector/Core/Networking/HealthAPIClient.swift
apps/ios/DataOpsHealthCollector/DataOpsHealthCollector/Core/Observability/AppLogger.swift
apps/ios/DataOpsHealthCollector/DataOpsHealthCollector/Core/Persistence/QueueStore.swift
apps/ios/DataOpsHealthCollector/DataOpsHealthCollector/Core/Persistence/SyncEngine.swift
apps/ios/DataOpsHealthCollector/DataOpsHealthCollector/Core/Security/KeychainStore.swift
apps/ios/DataOpsHealthCollector/DataOpsHealthCollector/Data/HealthKit/HealthKitProvider.swift
apps/ios/DataOpsHealthCollector/DataOpsHealthCollector/Data/HealthKit/HealthKitStartup.swift
apps/ios/DataOpsHealthCollector/DataOpsHealthCollector/Data/Synthetic/SyntheticHealthProvider.swift
apps/ios/DataOpsHealthCollector/DataOpsHealthCollector/Domain/HealthRecord.swift
apps/ios/DataOpsHealthCollector/DataOpsHealthCollector/Domain/Protocols.swift
apps/ios/DataOpsHealthCollector/DataOpsHealthCollector/Features/Activity/ActivityView.swift
apps/ios/DataOpsHealthCollector/DataOpsHealthCollector/Features/Overview/OverviewView.swift
apps/ios/DataOpsHealthCollector/DataOpsHealthCollector/Features/Settings/SettingsView.swift
apps/ios/DataOpsHealthCollector/DataOpsHealthCollector/Features/Synchronization/SynchronizationView.swift
apps/ios/DataOpsHealthCollector/DataOpsHealthCollector/Resources/DataOpsHealthCollector.entitlements
apps/ios/DataOpsHealthCollector/DataOpsHealthCollector/Resources/Info.plist
apps/ios/DataOpsHealthCollector/Tests/EventSynchronizationTests.swift
apps/ios/DataOpsHealthCollector/Tests/HealthCollectorTests.swift
apps/ios/DataOpsHealthCollector/UITests/CollectorNavigationTests.swift
docs/adr/0002-phase-6.6-mobile-health.md
docs/architecture.md
docs/development.md
docs/mobile-health.md
docs/phase-6.6-mac-mini-handoff.md
docs/roadmap.md
docs/screenshots/phase-6.6-activity.png
docs/screenshots/phase-6.6-overview.png
docs/screenshots/phase-6.6-settings.png
docs/screenshots/phase-6.6-synchronization.png
docs/security.md
lake_airflow/dags/mobile_health.py
migrations/versions/0008_health_ingestion.py
pyproject.toml
src/dataops_ai/config/settings.py
src/dataops_ai/db/models.py
src/dataops_ai/health/__init__.py
src/dataops_ai/health/contracts.py
src/dataops_ai/health/security.py
src/dataops_ai/health/service.py
src/dataops_ai/health/tools.py
src/dataops_ai/investigations/models.py
src/dataops_ai/lake/disposable.py
src/dataops_ai/lake/mobile.py
src/dataops_ai/lake/mobile_worker.py
src/dataops_ai/lake/pipeline.py
src/dataops_ai/lake/startup.py
src/dataops_ai/lake/tools.py
src/dataops_ai/lake/worker.py
src/dataops_ai/memory/signature.py
tests/conftest.py
tests/fixtures/health/quantity_v1.json
tests/integration/test_health_api_boundaries.py
tests/integration/test_health_postgres.py
tests/unit/test_disposable_listeners.py
tests/unit/test_health_contracts.py
tests/unit/test_mobile_lake.py
```
