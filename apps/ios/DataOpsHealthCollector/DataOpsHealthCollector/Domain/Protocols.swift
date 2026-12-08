import Foundation

protocol HealthDataProviding: Sendable {
  var availability: HealthProviderAvailability { get async }
  func collect(after anchor: Data?) async throws -> CollectionResult
}

enum HealthProviderAvailability: String, Sendable { case synthetic, availableDisabled, unavailable }

protocol NetworkTransporting: Sendable {
  func submit(batch: CanonicalBatch, credential: String) async throws -> BatchAcknowledgement
  func capabilities(credential: String) async throws -> BackendCapabilities
}

struct BatchAcknowledgement: Codable, Sendable {
  let batchID: String
  let status: String
  let recordCount: Int
  let acceptedAt: Date
  let correlationID: UUID
  let duplicate: Bool

  enum CodingKeys: String, CodingKey {
    case batchID = "batch_id"
    case status
    case recordCount = "record_count"
    case acceptedAt = "accepted_at"
    case correlationID = "correlation_id"
    case duplicate
  }
}

protocol DeviceCredentialReading: Sendable {
  func credential() async throws -> String?
}

struct BackendCapabilities: Codable, Sendable {
  let schemaVersions: [String]
  let maxBatchRecords: Int
  let syntheticOnly: Bool
  let realHealthkitEnabled: Bool
  let operations: [String]
  var credentialExpiresAt: Date? = nil

  enum CodingKeys: String, CodingKey {
    case schemaVersions = "schema_versions"
    case maxBatchRecords = "max_batch_records"
    case syntheticOnly = "synthetic_only"
    case realHealthkitEnabled = "real_healthkit_enabled"
    case operations
    case credentialExpiresAt = "credential_expires_at"
  }
}
