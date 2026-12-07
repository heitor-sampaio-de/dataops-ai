import Foundation
import HealthKit
import XCTest

@testable import DataOpsHealthCollector

final class DiscoveryTests: XCTestCase {
  func testAuthorizationAsksToReadOnlyAndUsesCompletionBoolean() async throws {
    try await LocalDiscoveryProvider.requestReadAccess { share, read, completion in
      XCTAssertTrue(share.isEmpty)
      XCTAssertEqual(read, Set(DiscoveryMetric.inventory.compactMap { $0.sampleType }))
      XCTAssertFalse(read.isEmpty)
      DispatchQueue.global().async { completion(true, nil) }
    }
    do {
      try await LocalDiscoveryProvider.requestReadAccess { _, _, completion in
        completion(false, nil)
      }
      XCTFail("A failed request must not enable discovery")
    } catch DiscoveryError.authorizationRequestFailed {}
    do {
      try await LocalDiscoveryProvider.requestReadAccess { _, _, completion in
        completion(false, DiscoveryError.unavailable)
      }
      XCTFail("A callback error must reach the caller")
    } catch DiscoveryError.unavailable {}
  }

  @MainActor
  func testAuthorizationCompletesAfterViewBecomesInactiveAndRestoresOnRestart() async throws {
    let suite = "DiscoveryAuthorization.\(UUID())"
    let preferences = try XCTUnwrap(UserDefaults(suiteName: suite))
    defer { preferences.removePersistentDomain(forName: suite) }
    let authorization = DiscoveryAuthorization(preferences: preferences)
    XCTAssertEqual(authorization.phase, .needsRequest)
    let sheetClosed = AsyncStream<Void>.makeStream()
    let request = try XCTUnwrap(
      authorization.request {
        for await _ in sheetClosed.stream {}
      })
    XCTAssertEqual(authorization.phase, .requesting)
    XCTAssertFalse(authorization.allowsQueries)
    XCTAssertNil(authorization.request { XCTFail("Request is already in flight") })
    // The permission sheet can move the app out of the active scene before its callback.
    // The observable authorization object remains alive while the form is obscured.
    sheetClosed.continuation.finish()
    await request.value
    XCTAssertEqual(authorization.phase, .completed)
    XCTAssertTrue(authorization.allowsQueries)

    let relaunchedPreferences = try XCTUnwrap(UserDefaults(suiteName: suite))
    let relaunched = DiscoveryAuthorization(preferences: relaunchedPreferences)
    XCTAssertTrue(relaunched.allowsQueries)
    let failure = try XCTUnwrap(relaunched.request { throw DiscoveryError.unavailable })
    await failure.value
    XCTAssertEqual(relaunched.phase, .failed)
    XCTAssertFalse(relaunched.allowsQueries)
    XCTAssertFalse(DiscoveryAuthorization(preferences: relaunchedPreferences).allowsQueries)
    let retry = try XCTUnwrap(relaunched.request {})
    await retry.value
    XCTAssertTrue(relaunched.allowsQueries)
  }

  func testAllObservedSourcesAreAvailableBeforeHaloFiltering() {
    let observed = [DiscoverySource.haloBundleID, "com.example.watch", "com.example.HALO"]
    XCTAssertEqual(visibleDiscoverySources(observed, haloOnly: false) { $0 }, observed)
    XCTAssertEqual(
      visibleDiscoverySources(observed, haloOnly: true) { $0 }, [DiscoverySource.haloBundleID])
    XCTAssertTrue(visibleDiscoverySources([], haloOnly: true) { (name: String) in name }.isEmpty)
  }

  func testInventoryClassificationUsesMatchingSamplesAndPreservesErrors() throws {
    let inventory = DiscoveryMetric.inventory
    let metric = try XCTUnwrap(inventory.first { $0.quantity == .heartRate })
    XCTAssertEqual(Set(inventory.map(\.id)).count, inventory.count)
    XCTAssertTrue(inventory.contains { $0.quantity == .vo2Max })
    XCTAssertTrue(inventory.contains { $0.id == "deep" && $0.sampleType != nil })
    func status(_ sources: [DiscoveryScanRow.Source], failed: Bool = false) -> DiscoveryStatus {
      DiscoveryScanRow(metric: metric, sources: sources, failed: failed, duration: .zero).status
    }
    let other = DiscoveryScanRow.Source(id: "com.example.halo", name: "HALO", count: 1)
    XCTAssertEqual(status([]), .empty)
    XCTAssertEqual(status([], failed: true), .error)
    XCTAssertEqual(status([other]), .other)
    XCTAssertEqual(
      status([other, .init(id: DiscoverySource.haloBundleID, name: "Halo", count: 0)]), .other)
    XCTAssertEqual(
      status([other, .init(id: DiscoverySource.haloBundleID, name: "Halo", count: nil)]), .error)
    XCTAssertEqual(status([.init(id: DiscoverySource.haloBundleID, name: "Halo", count: 1)]), .halo)
  }

  func testObservedSourceNamesOnlySuggestHaloCandidates() {
    XCTAssertTrue(DiscoverySource.matchesHaloName("HALO Health"))
    XCTAssertTrue(DiscoverySource.matchesHaloName("Halo-Band"))
    XCTAssertFalse(DiscoverySource.matchesHaloName("Apple Watch"))
    XCTAssertFalse(DiscoverySource.matchesHaloName("iPhone"))
    XCTAssertFalse(DiscoverySource.matchesHaloName("Other app for Halo"))
  }

  func testPublicMetricMappingAndUnits() throws {
    let metrics = DiscoveryMetric.catalog
    let oxygen = try XCTUnwrap(metrics.first { $0.quantity == .oxygenSaturation })
    let calculationDate = Date(timeIntervalSince1970: 100)
    let measurement = HKQuantitySample(
      type: try XCTUnwrap(oxygen.sampleType as? HKQuantityType),
      quantity: HKQuantity(unit: .percent(), doubleValue: 0.97),
      start: calculationDate, end: calculationDate)
    XCTAssertEqual(try XCTUnwrap(oxygen.value(measurement)), 97, accuracy: 0.001)
    let sdnn = try XCTUnwrap(metrics.first { $0.quantity == .heartRateVariabilitySDNN })
    XCTAssertEqual(sdnn.unitLabel, "ms")
    XCTAssertNotNil(metrics.first { $0.quantity == .heartRateRecoveryOneMinute }?.sampleType)
    XCTAssertNil(metrics.first { $0.id == "recovery-hrv" }?.sampleType)
    let core = try XCTUnwrap(metrics.first { $0.id == "core" })
    let category = try XCTUnwrap(core.sampleType as? HKCategoryType)
    func sleep(_ stage: HKCategoryValueSleepAnalysis) -> HKCategorySample {
      HKCategorySample(
        type: category, value: stage.rawValue, start: calculationDate,
        end: calculationDate.addingTimeInterval(120))
    }
    XCTAssertEqual(core.value(sleep(.asleepCore)), 2)
    XCTAssertNil(core.value(sleep(.asleepREM)))
  }

  func testScopedAnchorsDeduplicationDeletionAndEmptyPage() throws {
    let folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
    defer { try? FileManager.default.removeItem(at: folder) }
    let file = folder.appendingPathComponent("discovery.plist")
    var ledger = try DiscoveryLedger(file: file)
    let sample = DiscoverySample(
      id: UUID(), time: Date(timeIntervalSince1970: 100), value: 6,
      revision: "fixture")
    var scope = DiscoveryScope(lowerBound: sample.time)
    let first = DiscoveryPage(
      samples: [sample, sample], deleted: [], anchor: Data([1]), mayHaveMore: true)
    try scope.apply(first, limit: 4)
    try ledger.save(scope, key: "metric|sourceA|day")
    try ledger.save(DiscoveryScope(), key: "metric|sourceB|day")
    ledger = try DiscoveryLedger(file: file)
    scope = try XCTUnwrap(ledger.scopes["metric|sourceA|day"])
    XCTAssertNil(ledger.scopes["metric|sourceB|day"]?.anchor)
    XCTAssertEqual(scope.anchor, Data([1]))
    XCTAssertEqual(scope.duplicateCount, 1)
    XCTAssertEqual(scope.samples(since: sample.time).count, 1)
    XCTAssertTrue(scope.samples(since: sample.time.addingTimeInterval(1)).isEmpty)

    XCTAssertThrowsError(
      try scope.apply(
        DiscoveryPage(
          samples: [sample], deleted: [],
          anchor: Data([2]), mayHaveMore: true), limit: 0))
    XCTAssertEqual(scope.anchor, Data([1]))
    try scope.apply(
      DiscoveryPage(
        samples: [], deleted: [sample.id], anchor: Data([3]),
        mayHaveMore: false), limit: 4)
    try scope.apply(
      DiscoveryPage(
        samples: [], deleted: [], anchor: Data([4]),
        mayHaveMore: false), limit: 4)
    try ledger.save(scope, key: "metric|sourceA|day")
    var saved = try XCTUnwrap(DiscoveryLedger(file: file).scopes["metric|sourceA|day"])
    XCTAssertEqual(saved.anchor, Data([4]))
    XCTAssertEqual(saved.removedCount, 1)
    XCTAssertTrue(saved.rows.isEmpty)
    XCTAssertFalse(saved.mayHaveMore)
    XCTAssertEqual(saved.tombstones, [sample.id])
    try saved.apply(
      DiscoveryPage(samples: [sample], deleted: [], anchor: Data([5]), mayHaveMore: false),
      limit: 4)
    XCTAssertTrue(saved.rows.isEmpty)
    try ledger.clear()
    XCTAssertTrue(try DiscoveryLedger(file: file).scopes.isEmpty)
  }

  #if !targetEnvironment(simulator)
    func testDeviceSQLiteFileProtectionAndBackupExclusion() throws {
      let manager = FileManager.default
      let support = try manager.url(
        for: .applicationSupportDirectory, in: .userDomainMask,
        appropriateFor: nil, create: false)
      let sqliteFolder = support.appendingPathComponent("DataOpsHealthCollector")
      let sqlite = sqliteFolder.appendingPathComponent("health-queue.sqlite3")
      let queue = try QueueStore()
      try withExtendedLifetime(queue) {
        XCTAssertEqual(
          try sqliteFolder.resourceValues(forKeys: [.isExcludedFromBackupKey]).isExcludedFromBackup,
          true)
        for filename in [
          "health-queue.sqlite3", "health-queue.sqlite3-wal", "health-queue.sqlite3-shm",
        ] {
          let path = sqliteFolder.appendingPathComponent(filename).path
          if manager.fileExists(atPath: path) {
            let attributes = try? manager.attributesOfItem(atPath: path)
            XCTAssertEqual(
              attributes?[.protectionKey] as? FileProtectionType,
              .completeUntilFirstUserAuthentication)
          }
        }
        XCTAssertTrue(manager.fileExists(atPath: sqlite.path))
      }
      let ledger = try DiscoveryLedger.open()
      let directory = ledger.file.deletingLastPathComponent()
      XCTAssertEqual(
        try directory.resourceValues(forKeys: [.isExcludedFromBackupKey]).isExcludedFromBackup, true
      )
      let attributes = try manager.attributesOfItem(atPath: directory.path)
      XCTAssertEqual(attributes[.protectionKey] as? FileProtectionType, .complete)
    }
  #endif

  @MainActor
  func testDiscoveryCancelsTransportAndBlocksNewRequestsAndBackgroundJob() async throws {
    let config = URLSessionConfiguration.ephemeral
    config.protocolClasses = [HeldDiscoveryTransport.self]
    let session = URLSession(configuration: config)
    defer { session.invalidateAndCancel() }
    let request = URLRequest(url: try XCTUnwrap(URL(string: "https://fixture.invalid/discovery")))
    let transport = CollectorNetwork(mode: .synthetic)
    let outgoing = Task { try await transport.send(request, using: session) }
    for _ in 0..<100 where !HeldDiscoveryTransport.started.hasValue {
      try await Task.sleep(for: .milliseconds(20))
    }
    XCTAssertTrue(HeldDiscoveryTransport.started.hasValue)
    await transport.changeMode(.discovery)
    if case .success = await outgoing.result { XCTFail("Active request should be cancelled") }
    for _ in 0..<100 where !HeldDiscoveryTransport.stopped.hasValue {
      try await Task.sleep(for: .milliseconds(20))
    }
    XCTAssertTrue(HeldDiscoveryTransport.stopped.hasValue)
    for mode in [CollectorMode.discovery, .production] {
      await transport.changeMode(mode)
      do {
        _ = try await transport.send(request, using: session)
        XCTFail("Expected transport to be blocked")
      } catch APIError.networkBlocked {
      } catch { XCTFail("Request reached the transport") }
    }
    let model = AppModel()
    let original = model.mode
    await model.selectMode(.discovery)
    let worked = await model.runBackgroundSync()
    XCTAssertFalse(worked)
    await model.selectMode(original)
  }
}

private final class TransportFlag: @unchecked Sendable {
  private let lock = NSLock()
  private var value = false
  var hasValue: Bool { lock.withLock { value } }
  func set() { lock.withLock { value = true } }
}

private final class HeldDiscoveryTransport: URLProtocol, @unchecked Sendable {
  static let started = TransportFlag()
  static let stopped = TransportFlag()
  override class func canInit(with request: URLRequest) -> Bool { true }
  override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
  override func startLoading() { Self.started.set() }
  override func stopLoading() { Self.stopped.set() }
}
