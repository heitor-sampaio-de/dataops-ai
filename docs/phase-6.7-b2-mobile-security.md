# Phase 6.7-B.2 mobile security qualification

Baseline: `9a5a456f500de9572b71c38b182ee7e77b983560`. Qualification used synthetic data on the MacBook, simulator, and iPhone. It did not use the live backend or object storage. Schema 1.0 queued batches retain their original wire representation, and new synthetic events use 1.1.

## Acceptance gates

- **PASS — `KEYCHAIN_SECURITY_VERIFIED`**. Physical XCTest read the device-only, non-synchronizable Keychain policy. Replacement updates the entry atomically. Expiration is stored with the credential, expired credentials are withheld, and legacy entries remain readable until they are rejected or replaced.
- **PASS — `LOCAL_STORAGE_SECURITY_VERIFIED`, `BACKUP_EXCLUSION_VERIFIED`**. Physical XCTest checked database and present journal sidecar protection and backup exclusion. The synthetic queue uses protection after first unlock. The separate Discovery store uses complete file protection. Queue and cursor updates remain atomic, including capacity failures. Clearing the synthetic queue deletes its rows and anchors and truncates the WAL. Acknowledged rows are pruned on reconciliation after seven days or above 100 retained batches. Pending and held records remain subject to the queue cap.
- **PASS — `DEVICE_AUTHENTICATION_VERIFIED`, `CREDENTIAL_ROTATION_VERIFIED`, `DEVICE_REVOCATION_VERIFIED`**. Loopback FastAPI and disposable PostgreSQL verified single-use enrollment, credential scope and expiry, operator rotation, rejection of replaced and revoked credentials, and acceptance of a queued batch after rotation. The mobile replacement action requires a credential for the same device and a successful capability check at the saved origin before storing it. An authentication rejection pauses all uploads across restart. Revocation is performed by the operator on the backend.
- **PASS — `TLS_ENFORCEMENT_VERIFIED`**. The app uses system trust, an HTTPS origin allowlist, and a redirect-refusing session. App tests verified origin rejection and the redirect delegate. A live MacBook Foundation test verified trusted-name success, untrusted-root rejection, hostname mismatch rejection and HTTP 307 refusal. The fixture listened only on IPv4 loopback and used a temporary root in its own test session. System trust settings remained unchanged.
- **PASS — `EVENT_DRIVEN_SYNC_VERIFIED`, `OFFLINE_RECOVERY_VERIFIED`**. Synthetic observer fixtures exercised the callback and durable event stage before completion. Restart tests verified scoped anchors, replay with the original payload and identifier, and recovery after simulated loss of connectivity. Manual and automatic controls were exercised in the simulator. TLS and unexpected protocol failures preserve the queue and block automatic retry. Transient failures use jittered backoff. Server-requested delays persist across restart and apply to manual retry.
- **PASS — `PRIVACY_CONTROLS_VERIFIED`, `REAL_DATA_ISOLATION_VERIFIED`**. Tests cover local deletion and the Discovery network gate. Mobile failure logs use a fixed set of event categories. API regression inspected captured logs for synthetic credentials and payloads. Production synchronization stays disabled. Any future real collection and transmission require explicit, separate opt-ins. Local read-only Discovery consent does not authorize upload.
- **PASS — `REGRESSION_VERIFIED`, `READY_FOR_SCOPED_CHECKPOINT`**. Scope is synthetic mobile security and isolated device API qualification.

## iOS scheduling and remaining limits

The observer callback and background reconciliation guards were exercised without writing to or querying the live HealthKit store. The foreground event, network recovery, manual retry and discretionary background refresh all use the durable queue. The background refresh request sets an earliest start of 15 minutes. iOS decides whether and when to launch the task, and may expire it. Native background uploads remain deferred. No real-time delivery, lock-state wake timing, or delivery following force quit was established. [Apple background task timing](https://developer.apple.com/documentation/backgroundtasks/bgtaskrequest/earliestbegindate) · [Apple HealthKit observer queries](https://developer.apple.com/documentation/healthkit/executing-observer-queries)

Physical XCTest used synthetic transport fixtures. TLS handshakes were qualified on the MacBook loopback listener, not over a physical iPhone connection to a production endpoint. Physical UI automation remains limited by runner provisioning. Phase 6.7-B.3 remains outside the scope.

## Regression totals

- Simulator: 23 XCTest and 2 XCUITest tests passed.
- Physical iPhone: 24 hosted XCTest tests passed.
- Python: 314 passed with disposable PostgreSQL. Four live Airflow or
  Playground/Ollama opt-in tests were skipped.
- Ruff, mypy, Git diff validation, and the staged sensitive-content review passed.
