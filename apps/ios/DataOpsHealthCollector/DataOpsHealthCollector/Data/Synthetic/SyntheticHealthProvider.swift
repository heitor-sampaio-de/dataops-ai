import Foundation

actor SyntheticHealthProvider: HealthDataProviding {
  let deviceID: String
  let failureEvery: Int?
  private let epoch = Date(timeIntervalSince1970: 1_796_212_800)

  init(deviceID: String, failureEvery: Int? = nil) {
    self.deviceID = deviceID
    self.failureEvery = failureEvery
  }
  var availability: HealthProviderAvailability { get async { .synthetic } }

  func collect(after anchor: Data?) async throws -> CollectionResult {
    let start: Int
    if let anchor {
      guard anchor.count == MemoryLayout<Int64>.size else { throw SyntheticError.invalidAnchor }
      start = Int(anchor.withUnsafeBytes { $0.loadUnaligned(as: Int64.self) })
    } else {
      start = 0
    }
    guard (0...((Int.max / 300) - 21)).contains(start) else { throw SyntheticError.invalidAnchor }
    if let failureEvery, start > 0, start.isMultiple(of: failureEvery) {
      throw SyntheticError.injected
    }
    let records = (start..<(start + 21)).map(record)
    var next = Int64(start + records.count)
    let data = withUnsafeBytes(of: &next) { Data($0) }
    return CollectionResult(records: records, anchor: data)
  }

  private func record(offset: Int) -> CanonicalRecord {
    let time = epoch.addingTimeInterval(Double(offset * 300))
    let id = String(format: "synthetic-%08d", offset)
    let version = AppConfiguration.schemaVersion
    if offset % 42 == 21 {
      let original = String(format: "synthetic-%08d", offset - 21)
      return .syntheticDeletion(
        id: id, targetID: original, deviceID: deviceID,
        at: time, schemaVersion: version)
    }

    func quantity(_ metric: String, _ value: Double, _ unit: String, end: Date? = nil)
      -> CanonicalRecord
    {
      .quantity(
        id: id, deviceID: deviceID, metric: metric, value: value, unit: unit,
        at: time, end: end, schemaVersion: version)
    }

    let slot = offset % 21
    switch slot {
    case 0: return quantity("heart_rate", 72, "count/min")
    case 1: return quantity("oxygen_saturation", 98, "percent")
    case 2: return quantity("body_temperature", 36.5, "degC")
    case 3: return quantity("steps", 120, "count", end: time.addingTimeInterval(300))
    case 4: return quantity("hrv_rmssd", 32, "ms")
    case 5...8:
      let stages = ["awake", "core", "deep", "rem"]
      return .sleep(
        id: id, deviceID: deviceID, start: time, end: time.addingTimeInterval(300),
        stage: stages[slot - 5], schemaVersion: version)
    case 9: return quantity("heart_rate_variability", 40, "ms")
    case 10: return quantity("resting_heart_rate", 60, "count/min")
    case 11: return quantity("active_energy", 25, "kcal")
    case 12:
      return .workout(
        id: id, deviceID: deviceID, start: time, duration: 1800,
        activity: "walking", energy: 145, schemaVersion: version)
    default: return quantity("heart_rate", 72, "count/min")
    }
  }
}

enum SyntheticError: Error { case injected, invalidAnchor }
