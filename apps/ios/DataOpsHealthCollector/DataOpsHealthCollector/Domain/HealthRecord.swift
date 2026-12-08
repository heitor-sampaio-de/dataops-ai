import CryptoKit
import Foundation

enum RecordType: String, Codable, Sendable {
  case quantity
  case sleepSession = "sleep_session"
  case sleepStage = "sleep_stage"
  case workout, deleted
}
enum RecordOperation: String, Codable, Sendable { case upsert, delete }

struct CanonicalRecord: Codable, Identifiable, Sendable, Equatable {
  let recordType: RecordType
  let schemaVersion: String
  let recordID: String
  let deviceID: String
  let source: String
  let sourceApplication: String
  let startTime: Date?
  let endTime: Date?
  let deletionTime: Date?
  let deletedRecordID: String?
  let metricType: String?
  let value: Double?
  let unit: String?
  let stage: String?
  let activityType: String?
  let durationSeconds: Double?
  let totalEnergyKcal: Double?
  let operation: RecordOperation
  let metadata: [String: String]

  var id: String { recordID }

  enum CodingKeys: String, CodingKey {
    case recordType = "record_type"
    case schemaVersion = "schema_version"
    case recordID = "record_id"
    case deviceID = "device_id"
    case source
    case sourceApplication = "source_application"
    case startTime = "start_time"
    case endTime = "end_time"
    case deletionTime = "deletion_time"
    case deletedRecordID = "deleted_record_id"
    case metricType = "metric_type"
    case value, unit, stage
    case activityType = "activity_type"
    case durationSeconds = "duration_seconds"
    case totalEnergyKcal = "total_energy_kcal"
    case operation, metadata
  }

  static func quantity(
    id: String, deviceID: String, metric: String, value: Double, unit: String, at time: Date,
    end: Date? = nil, schemaVersion: String = "1.0"
  ) -> CanonicalRecord {
    CanonicalRecord(
      recordType: .quantity, schemaVersion: schemaVersion, recordID: id, deviceID: deviceID,
      source: "apple_health", sourceApplication: "synthetic.health", startTime: time,
      endTime: end ?? time,
      deletionTime: nil, deletedRecordID: nil, metricType: metric, value: value, unit: unit,
      stage: nil, activityType: nil, durationSeconds: nil, totalEnergyKcal: nil, operation: .upsert,
      metadata: [:])
  }

  static func syntheticDeletion(
    id: String, targetID: String, deviceID: String, at date: Date, schemaVersion: String = "1.0"
  ) -> CanonicalRecord {
    CanonicalRecord(
      recordType: .deleted, schemaVersion: schemaVersion, recordID: id, deviceID: deviceID,
      source: "apple_health", sourceApplication: "synthetic.health", startTime: nil, endTime: nil,
      deletionTime: date, deletedRecordID: targetID, metricType: nil, value: nil, unit: nil,
      stage: nil, activityType: nil, durationSeconds: nil, totalEnergyKcal: nil,
      operation: .delete, metadata: [:])
  }

  static func sleep(
    id: String, deviceID: String, start: Date, end: Date, stage: String? = nil,
    schemaVersion: String = "1.0"
  )
    -> CanonicalRecord
  {
    CanonicalRecord(
      recordType: stage == nil ? .sleepSession : .sleepStage, schemaVersion: schemaVersion,
      recordID: id,
      deviceID: deviceID, source: "apple_health", sourceApplication: "synthetic.health",
      startTime: start, endTime: end, deletionTime: nil, deletedRecordID: nil, metricType: "sleep",
      value: nil, unit: nil, stage: stage, activityType: nil, durationSeconds: nil,
      totalEnergyKcal: nil, operation: .upsert, metadata: [:])
  }

  static func workout(
    id: String, deviceID: String, start: Date, duration: Double, activity: String, energy: Double,
    schemaVersion: String = "1.0"
  ) -> CanonicalRecord {
    CanonicalRecord(
      recordType: .workout, schemaVersion: schemaVersion, recordID: id, deviceID: deviceID,
      source: "apple_health", sourceApplication: "synthetic.health", startTime: start,
      endTime: start.addingTimeInterval(duration), deletionTime: nil, deletedRecordID: nil,
      metricType: "workout", value: nil, unit: nil, stage: nil, activityType: activity,
      durationSeconds: duration, totalEnergyKcal: energy, operation: .upsert, metadata: [:])
  }
}

struct CanonicalBatch: Codable, Sendable, Equatable {
  let schemaVersion: String
  let batchID: String
  let deviceID: String
  let dataset: String
  let synthetic: Bool
  let createdAt: Date
  let records: [CanonicalRecord]

  enum CodingKeys: String, CodingKey {
    case schemaVersion = "schema_version"
    case batchID = "batch_id"
    case deviceID = "device_id"
    case dataset, synthetic
    case createdAt = "created_at"
    case records
  }

  func encoded() throws -> Data {
    let encoder = JSONEncoder()
    encoder.dateEncodingStrategy = .iso8601
    encoder.outputFormatting = [.sortedKeys, .withoutEscapingSlashes]
    return try encoder.encode(self)
  }

  func checksum() throws -> String {
    SHA256.hash(data: try encoded()).map { String(format: "%02x", $0) }.joined()
  }
}

struct CollectionResult: Sendable {
  let records: [CanonicalRecord]
  let anchor: Data
}
