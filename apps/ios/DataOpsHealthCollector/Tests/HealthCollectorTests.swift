import XCTest

@testable import DataOpsHealthCollector

final class HealthCollectorTests: XCTestCase {
  private let deviceID = "00000000-0000-4000-8000-000000000001"

  func testBackendOriginAllowsOnlyIsolatedHTTPSOrigins() {
    XCTAssertNotNil(AppConfiguration.backendURL("https://localhost:8443/"))
    XCTAssertNotNil(
      AppConfiguration.backendURL("https://dataops-qualification.example-tailnet.ts.net/"))
    for unsafe in [
      "http://localhost:8443/", "https://example.org", "https://192.168.1.5",
      "https://localhost:0", "https://localhost/path", "https://user@localhost",
      "https://localhost?secret=1", "https://localhost#fragment",
      "https://dataops-qualification.example-tailnet.ts.net.example.org",
      "https://stable.example-tailnet.ts.net",
    ] {
      XCTAssertNil(AppConfiguration.backendURL(unsafe), unsafe)
    }
  }

  func testCrossLanguageCanonicalFixtureChecksum() throws {
    let date = ISO8601DateFormatter().date(from: "2026-12-02T12:00:00Z")!
    let record = CanonicalRecord.quantity(
      id: "synthetic-sample-001", deviceID: deviceID, metric: "heart_rate", value: 72,
      unit: "count/min", at: date)
    let batch = CanonicalBatch(
      schemaVersion: "1.0", batchID: "fixture-batch-001", deviceID: deviceID,
      dataset: "personal_health", synthetic: true, createdAt: date, records: [record])

    XCTAssertEqual(
      try batch.checksum(), "8eaa4fd7d558a83b3001d7d2d3488503ee4131704d24934e1ec072a45bca8d4c")
  }

  func testSyntheticProviderIsDeterministicAndAnchored() async throws {
    let provider = SyntheticHealthProvider(deviceID: deviceID)
    let first = try await provider.collect(after: nil)
    let replay = try await SyntheticHealthProvider(deviceID: deviceID).collect(after: nil)
    let next = try await provider.collect(after: first.anchor)

    XCTAssertEqual(first.records, replay.records)
    XCTAssertEqual(first.records.count, 21)
    XCTAssertTrue(first.records.allSatisfy { $0.schemaVersion == "1.1" })
    XCTAssertEqual(
      Set(first.records.compactMap(\.metricType)),
      [
        "heart_rate", "oxygen_saturation", "sleep", "body_temperature", "steps", "hrv_rmssd",
        "heart_rate_variability", "resting_heart_rate", "active_energy", "workout",
      ])
    XCTAssertEqual(Set(first.records.compactMap(\.stage)), ["awake", "core", "deep", "rem"])
    XCTAssertNotEqual(first.records.first?.recordID, next.records.first?.recordID)
    XCTAssertEqual(next.records.first?.operation, .delete)
    XCTAssertEqual(next.records.first?.deletedRecordID, first.records.first?.recordID)
    let batch = CanonicalBatch(
      schemaVersion: "1.1", batchID: "fixture-halo-v11",
      deviceID: deviceID, dataset: "personal_health", synthetic: true,
      createdAt: Date(timeIntervalSince1970: 1_796_212_800), records: first.records)
    XCTAssertEqual(
      try batch.checksum(),
      "5bb85dff96f76d11463301ef2204c3d95c138bd714653b10f408d50fa5d3628d")
  }

  func testQueuePersistsAnchorAtomicallyAndRecoversInFlight() async throws {
    let url = FileManager.default.temporaryDirectory.appendingPathComponent(
      "health-queue-\(UUID().uuidString).sqlite3")
    defer { try? FileManager.default.removeItem(at: url) }
    let queue = try QueueStore(url: url, capacity: 100)
    let provider = SyntheticHealthProvider(deviceID: deviceID)
    let result = try await provider.collect(after: nil)
    let batch = CanonicalBatch(
      schemaVersion: "1.1", batchID: "queue-test", deviceID: deviceID, dataset: "personal_health",
      synthetic: true, createdAt: Date(timeIntervalSince1970: 1_796_212_800),
      records: result.records)

    try await queue.enqueue(batch, anchor: result.anchor, scope: "test")
    let depth = try await queue.depth()
    let storedAnchor = try await queue.anchor(scope: "test")
    XCTAssertEqual(depth, 21)
    XCTAssertEqual(storedAnchor, result.anchor)
    try await queue.markInFlight("queue-test")
    try await queue.recoverInterrupted()
    let recovered = try await queue.nextBatch()
    XCTAssertEqual(recovered?.state, .retryScheduled)
  }

  func testQueueCapacityPausesCollectionWithoutAdvancingAnchor() async throws {
    let url = FileManager.default.temporaryDirectory.appendingPathComponent(
      "health-capacity-\(UUID().uuidString).sqlite3")
    defer { try? FileManager.default.removeItem(at: url) }
    let queue = try QueueStore(url: url, capacity: 1)
    let result = try await SyntheticHealthProvider(deviceID: deviceID).collect(after: nil)
    let batch = CanonicalBatch(
      schemaVersion: "1.1", batchID: "too-large", deviceID: deviceID, dataset: "personal_health",
      synthetic: true, createdAt: Date(), records: result.records)

    do {
      try await queue.enqueue(batch, anchor: result.anchor, scope: "test")
      XCTFail("Expected capacity error")
    } catch QueueError.capacity {}
    let anchor = try await queue.anchor(scope: "test")
    XCTAssertNil(anchor)
  }

  func testRealHealthKitAdapterRemainsFailClosed() async {
    do {
      _ = try await HealthKitProvider().collect(after: nil)
      XCTFail("Real HealthKit must be disabled")
    } catch HealthKitProviderError.featureDisabled {} catch {
      XCTFail("Unexpected error: \(error)")
    }
  }
}
