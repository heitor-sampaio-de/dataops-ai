import Foundation

enum SyncPhase: String, Sendable {
  case idle, collecting, queued, uploading, accepted, waitingForEnrollment, failed
}

struct SyncSnapshot: Sendable {
  var phase: SyncPhase = .idle
  var queueDepth = 0
  var lastCollection: Date?
  var lastUpload: Date?
  var lastError: String?
  var lastCorrelationID: UUID?
}

enum SyncTrigger: Sendable {
  case manual, manualRetry, reconcile, syntheticEvent, stageSyntheticEvent

  var collects: Bool {
    self == .manual || self == .syntheticEvent || self == .stageSyntheticEvent
  }
}

actor SyncEngine {
  private let provider: any HealthDataProviding
  private let queue: QueueStore
  private let transport: any NetworkTransporting
  private let keychain: any DeviceCredentialReading
  private let deviceID: String
  private var running = false
  private var snapshot = SyncSnapshot()

  init(
    provider: any HealthDataProviding, queue: QueueStore, transport: any NetworkTransporting,
    keychain: any DeviceCredentialReading, deviceID: String
  ) {
    self.provider = provider
    self.queue = queue
    self.transport = transport
    self.keychain = keychain
    self.deviceID = deviceID
  }

  func current() async -> SyncSnapshot {
    snapshot.queueDepth = (try? await queue.depth()) ?? 0
    return snapshot
  }

  func synchronize(_ trigger: SyncTrigger = .manual) async -> SyncSnapshot {
    guard !running else { return await current() }
    running = true
    defer { running = false }
    do {
      try await queue.recoverInterrupted()
      try await queue.pruneAcknowledged()
      snapshot.phase = .collecting
      snapshot.lastError = nil
      if trigger == .manualRetry {
        try await queue.retryPending()
      }
      if trigger.collects {
        let anchor = try await queue.anchor(scope: "synthetic-v1")
        let collection = try await provider.collect(after: anchor)
        let batch = CanonicalBatch(
          schemaVersion: AppConfiguration.schemaVersion, batchID: UUID().uuidString.lowercased(),
          deviceID: deviceID,
          dataset: "personal_health", synthetic: true, createdAt: Date(),
          records: collection.records)
        do {
          try await queue.enqueue(batch, anchor: collection.anchor, scope: "synthetic-v1")
          snapshot.lastCollection = Date()
        } catch QueueError.capacity {
          snapshot.lastError = QueueError.capacity.localizedDescription
        }
      }
      snapshot.phase = .queued
      if trigger == .stageSyntheticEvent { return await current() }
      if try await queue.hasHold(.authenticationRequired) {
        snapshot.phase = .waitingForEnrollment
        snapshot.lastError =
          "The backend rejected this credential. Replace it to resume synchronization."
        return await current()
      }
      if try await queue.hasHold(.securityHold) {
        snapshot.phase = .failed
        snapshot.lastError =
          "A security check blocked uploads. Verify the endpoint before retrying manually."
        return await current()
      }
      guard let credential = try await keychain.credential() else {
        snapshot.phase = .waitingForEnrollment
        snapshot.lastError = "A current device credential is required."
        return await current()
      }
      while let item = try await queue.nextBatch() {
        try Task.checkCancellation()
        try await queue.markInFlight(item.id)
        guard item.batch.synthetic,
          item.batch.records.allSatisfy({ $0.sourceApplication == "synthetic.health" })
        else {
          try await queue.quarantine(item.id)
          snapshot.lastError = "Non-synthetic batch blocked."
          continue
        }
        snapshot.phase = .uploading
        do {
          let acknowledgement = try await transport.submit(
            batch: item.batch, credential: credential)
          guard acknowledgement.batchID == item.id,
            acknowledgement.recordCount == item.batch.records.count,
            ["accepted", "bronze", "silver", "gold"].contains(acknowledgement.status)
          else { throw APIError.invalidResponse }
          try await queue.acknowledge(item.id)
          snapshot.lastUpload = acknowledgement.acceptedAt
          snapshot.lastCorrelationID = acknowledgement.correlationID
          snapshot.phase = .accepted
        } catch APIError.status(let code) where [401, 403].contains(code) {
          try await queue.hold(item.id, state: .authenticationRequired)
          snapshot.phase = .waitingForEnrollment
          snapshot.lastError =
            "The backend rejected this credential. Replace it to resume synchronization."
          return await current()
        } catch APIError.retryAfter(let until) {
          try await queue.deferForServer(item.id, until: until)
          snapshot.phase = .queued
          snapshot.lastError = "The backend requested a retry delay. The queue is preserved."
          return await current()
        } catch APIError.status(let code) where [409, 413, 422].contains(code) {
          try await queue.quarantine(item.id)
          snapshot.lastError = "A rejected batch was kept for review (HTTP \(code))."
          snapshot.phase = .failed
        } catch let error where Self.isTransient(error) || error is CancellationError {
          try await queue.reschedule(item.id, attempts: item.attempts + 1)
          throw error
        } catch {
          try await queue.hold(item.id, state: .securityHold)
          snapshot.phase = .failed
          snapshot.lastError =
            "A security check blocked uploads. Verify the endpoint before retrying manually."
          return await current()
        }
      }
    } catch is CancellationError {
      snapshot.phase = .queued
      snapshot.lastError = "Synchronization cancelled; durable work remains queued."
    } catch {
      snapshot.phase = .failed
      snapshot.lastError = "Synchronization paused. The local queue is preserved."
      AppLogger.failure(.sync)
    }
    return await current()
  }

  private static func isTransient(_ error: Error) -> Bool {
    if case APIError.status(let code) = error {
      return [408, 429, 500, 502, 503, 504].contains(code)
    }
    guard let error = error as? URLError else { return false }
    return [
      .cancelled, .timedOut, .cannotFindHost, .cannotConnectToHost, .dnsLookupFailed,
      .networkConnectionLost, .notConnectedToInternet, .dataNotAllowed,
    ].contains(error.code)
  }
}
