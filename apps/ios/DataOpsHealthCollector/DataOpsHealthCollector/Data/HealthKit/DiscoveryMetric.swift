import Foundation
import HealthKit

struct DiscoveryMetric: Identifiable, Sendable {
  let id: String
  let name: String
  let identifier: String
  let unitLabel: String
  let quantity: HKQuantityTypeIdentifier?
  let unit: HKUnit?
  var sleepStage: HKCategoryValueSleepAnalysis? = nil

  var sampleType: HKSampleType? {
    if let quantity { return HKObjectType.quantityType(forIdentifier: quantity) }
    if identifier.hasPrefix("HKCategoryTypeIdentifier") {
      return HKObjectType.categoryType(
        forIdentifier: HKCategoryTypeIdentifier(rawValue: identifier))
    }
    return id == "workout" ? HKObjectType.workoutType() : nil
  }

  func value(_ sample: HKSample) -> Double? {
    if let sample = sample as? HKQuantitySample, let unit,
      sample.quantity.is(compatibleWith: unit)
    {
      return sample.quantity.doubleValue(for: unit) * (unitLabel == "%" ? 100 : 1)
    }
    if let sample = sample as? HKCategorySample {
      if let sleepStage, sample.value != sleepStage.rawValue { return nil }
      return sample.endDate.timeIntervalSince(sample.startDate) / 60
    }
    return (sample as? HKWorkout).map { $0.duration / 60 }
  }

  static let catalog: [Self] = {
    func quantity(
      _ name: String, _ identifier: HKQuantityTypeIdentifier, _ unit: HKUnit, _ label: String
    ) -> Self {
      Self(
        id: identifier.rawValue, name: name, identifier: identifier.rawValue,
        unitLabel: label, quantity: identifier, unit: unit)
    }
    func sleep(_ id: String, _ name: String, _ stage: HKCategoryValueSleepAnalysis? = nil) -> Self {
      Self(
        id: id, name: name, identifier: HKCategoryTypeIdentifier.sleepAnalysis.rawValue,
        unitLabel: "min", quantity: nil, unit: nil, sleepStage: stage)
    }
    let rate = HKUnit.count().unitDivided(by: .minute())
    var metrics: [Self] = [
      quantity("Heart rate", .heartRate, rate, "count/min"),
      quantity("Resting heart rate", .restingHeartRate, rate, "count/min"),
      quantity("Walking heart rate average", .walkingHeartRateAverage, rate, "count/min"),
      quantity("HRV (SDNN)", .heartRateVariabilitySDNN, .secondUnit(with: .milli), "ms"),
      Self(
        id: "recovery-hrv", name: "Recovery HRV", identifier: "No supported public mapping",
        unitLabel: "—", quantity: nil, unit: nil),
      quantity("One-minute heart rate recovery", .heartRateRecoveryOneMinute, rate, "count/min"),
      quantity("Oxygen saturation", .oxygenSaturation, .percent(), "%"),
      sleep("sleep", "Sleep analysis (individual intervals)"),
      sleep("awake", "Awake interval", .awake),
      sleep("core", "Core sleep interval", .asleepCore),
      sleep("deep", "Deep sleep interval", .asleepDeep),
      sleep("rem", "REM sleep interval", .asleepREM),
      quantity("Respiratory rate", .respiratoryRate, rate, "count/min"),
      quantity("Body temperature", .bodyTemperature, .degreeCelsius(), "°C"),
      quantity(
        "Sleeping wrist temperature", .appleSleepingWristTemperature, .degreeCelsius(), "°C"),
      quantity("Steps", .stepCount, .count(), "count"),
      quantity("Walking and running distance", .distanceWalkingRunning, .meter(), "m"),
      quantity("Active energy", .activeEnergyBurned, .kilocalorie(), "kcal"),
      quantity("Basal energy", .basalEnergyBurned, .kilocalorie(), "kcal"),
      quantity("Exercise time", .appleExerciseTime, .minute(), "min"),
      quantity("Walking speed", .walkingSpeed, .meter().unitDivided(by: .second()), "m/s"),
      quantity("Flights climbed", .flightsClimbed, .count(), "count"),
      Self(
        id: "workout", name: "Workout duration", identifier: HKWorkoutType.workoutType().identifier,
        unitLabel: "min", quantity: nil, unit: nil),
    ]
    if #available(iOS 27.0, *) {
      metrics.insert(
        quantity(
          "HRV (RMSSD)", .heartRateVariabilityRMSSD,
          .secondUnit(with: .milli), "ms"), at: 4)
    }
    return metrics
  }()
}

enum DiscoveryWindow: String, CaseIterable, Identifiable, Sendable {
  case day = "Last 24 hours"
  case week = "Last 7 days"
  case month = "Last 30 days"
  case all = "All available"
  var id: String { rawValue }

  func lowerBound(now: Date) -> Date? {
    let days: Double
    switch self {
    case .day: days = 1
    case .week: days = 7
    case .month: days = 30
    case .all: return nil
    }
    return now.addingTimeInterval(-days * 86400)
  }
}
