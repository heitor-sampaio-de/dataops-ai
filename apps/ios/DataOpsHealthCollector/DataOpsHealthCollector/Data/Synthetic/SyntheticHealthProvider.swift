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
    let start =
      anchor.flatMap { data in data.withUnsafeBytes { $0.loadUnaligned(as: Int64.self) } }.map(
        Int.init) ?? 0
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
    if offset % 42 == 21 {
      let original = String(format: "synthetic-%08d", offset - 21)
      return .syntheticDeletion(id: id, targetID: original, deviceID: deviceID, at: time)
    }
    switch offset % 7 {
    case 0:
      return .quantity(
        id: id, deviceID: deviceID, metric: "heart_rate", value: Double(60 + offset % 40),
        unit: "count/min", at: time)
    case 1:
      return .quantity(
        id: id, deviceID: deviceID, metric: "heart_rate_variability",
        value: Double(35 + offset % 25), unit: "ms", at: time)
    case 2:
      return .quantity(
        id: id, deviceID: deviceID, metric: "resting_heart_rate", value: Double(55 + offset % 15),
        unit: "count/min", at: time)
    case 3:
      return .quantity(
        id: id, deviceID: deviceID, metric: "steps", value: Double(250 + offset * 3), unit: "count",
        at: time)
    case 4:
      return .quantity(
        id: id, deviceID: deviceID, metric: "active_energy", value: Double(20 + offset),
        unit: "kcal", at: time)
    case 5:
      return .sleep(
        id: id, deviceID: deviceID, start: time.addingTimeInterval(-7 * 3600), end: time, stage: nil
      )
    default:
      return .workout(
        id: id, deviceID: deviceID, start: time, duration: 1800, activity: "walking", energy: 145)
    }
  }
}

enum SyntheticError: Error { case injected }
