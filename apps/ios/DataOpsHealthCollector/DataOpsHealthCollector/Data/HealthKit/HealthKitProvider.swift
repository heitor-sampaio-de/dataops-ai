import Foundation
import HealthKit

struct HealthKitProvider: HealthDataProviding {
  enum Metric: String, CaseIterable, Sendable {
    case heartRate, variability, restingRate, steps, energy, sleep, workout

    var quantity: (HKQuantityTypeIdentifier, String, HKUnit, String)? {
      let rate = HKUnit.count().unitDivided(by: .minute())
      switch self {
      case .heartRate: return (.heartRate, "heart_rate", rate, "count/min")
      case .variability:
        return (
          .heartRateVariabilitySDNN, "heart_rate_variability", .secondUnit(with: .milli), "ms"
        )
      case .restingRate: return (.restingHeartRate, "resting_heart_rate", rate, "count/min")
      case .steps: return (.stepCount, "steps", .count(), "count")
      case .energy: return (.activeEnergyBurned, "active_energy", .kilocalorie(), "kcal")
      case .sleep, .workout: return nil
      }
    }

    var type: HKSampleType? {
      if let quantity { return HKObjectType.quantityType(forIdentifier: quantity.0) }
      if self == .sleep { return HKObjectType.categoryType(forIdentifier: .sleepAnalysis) }
      return HKObjectType.workoutType()
    }

    var anchorScope: String { "healthkit-v1/\(rawValue)" }
    var frequency: HKUpdateFrequency {
      switch self {
      case .sleep, .workout: .immediate
      case .heartRate, .variability, .restingRate, .steps, .energy: .hourly
      }
    }
  }

  private let store = HKHealthStore()
  var metric: Metric = .heartRate
  var deviceID = ""
  var availability: HealthProviderAvailability {
    get async { HKHealthStore.isHealthDataAvailable() ? .availableDisabled : .unavailable }
  }

  func collect(after anchor: Data?) async throws -> CollectionResult {
    guard AppConfiguration.realHealthCollectionEnabled else {
      throw HealthKitProviderError.featureDisabled
    }
    guard HKHealthStore.isHealthDataAvailable(), let type = metric.type else {
      throw HealthKitProviderError.unavailable
    }
    let previous = try anchor.map { data in
      guard
        let parsed = try NSKeyedUnarchiver.unarchivedObject(ofClass: HKQueryAnchor.self, from: data)
      else {
        throw HealthKitProviderError.invalidAnchor
      }
      return parsed
    }
    return try await withCheckedThrowingContinuation { continuation in
      let query = HKAnchoredObjectQuery(type: type, predicate: nil, anchor: previous, limit: 100) {
        _, samples, deletes, next, error in
        do {
          if let error { throw error }
          guard let next else { throw HealthKitProviderError.invalidAnchor }
          let records =
            (samples ?? []).compactMap { normalize($0) }
            + (deletes ?? []).map { deleted($0) }
          let data = try NSKeyedArchiver.archivedData(
            withRootObject: next, requiringSecureCoding: true)
          continuation.resume(returning: CollectionResult(records: records, anchor: data))
        } catch { continuation.resume(throwing: error) }
      }
      store.execute(query)
    }
  }

  func requestReadAuthorization(metrics: [Metric] = Metric.allCases) async throws {
    guard AppConfiguration.realHealthCollectionEnabled else {
      throw HealthKitProviderError.featureDisabled
    }
    guard HKHealthStore.isHealthDataAvailable() else { throw HealthKitProviderError.unavailable }
    let types: Set<HKObjectType> = Set(metrics.compactMap { $0.type })
    try await store.requestAuthorization(toShare: [], read: types)
  }

  func observe(onChange: @escaping @Sendable () async -> Void) async throws -> HKObserverQuery {
    guard AppConfiguration.realHealthCollectionEnabled else {
      throw HealthKitProviderError.featureDisabled
    }
    guard HKHealthStore.isHealthDataAvailable(), let type = metric.type else {
      throw HealthKitProviderError.unavailable
    }
    let query = HKObserverQuery(sampleType: type, predicate: nil) { _, complete, error in
      Self.deliverObserverEvent(failed: error != nil, onChange: onChange, completion: complete)
    }
    store.execute(query)
    do { try await store.enableBackgroundDelivery(for: type, frequency: metric.frequency) } catch {
      store.stop(query)
      throw error
    }
    return query
  }

  static func deliverObserverEvent(
    failed: Bool, onChange: @escaping @Sendable () async -> Void,
    completion: @escaping HKObserverQueryCompletionHandler
  ) {
    guard !failed else {
      completion()
      return
    }
    let completion = ObserverCompletion(callback: completion)
    Task {
      defer { completion.callback() }
      await onChange()
    }
  }

  private func normalize(_ sample: HKSample) -> CanonicalRecord? {
    let id = sample.uuid.uuidString.lowercased()
    let app = sample.sourceRevision.source.bundleIdentifier
    var recordType: RecordType = .quantity
    var name = "sleep"
    var value: Double?
    var unit: String?
    var stage: String?
    var activity: String?
    var duration: Double?
    if let spec = metric.quantity, let sample = sample as? HKQuantitySample {
      name = spec.1
      value = sample.quantity.doubleValue(for: spec.2)
      unit = spec.3
    } else if let sample = sample as? HKCategorySample,
      let category = HKCategoryValueSleepAnalysis(rawValue: sample.value)
    {
      recordType = category == .inBed ? .sleepSession : .sleepStage
      switch category {
      case .inBed: break
      case .awake: stage = "awake"
      case .asleepCore: stage = "core"
      case .asleepDeep: stage = "deep"
      case .asleepREM: stage = "rem"
      default: stage = "unspecified"
      }
    } else if let sample = sample as? HKWorkout {
      recordType = .workout
      name = "workout"
      activity = "activity_\(sample.workoutActivityType.rawValue)"
      duration = sample.duration
    } else {
      return nil
    }
    return CanonicalRecord(
      recordType: recordType, schemaVersion: "1.0", recordID: id, deviceID: deviceID,
      source: "apple_health", sourceApplication: app, startTime: sample.startDate,
      endTime: sample.endDate, deletionTime: nil, deletedRecordID: nil, metricType: name,
      value: value, unit: unit, stage: stage, activityType: activity,
      durationSeconds: duration, totalEnergyKcal: nil, operation: .upsert, metadata: [:]
    )
  }

  private func deleted(_ object: HKDeletedObject) -> CanonicalRecord {
    let target = object.uuid.uuidString.lowercased()
    return CanonicalRecord(
      recordType: .deleted, schemaVersion: "1.0", recordID: "delete-\(target)",
      deviceID: deviceID, source: "apple_health", sourceApplication: "healthkit.unknown",
      startTime: nil, endTime: nil, deletionTime: Date(), deletedRecordID: target,
      metricType: nil, value: nil, unit: nil, stage: nil, activityType: nil,
      durationSeconds: nil, totalEnergyKcal: nil, operation: .delete, metadata: [:]
    )
  }
}

// An observer update transfers this callback to one task, which invokes it once.
private struct ObserverCompletion: @unchecked Sendable {
  let callback: HKObserverQueryCompletionHandler
}

enum HealthKitProviderError: LocalizedError {
  case featureDisabled, unavailable, invalidAnchor

  var errorDescription: String? {
    switch self {
    case .featureDisabled: "Real HealthKit collection is disabled for Phase 6.6."
    case .unavailable: "This HealthKit metric is unavailable."
    case .invalidAnchor: "HealthKit did not provide a valid collection anchor."
    }
  }
}
