# Phase 6.7-B.1 mobile integration

This branch integrates the qualified backend checkpoint
`96bb81c2bda54cc870bbf9186d9ea2c572ca2874` with the accepted, local-only HALO
Discovery checkpoint `d6db0a35b57ad348dcac9b17981cb9632f49f390`. The scope is
synthetic synchronization and mobile/backend contract compatibility.

## Wire contract and recovery

New synthetic collection events generate schema 1.1 records for heart rate,
oxygen saturation, sleep (Awake, Core, Deep and REM), body temperature, steps
and HRV RMSSD. Existing synthetic SDNN, resting heart rate, active energy and
workout examples remain available. Steps and sleep use positive-duration
intervals. RMSSD has its own canonical identifier and is distinct from SDNN.
The local Discovery view normalizes RMSSD in milliseconds when the operating
system supports the public type.

The existing synthetic collection cursor continues across the upgrade.
Queued schema 1.0 records keep their payload, batch identifier and checksum.
Retry scans the durable queue and does not generate more samples or advance
the cursor. The Swift-generated synthetic event and Python contract verify
the same canonical checksum. The device API advertises both versions and
acknowledges repeated 1.1 batches with the original receipt.

Real HealthKit samples remain in the separate protected on-device Discovery
store. Persistence and replay tests exercise source-scoped anchors with
synthetic records. Prior physical HealthKit evidence remains in the Phase
6.7-A checkpoint. The app blocks networking in Discovery and Production
modes. The transport and backend accept synthetic records only.

## Qualification boundaries

The authenticated FastAPI contract test uses an isolated loopback PostgreSQL
database and bypasses the external storage preflight for that fixture. The
physical XCTest uses synthetic transport fixtures to simulate connectivity
loss and replay. The qualified backend checkpoint remains the evidence for
object-store publication and downstream analytics. This mobile integration
does not repeat that infrastructure exercise or the Phase 6.7-A device
discovery exercise.

Physical UI automation still requires a separately provisioned test runner.
Phase 6.7-B.2 and production deployment are outside this integration.

## Regression results

- Fresh iPhone simulator: 18 XCTest and 2 XCUITest tests passed.
- Physical iPhone 18 Pro Max: 19 hosted XCTest tests passed, including
  protected storage, network isolation and offline replay.
- Python with disposable PostgreSQL: 313 passed, 4 skipped. The skips require
  prepared live Airflow or Playground/Ollama fixtures. Ruff, mypy and Git diff
  validation passed.
