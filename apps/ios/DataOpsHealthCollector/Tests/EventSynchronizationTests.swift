import XCTest

@testable import DataOpsHealthCollector

final class EventSynchronizationTests: XCTestCase {
  func testOfflineEventPersistsAndReconciliationReplaysSameBatch() async throws {
    let directory = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: false)
    defer { try? FileManager.default.removeItem(at: directory) }
    let url = directory.appendingPathComponent("outbox.sqlite3")
    let transport = TestTransport()
    let source = SyntheticHealthProvider(deviceID: "test-device")
    let initial = try QueueStore(url: url)
    let engine = SyncEngine(
      provider: source, queue: initial, transport: transport,
      keychain: TestCredential(), deviceID: "test-device")

    let staged = await engine.synchronize(.stageSyntheticEvent)
    XCTAssertEqual(staged.queueDepth, 21)
    let before = await transport.attempts
    XCTAssertTrue(before.isEmpty)
    let offline = await engine.synchronize(.reconcile)
    XCTAssertEqual(offline.queueDepth, 21)
    XCTAssertEqual(offline.phase, .failed)
    let originalAnchor = try await initial.anchor(scope: "synthetic-v1")

    // A new engine and connection see the same queue and anchor after restart.
    let reopened = try QueueStore(url: url)
    let restarted = SyncEngine(
      provider: source, queue: reopened, transport: transport,
      keychain: TestCredential(), deviceID: "test-device")
    await transport.setOnline()
    let waiting = await restarted.synchronize(.reconcile)
    XCTAssertEqual(waiting.queueDepth, 21, "Automatic reconciliation respects retry backoff.")
    let recovered = await restarted.synchronize(.manualRetry)
    XCTAssertEqual(recovered.phase, .accepted)
    XCTAssertEqual(recovered.queueDepth, 0)
    let attempts = await transport.attempts
    XCTAssertEqual(attempts.count, 2)
    XCTAssertEqual(attempts.first, attempts.last)
    let anchorAfterRetry = try await reopened.anchor(scope: "synthetic-v1")
    XCTAssertEqual(anchorAfterRetry, originalAnchor, "Retry does not collect or move the anchor.")
  }

  func testMetricAnchorScopesAreIndependentAndPersistAnEmptyPage() async throws {
    let url = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: url) }
    let queue = try QueueStore(url: url)
    let steps = HealthKitProvider.Metric.steps.anchorScope
    let sleep = HealthKitProvider.Metric.sleep.anchorScope
    try await queue.enqueue(nil, anchor: Data([1]), scope: steps)
    try await queue.enqueue(nil, anchor: Data([2]), scope: sleep)
    let stepsAnchor = try await queue.anchor(scope: steps)
    let sleepAnchor = try await queue.anchor(scope: sleep)
    let depth = try await queue.depth()
    XCTAssertEqual(stepsAnchor, Data([1]))
    XCTAssertEqual(sleepAnchor, Data([2]))
    XCTAssertEqual(depth, 0)
  }

  func testSimulatorKeychainPersistsAcrossNewStoreInstances() async throws {
    let service = "dataops.test.\(UUID().uuidString)"
    let first = KeychainStore(service: service)
    try await first.saveCredential("disposable-fixture")
    let second = KeychainStore(service: service)
    let found = try await second.credential()
    try await second.removeCredential()
    XCTAssertEqual(found, "disposable-fixture")
    let deleted = try await first.credential()
    XCTAssertNil(deleted)
  }
}

private struct TestCredential: DeviceCredentialReading {
  func credential() async throws -> String? { "disposable-fixture" }
}

private actor TestTransport: NetworkTransporting {
  var attempts: [String] = []
  private var online = false

  func setOnline() { online = true }

  func submit(batch: CanonicalBatch, credential: String) async throws -> BatchAcknowledgement {
    attempts.append(batch.batchID)
    guard online else { throw URLError(.notConnectedToInternet) }
    return BatchAcknowledgement(
      batchID: batch.batchID, status: "accepted", recordCount: batch.records.count,
      acceptedAt: Date(), correlationID: UUID(), duplicate: false)
  }

  func capabilities(credential: String) async throws -> BackendCapabilities {
    BackendCapabilities(
      schemaVersions: ["1.0"], maxBatchRecords: 250, syntheticOnly: true,
      realHealthkitEnabled: false, operations: ["upsert", "delete"])
  }
}
