# Phase 6.7-A local HealthKit discovery

Discovery requests read access from Apple Health only after the operator taps **Connect Apple Health**. The app remembers successful completion of the request across restarts. HealthKit determines which samples each query can return. Previously answered permissions can complete without showing the prompt again.

**Find sources** queries a selected metric and time window and shows all sources returned by HealthKit. The source picker shows source names, with the bundle identifier and observed source revision shown for the selected source. Use **HALO sources only** to restrict the list to the exact expected bundle identifier, `com.halo.HaloDevices`. The scanner verifies that identifier against the source revision returned by HealthKit for each matched sample.

Choose **Read next page** to scan. Each request is limited to 250 HealthKit changes. A full page can be followed by an empty page. Page summaries cover the locally scanned rows. Earliest listed time is the earliest scanned sample. Observed spacing is the minimum and maximum time between consecutive scanned samples. Those figures can change as later pages arrive. The optional heart rate mean comes from HealthKit statistics for the selected source and window.

Anchors and samples are stored together by metric, source and time window. Dates are displayed in UTC. Rolling windows use a fixed query start for that anchor and exclude aged-out samples from the displayed summary. A page atomically saves UUID insertions and deletions alongside its new anchor. The ledger holds up to 12,000 sample rows and known UUID tombstones across all scopes. Replaying a deleted UUID cannot recreate a previously scanned row. **Clear Local Discovery State** removes saved results and anchors from the collector and leaves Apple Health records and permissions intact. iOS complete file protection and backup exclusion apply to the Discovery store.

Entering Discovery cancels application network requests and pending synthetic background work. The app blocks new transport requests while Discovery is active and leaves the synthetic upload queue in separate storage. Discovery queries are operator-initiated and cancellable. The app obscures its Discovery screen when inactive. Production Sync remains disabled.

## Scan All Metrics

Choose a time window, then tap **Scan All Metrics**. The scan checks public sample
types listed in the installed iOS SDK inventory. Source counts are bounded at
250 per type and source. A displayed value of 250+ is a lower bound. Sleep stage
rows use separate category predicates. Results show source names, counts, units,
query times and whether the latest local scan completed. The scan keeps counts
in memory on the iPhone.

The scan classifies each metric against the HealthKit store visible to this app.
The exported-type inventory cannot establish what the HALO app would export on
another account, device or date range, or what may have been withheld by Apple
Health permissions. The inventory covers public iOS quantity and category
identifiers plus workouts. Clinical records, workout routes, other series and
specialized record APIs are outside this inventory. The
[compatibility matrix](phase-6.7-a-halo-metrics.csv) lists all 192 nondeprecated
public iOS quantity and category identifiers in the installed SDK and adds
workouts, separate sleep-stage rows and the Recovery HRV mapping check.

- `sdk_support` records whether the installed SDK provides a public mapping.
- `AVAILABLE_FROM_HALO` records actual HALO attribution. The four sleep-stage
  rows use the same verified Sleep Analysis identifier.
- `AVAILABLE_FROM_OTHER_SOURCE` records availability from another observed source.
- `NO_SAMPLES_RETURNED` means unavailable in the completed query's source and
  time window. It does not establish whether read access was granted or whether
  HALO exports that type. `QUERY_ERROR` records a query failure.
- `PENDING_DEVICE_SCAN` marks an unverified row. Recovery HRV is recorded as
  `NOT_SUPPORTED_BY_PUBLIC_HEALTHKIT_API` because it has no dedicated mapping.

## Mobile ingestion boundary

Discovery has no backend connection. Synthetic uploads use the existing
authenticated private FastAPI origin and canonical schema. The existing HTTPS
loopback fixture is retained for local synthetic qualification. The collector
holds no RustFS or Cloudflare credentials and does not select an object store.
Native background URLSession uploads remain deferred. The app cannot promise
autonomous upload delivery after termination. The existing synthetic retry
queue and foreground reconciliation remain available.

## Metric inventory

Identifiers and units below describe the collector’s supported public HealthKit mappings. For every row with an identifier, compatibility is any source HealthKit reports for that type and selected time window. Use the compatibility matrix for current on-device availability evidence. An empty result cannot establish whether permission was granted. [Apple HealthKit data types](https://developer.apple.com/documentation/healthkit/data-types) · [Apple HealthKit authorization](https://developer.apple.com/documentation/healthkit/authorizing-access-to-health-data)

### Cardiovascular

- Heart rate — `HKQuantityTypeIdentifierHeartRate`, count/min.
- Resting heart rate — `HKQuantityTypeIdentifierRestingHeartRate`, count/min.
- Walking heart rate average — `HKQuantityTypeIdentifierWalkingHeartRateAverage`, count/min.
- HRV (SDNN) — `HKQuantityTypeIdentifierHeartRateVariabilitySDNN`, ms.
- One-minute heart rate recovery — `HKQuantityTypeIdentifierHeartRateRecoveryOneMinute`, count/min.
- Oxygen saturation — `HKQuantityTypeIdentifierOxygenSaturation`, percent, displayed on a 0–100 scale.
- Recovery HRV — unsupported as a dedicated public HealthKit type in the installed iOS 27.2 SDK. HALO export mapping is inconclusive. SDNN, RMSSD (where available), and one-minute heart rate recovery have separate identifiers. The SDK offers no basis to equate HALO’s Recovery HRV with any of them.

### Sleep and recovery

- Sleep analysis — `HKCategoryTypeIdentifierSleepAnalysis`, individual interval length in min. The Awake, Core, Deep and REM views use `awake`, `asleepCore`, `asleepDeep` and `asleepREM` respectively. Intervals may overlap and are not summed as time asleep.
- Respiratory rate — `HKQuantityTypeIdentifierRespiratoryRate`, count/min.
- Body temperature — `HKQuantityTypeIdentifierBodyTemperature`, °C.
- Sleeping wrist temperature — `HKQuantityTypeIdentifierAppleSleepingWristTemperature`, °C, subject to compatible source export and platform support.

### Activity

- Steps — `HKQuantityTypeIdentifierStepCount`, count.
- Walking and running distance — `HKQuantityTypeIdentifierDistanceWalkingRunning`, m.
- Active energy — `HKQuantityTypeIdentifierActiveEnergyBurned`, kcal.
- Basal energy — `HKQuantityTypeIdentifierBasalEnergyBurned`, kcal.
- Exercise time — `HKQuantityTypeIdentifierAppleExerciseTime`, min.
- Walking speed — `HKQuantityTypeIdentifierWalkingSpeed`, m/s.
- Flights climbed — `HKQuantityTypeIdentifierFlightsClimbed`, count.
- Workouts — `HKWorkoutTypeIdentifier`, workout duration in min.

## Physical qualification

After authorizing the real sample check, use **Discovery → Enter Local Discovery → Connect Apple Health** and grant the desired read types manually. Then use **Find sources** and **Read next page**. Report gate outcomes and available public identifiers only. Leave measurements, sample timestamps, sample counts and screenshots of real records on the iPhone.

## Redacted qualification record

GitHub main was `8353d506f323275de34dd5f474b40b699a6f5bbc`. Its tree matched
the feature branch base `6643fc8cd3b52f91af2fd3b886498ad02a767df8`.
The scoped checkpoint preserves this feature work on its dedicated branch.

- Simulator: 17 XCTest and 2 XCUITest tests passed.
- iPhone 18 Pro Max: 18 hosted XCTest tests passed. The storage check verified
  SQLite and any present journal sidecar protection and backup exclusion, as
  well as complete protection and backup exclusion for the Discovery directory.
- Physical XCUITest was blocked by the unavailable UI test runner development
  provisioning profile. The app and hosted test target were signed and installed.
- Python: 237 passed and 12 opt-in integrations skipped. The isolated backend
  contract and API boundary subset passed all 16 tests. Ruff, mypy and Git diff
  validation passed.
- Canonical synthetic replay and payload checks exercised the existing
  versioned backend contract. This qualification made no requests to RustFS,
  Cloudflare R2 or the Mac Mini.
- A development-only, explicitly requested device scan can produce a temporary
  report with public metric identifiers, classification and aggregate gate
  results. It excludes health values, individual samples, sample counts and
  source names other than the known HALO bundle identity check.
- The operator verified the source `com.halo.HaloDevices` and confirmed heart
  rate, oxygen saturation, awake/core/deep/REM sleep, body temperature, steps and
  HRV (RMSSD) on the physical iPhone. The matrix labels these rows as
  operator-verified.
- The operator verified incremental heart-rate extraction on the physical
  iPhone. A later query added new source-matched records without duplicates,
  retained the earliest observed record, advanced the latest observed record,
  and reached the caught-up state. This report omits sample counts, individual
  timestamps and measured values.

### Acceptance gates

- Operator evidence verifies `HALO_SOURCE_VERIFIED`,
  `PHYSICAL_HEALTHKIT_READ_VERIFIED` and `SOURCE_ATTRIBUTION_VERIFIED`.
  `INCREMENTAL_QUERY_VERIFIED` applies to heart rate. Incremental extraction
  for the other observed types and live deletion handling remain unverified.
  Deletion and replay protection passed with synthetic fixtures.
- The hosted fixture verified `ANCHOR_PERSISTENCE_VERIFIED`,
  `DEDUPLICATION_VERIFIED`, `DELETION_HANDLING_VERIFIED`,
  `LOCAL_STORAGE_SECURITY_VERIFIED` and `NETWORK_ISOLATION_VERIFIED`.
- Contract, source and test evidence support
  `BACKEND_SCHEMA_COMPATIBILITY_VERIFIED`,
  `STORAGE_PROVIDER_INDEPENDENCE_VERIFIED`, `SYNTHETIC_MODE_PRESERVED`
  and `REGRESSION_VERIFIED` within the recorded test coverage.
- **PASS — `HALO_OBSERVED_METRICS_VERIFIED`**. Six HealthKit identifiers were
  verified on the physical iPhone, with four confirmed stages under Sleep Analysis.
- **BLOCKED — `FULL_HEALTHKIT_INVENTORY_COMPLETE`**. The remaining device
  classifications are pending. The earlier `ALL_AVAILABLE_METRICS_DISCOVERED`
  and full-inventory readiness result remain open.
- **PASS — `SCOPED_CHECKPOINT_READY`**. The operator authorized publication
  for the six observed identifiers and incremental heart rate under the
  existing security restrictions. Production Sync remains disabled.
