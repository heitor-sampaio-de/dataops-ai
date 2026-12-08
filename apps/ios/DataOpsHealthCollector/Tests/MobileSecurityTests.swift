import Foundation
import Security
import XCTest

@testable import DataOpsHealthCollector

final class MobileSecurityTests: XCTestCase {
  func testKeychainProtectionRotationAndExpiredCredential() async throws {
    let service = "dataops.security-test.\(UUID())"
    let keychain = KeychainStore(service: service)
    let first = "synthetic-credential-fixture"
    try await keychain.saveCredential(first, expiresAt: Date().addingTimeInterval(3600))
    var attributes: CFTypeRef?
    let query: [String: Any] = [
      kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: service,
      kSecAttrAccount as String: "device-credential", kSecReturnAttributes as String: true,
    ]
    XCTAssertEqual(SecItemCopyMatching(query as CFDictionary, &attributes), errSecSuccess)
    let item = try XCTUnwrap(attributes as? [String: Any])
    XCTAssertEqual(
      item[kSecAttrAccessible as String] as? String,
      kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly as String)
    XCTAssertFalse(item[kSecAttrSynchronizable as String] as? Bool ?? false)
    do {
      try await keychain.saveCredential("expired-fixture", expiresAt: .distantPast)
      XCTFail("An expired replacement must be rejected")
    } catch KeychainError.write {}
    let unchanged = try await KeychainStore(service: service).credential()
    XCTAssertEqual(unchanged, first)
    try await keychain.saveCredential("rotated-fixture")
    let rotated = try await KeychainStore(service: service).credential()
    XCTAssertEqual(rotated, "rotated-fixture")
    let expired = try JSONSerialization.data(withJSONObject: [
      "token": "expired-test-fixture", "expiresAt": Date.distantPast.timeIntervalSinceReferenceDate,
    ])
    let identity = query.filter { $0.key != kSecReturnAttributes as String }
    XCTAssertEqual(
      SecItemUpdate(
        identity as CFDictionary,
        [kSecValueData as String: expired] as CFDictionary), errSecSuccess)
    let unavailable = try await KeychainStore(service: service).credential()
    XCTAssertNil(unavailable)
    try await keychain.removeCredential()
    XCTAssertEqual(SecItemCopyMatching(query as CFDictionary, nil), errSecItemNotFound)
  }

  func testObserverNotificationCompletesOnlyAfterDurableSyntheticStaging() async throws {
    let scratch = try StagingFixture()
    defer { try? FileManager.default.removeItem(at: scratch.directory) }
    let queue = try QueueStore(url: scratch.url)
    let transport = ScreeningTransport()
    let engine = scratch.engine(queue: queue, transport: transport)
    let staged = expectation(description: "Observer completion")
    HealthKitProvider.deliverObserverEvent(failed: false) {
      _ = await engine.synchronize(.stageSyntheticEvent)
    } completion: {
      staged.fulfill()
    }
    await fulfillment(of: [staged], timeout: 5)
    let reopened = try QueueStore(url: scratch.url)
    let anchor = try await reopened.anchor(scope: "synthetic-v1")
    XCTAssertNotNil(anchor)
    let pending = try await reopened.depth()
    XCTAssertEqual(pending, 21)
    let before = await transport.attempts
    XCTAssertTrue(before.isEmpty)
    let rejected = expectation(description: "Failed observer completion")
    HealthKitProvider.deliverObserverEvent(failed: true) {
      XCTFail("Failed notifications must not query")
    } completion: {
      rejected.fulfill()
    }
    await fulfillment(of: [rejected], timeout: 5)
    let sent = await engine.synchronize(.reconcile)
    XCTAssertEqual(sent.phase, .accepted)
    let unchanged = try await reopened.anchor(scope: "synthetic-v1")
    XCTAssertEqual(unchanged, anchor)
  }

  func testAuthenticationAndTLSHoldsPreserveQueueAndPreventAutomaticRetry() async throws {
    let scratch = try StagingFixture()
    defer { try? FileManager.default.removeItem(at: scratch.directory) }
    let queue = try QueueStore(url: scratch.url)
    let transport = ScreeningTransport()
    let engine = scratch.engine(queue: queue, transport: transport)
    await transport.fail(.status(401))
    let unauthorized = await engine.synchronize(.syntheticEvent)
    XCTAssertEqual(unauthorized.phase, .waitingForEnrollment)
    let stored = try await queue.anchor(scope: "synthetic-v1")
    let reopened = try QueueStore(url: scratch.url)
    let restarted = scratch.engine(queue: reopened, transport: transport)
    let stillBlocked = await restarted.synchronize(.manualRetry)
    XCTAssertEqual(stillBlocked.phase, .waitingForEnrollment)
    let denied = await transport.attempts
    XCTAssertEqual(denied.count, 1)
    try await reopened.resumeAuthenticatedQueue()
    await transport.failTLS()
    _ = await restarted.synchronize(.reconcile)
    let paused = await restarted.synchronize(.reconcile)
    XCTAssertEqual(paused.phase, .failed)
    let retained = await transport.attempts
    XCTAssertEqual(retained.count, 2)
    XCTAssertEqual(retained.first, retained.last)
    await transport.fail(nil)
    let recovered = await restarted.synchronize(.manualRetry)
    XCTAssertEqual(recovered.phase, .accepted)
    let attempts = await transport.attempts
    XCTAssertEqual(attempts.count, 3)
    XCTAssertEqual(attempts.first, attempts.last)
    let after = try await reopened.anchor(scope: "synthetic-v1")
    XCTAssertEqual(stored, after)
    try await reopened.removeAll()
    let cleared = try QueueStore(url: scratch.url)
    let recent = try await cleared.recent()
    let cursor = try await cleared.anchor(scope: "synthetic-v1")
    XCTAssertTrue(recent.isEmpty)
    XCTAssertNil(cursor)
  }

  func testServerBackoffCannotBeBypassedByManualRetry() async throws {
    let scratch = try StagingFixture()
    defer { try? FileManager.default.removeItem(at: scratch.directory) }
    let queue = try QueueStore(url: scratch.url)
    let transport = ScreeningTransport()
    let engine = scratch.engine(queue: queue, transport: transport)
    let until = Date().addingTimeInterval(600)
    await transport.fail(.retryAfter(until))
    _ = await engine.synchronize(.syntheticEvent)
    _ = await engine.synchronize(.manualRetry)
    let attempts = await transport.attempts
    XCTAssertEqual(attempts.count, 1)
    let held = try await queue.nextBatch(now: until.addingTimeInterval(-1))
    let ready = try await queue.nextBatch(now: until.addingTimeInterval(1))
    XCTAssertNil(held)
    XCTAssertEqual(ready?.state, .serverBackoff)
  }

  func testUnauthorizedOriginAndCrossDeviceReplacementAreRejectedBeforeNetwork() async throws {
    let unauthorized = HealthAPIClient(baseURL: URL(string: "https://example.invalid/")!)
    do {
      _ = try await unauthorized.capabilities(credential: "synthetic-credential")
      XCTFail("Unauthorized origin was not blocked")
    } catch APIError.invalidResponse {}
    let device = "00000000-0000-4000-8000-000000000001"
    let candidate = "dhc_\(device)_\(String(repeating: "a", count: 32))"
    XCTAssertTrue(HealthAPIClient.matchesCredential(candidate, deviceID: device))
    XCTAssertFalse(
      HealthAPIClient.matchesCredential(
        candidate,
        deviceID: "00000000-0000-4000-8000-000000000002"))
    XCTAssertFalse(HealthAPIClient.matchesCredential(candidate + "\r\n", deviceID: device))
    let target = URL(string: "https://localhost:8443")!
    let destination = URLRequest(url: URL(string: "https://example.invalid/")!)
    let response = try XCTUnwrap(
      HTTPURLResponse(
        url: target, statusCode: 307,
        httpVersion: nil, headerFields: ["Location": destination.url!.absoluteString]))
    let redirect = expectation(description: "Redirect refused")
    NoRedirects().urlSession(
      .shared, task: URLSession.shared.dataTask(with: target),
      willPerformHTTPRedirection: response, newRequest: destination
    ) { request in
      XCTAssertNil(request)
      redirect.fulfill()
    }
    await fulfillment(of: [redirect], timeout: 2)
  }
}

private struct StagingFixture {
  let directory: URL
  let url: URL

  init() throws {
    directory = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: false)
    url = directory.appendingPathComponent("synthetic.sqlite3")
  }

  func engine(queue: QueueStore, transport: ScreeningTransport) -> SyncEngine {
    SyncEngine(
      provider: SyntheticHealthProvider(deviceID: "fixture-device"), queue: queue,
      transport: transport, keychain: FixtureCredential(), deviceID: "fixture-device")
  }
}

private struct FixtureCredential: DeviceCredentialReading {
  func credential() async throws -> String? { "synthetic-test-credential" }
}

private actor ScreeningTransport: NetworkTransporting {
  var attempts: [CanonicalBatch] = []
  private var failure: (any Error)?

  func fail(_ error: APIError?) { failure = error }
  func failTLS() { failure = URLError(.serverCertificateUntrusted) }

  func submit(batch: CanonicalBatch, credential: String) async throws -> BatchAcknowledgement {
    attempts.append(batch)
    if let failure { throw failure }
    return BatchAcknowledgement(
      batchID: batch.batchID, status: "accepted",
      recordCount: batch.records.count, acceptedAt: Date(), correlationID: UUID(), duplicate: true)
  }

  func capabilities(credential: String) async throws -> BackendCapabilities {
    BackendCapabilities(
      schemaVersions: ["1.0", "1.1"], maxBatchRecords: 250,
      syntheticOnly: true, realHealthkitEnabled: false, operations: ["upsert", "delete"])
  }
}
