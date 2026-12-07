import Foundation
import HealthKit

extension DiscoveryMetric {
  /// Quantity and category identifiers in the public iOS 27.2 SDK. Core mappings take precedence.
  static let inventory: [Self] = {
    let system = ProcessInfo.processInfo.operatingSystemVersion
    let known = Set(catalog.map(\.identifier))
    let additional = publicSampleTypes.split(separator: "\n").compactMap { line -> Self? in
      let parts = line.components(separatedBy: "|")
      let version = parts[1].split(separator: ".").compactMap { Int($0) }
      guard (system.majorVersion, system.minorVersion) >= (version[0], version[1]) else {
        return nil
      }
      let category = parts[0].hasPrefix("category:")
      let suffix = category ? String(parts[0].dropFirst("category:".count)) : parts[0]
      let prefix = category ? "HKCategoryTypeIdentifier" : "HKQuantityTypeIdentifier"
      let identifier = prefix + suffix
      guard !known.contains(identifier) else { return nil }
      let name = suffix.replacingOccurrences(
        of: "([a-z0-9])([A-Z])", with: "$1 $2", options: .regularExpression)
      return Self(
        id: identifier, name: name, identifier: identifier, unitLabel: parts[2],
        quantity: category ? nil : HKQuantityTypeIdentifier(rawValue: identifier), unit: nil)
    }
    return catalog + additional
  }()

  private static let publicSampleTypes = """
    AppleSleepingWristTemperature|16.0|degC
    BodyFatPercentage|8.0|%
    BodyMass|8.0|kg
    BodyMassIndex|8.0|count
    ElectrodermalActivity|8.0|S
    Height|8.0|m
    LeanBodyMass|8.0|kg
    WaistCircumference|11.0|m
    ActiveEnergyBurned|8.0|kcal
    AppleExerciseTime|9.3|min
    AppleMoveTime|14.5|min
    AppleStandTime|13.0|min
    BasalEnergyBurned|8.0|kcal
    CrossCountrySkiingSpeed|18.0|m/s
    CyclingCadence|17.0|count/min
    CyclingFunctionalThresholdPower|17.0|W
    CyclingPower|17.0|W
    CyclingSpeed|17.0|m/s
    DistanceCrossCountrySkiing|18.0|m
    DistanceCycling|8.0|m
    DistanceDownhillSnowSports|11.2|m
    DistancePaddleSports|18.0|m
    DistanceRowing|18.0|m
    DistanceSkatingSports|18.0|m
    DistanceSwimming|10.0|m
    DistanceWalkingRunning|8.0|m
    DistanceWheelchair|10.0|m
    EstimatedWorkoutEffortScore|18.0|appleEffortScore
    FlightsClimbed|8.0|count
    NikeFuel|8.0|count
    PaddleSportsSpeed|18.0|m/s
    PhysicalEffort|17.0|kcal/(kg*hr)
    PushCount|10.0|count
    RowingSpeed|18.0|m/s
    RunningPower|16.0|W
    RunningSpeed|16.0|m/s
    StepCount|8.0|count
    SwimmingStrokeCount|10.0|count
    UnderwaterDepth|16.0|m
    WorkoutEffortScore|18.0|appleEffortScore
    EnvironmentalAudioExposure|13.0|dBASPL
    EnvironmentalSoundReduction|16.0|dBASPL
    HeadphoneAudioExposure|13.0|dBASPL
    AtrialFibrillationBurden|16.0|%
    HeartRate|8.0|count/s
    HeartRateRecoveryOneMinute|16.0|count/min
    HeartRateVariabilityRMSSD|27.0|ms
    HeartRateVariabilitySDNN|11.0|ms
    PeripheralPerfusionIndex|8.0|%
    RestingHeartRate|11.0|count/min
    VO2Max|11.0|ml/(kg*min)
    WalkingHeartRateAverage|11.0|count/min
    AppleWalkingSteadiness|15.0|%
    RunningGroundContactTime|16.0|ms
    RunningStrideLength|16.0|m
    RunningVerticalOscillation|16.0|cm
    SixMinuteWalkTestDistance|14.0|m
    StairAscentSpeed|14.0|m/s
    StairDescentSpeed|14.0|m/s
    WalkingAsymmetryPercentage|14.0|%
    WalkingDoubleSupportPercentage|14.0|%
    WalkingSpeed|14.0|m/s
    WalkingStepLength|14.0|m
    DietaryBiotin|8.0|g
    DietaryCaffeine|8.0|g
    DietaryCalcium|8.0|g
    DietaryCarbohydrates|8.0|g
    DietaryChloride|8.0|g
    DietaryCholesterol|8.0|g
    DietaryChromium|8.0|g
    DietaryCopper|8.0|g
    DietaryEnergyConsumed|8.0|kcal
    DietaryFatMonounsaturated|8.0|g
    DietaryFatPolyunsaturated|8.0|g
    DietaryFatSaturated|8.0|g
    DietaryFatTotal|8.0|g
    DietaryFiber|8.0|g
    DietaryFolate|8.0|g
    DietaryIodine|8.0|g
    DietaryIron|8.0|g
    DietaryMagnesium|8.0|g
    DietaryManganese|8.0|g
    DietaryMolybdenum|8.0|g
    DietaryNiacin|8.0|g
    DietaryPantothenicAcid|8.0|g
    DietaryPhosphorus|8.0|g
    DietaryPotassium|8.0|g
    DietaryProtein|8.0|g
    DietaryRiboflavin|8.0|g
    DietarySelenium|8.0|g
    DietarySodium|8.0|g
    DietarySugar|8.0|g
    DietaryThiamin|8.0|g
    DietaryVitaminA|8.0|g
    DietaryVitaminB12|8.0|g
    DietaryVitaminB6|8.0|g
    DietaryVitaminC|8.0|g
    DietaryVitaminD|8.0|g
    DietaryVitaminE|8.0|g
    DietaryVitaminK|8.0|g
    DietaryWater|9.0|mL
    DietaryZinc|8.0|g
    BloodAlcoholContent|8.0|%
    BloodPressureDiastolic|8.0|mmHg
    BloodPressureSystolic|8.0|mmHg
    InsulinDelivery|11.0|IU
    NumberOfAlcoholicBeverages|15.0|count
    NumberOfTimesFallen|8.0|count
    TimeInDaylight|17.0|min
    UVExposure|9.0|—
    WaterTemperature|16.0|degC
    BasalBodyTemperature|9.0|degC
    AppleSleepingBreathingDisturbances|18.0|count
    ForcedExpiratoryVolume1|8.0|L
    ForcedVitalCapacity|8.0|L
    InhalerUsage|8.0|count
    OxygenSaturation|8.0|%
    PeakExpiratoryFlowRate|8.0|L/min
    RespiratoryRate|8.0|count/s
    BloodGlucose|8.0|mg/dL
    BodyTemperature|8.0|degC
    category:AppleStandHour|9.0|category
    category:EnvironmentalAudioExposureEvent|14.0|category
    category:HeadphoneAudioExposureEvent|14.2|category
    category:HighHeartRateEvent|12.2|category
    category:HypertensionEvent|26.2|category
    category:IrregularHeartRhythmEvent|12.2|category
    category:LowCardioFitnessEvent|14.3|category
    category:LowHeartRateEvent|12.2|category
    category:MindfulSession|10.0|category
    category:AppleWalkingSteadinessEvent|15.0|category
    category:HandwashingEvent|14.0|category
    category:ToothbrushingEvent|13.0|category
    category:BleedingAfterMenopause|27.0|category
    category:BleedingAfterPregnancy|18.0|category
    category:BleedingDuringPregnancy|18.0|category
    category:CervicalMucusQuality|9.0|category
    category:Contraceptive|14.3|category
    category:InfrequentMenstrualCycles|16.0|category
    category:IntermenstrualBleeding|9.0|category
    category:IrregularMenstrualCycles|16.0|category
    category:Lactation|14.3|category
    category:MenopausalState|27.0|category
    category:MenstrualFlow|9.0|category
    category:OvulationTestResult|9.0|category
    category:PersistentIntermenstrualBleeding|16.0|category
    category:Pregnancy|14.3|category
    category:PregnancyTestResult|15.0|category
    category:ProgesteroneTestResult|15.0|category
    category:ProlongedMenstrualPeriods|16.0|category
    category:SexualActivity|9.0|category
    category:SleepApneaEvent|18.0|category
    category:SleepAnalysis|8.0|category
    category:AbdominalCramps|13.6|category
    category:Acne|13.6|category
    category:AppetiteChanges|13.6|category
    category:BladderIncontinence|14.0|category
    category:Bloating|13.6|category
    category:BreastPain|13.6|category
    category:ChestTightnessOrPain|13.6|category
    category:Chills|13.6|category
    category:Constipation|13.6|category
    category:Coughing|13.6|category
    category:Diarrhea|13.6|category
    category:Dizziness|13.6|category
    category:DrySkin|14.0|category
    category:Fainting|13.6|category
    category:Fatigue|13.6|category
    category:Fever|13.6|category
    category:GeneralizedBodyAche|13.6|category
    category:HairLoss|14.0|category
    category:Headache|13.6|category
    category:Heartburn|13.6|category
    category:HotFlashes|13.6|category
    category:LossOfSmell|13.6|category
    category:LossOfTaste|13.6|category
    category:LowerBackPain|13.6|category
    category:MemoryLapse|14.0|category
    category:MoodChanges|13.6|category
    category:Nausea|13.6|category
    category:NightSweats|14.0|category
    category:PelvicPain|13.6|category
    category:RapidPoundingOrFlutteringHeartbeat|13.6|category
    category:RunnyNose|13.6|category
    category:ShortnessOfBreath|13.6|category
    category:SinusCongestion|13.6|category
    category:SkippedHeartbeat|13.6|category
    category:SleepChanges|13.6|category
    category:SoreThroat|13.6|category
    category:VaginalDryness|14.0|category
    category:Vomiting|13.6|category
    category:Wheezing|13.6|category
    """
}
