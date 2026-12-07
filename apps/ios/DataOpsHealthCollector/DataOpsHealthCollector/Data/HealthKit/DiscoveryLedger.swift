import Foundation

struct DiscoverySample: Codable, Sendable {
  let id: UUID
  let time: Date
  let value: Double
  let revision: String?
}

struct DiscoveryPage: Sendable {
  let samples: [DiscoverySample]
  let deleted: [UUID]
  let anchor: Data
  let mayHaveMore: Bool
}

struct DiscoveryScope: Codable, Sendable {
  var lowerBound: Date?
  var anchor: Data?
  var rows: [UUID: DiscoverySample] = [:]
  var tombstones: Set<UUID>?
  var duplicateCount = 0
  var removedCount = 0
  var mayHaveMore = true

  mutating func apply(_ page: DiscoveryPage, limit: Int) throws {
    var revised = rows
    var deletedIDs = tombstones ?? []
    var duplicates = 0
    var removals = 0
    for sample in page.samples {
      if deletedIDs.contains(sample.id) {
        duplicates += 1
        continue
      }
      if revised.updateValue(sample, forKey: sample.id) != nil { duplicates += 1 }
    }
    for id in page.deleted {
      // HealthKit deletions can include UUIDs outside the selected predicate.
      if revised.removeValue(forKey: id) != nil {
        deletedIDs.insert(id)
        removals += 1
      }
    }
    guard revised.count + deletedIDs.count <= limit else { throw DiscoveryError.capacity }
    rows = revised
    tombstones = deletedIDs
    duplicateCount += duplicates
    removedCount += removals
    anchor = page.anchor
    mayHaveMore = page.mayHaveMore
  }

  func samples(since date: Date?) -> [DiscoverySample] {
    rows.values.filter { sample in date.map { sample.time >= $0 } ?? true }
      .sorted { $0.time < $1.time }
  }

  var retainedRecordCount: Int { rows.count + (tombstones?.count ?? 0) }
}

enum DiscoveryError: Error { case unavailable, authorizationRequestFailed, invalidPage, capacity }

struct DiscoveryLedger {
  let file: URL
  var scopes: [String: DiscoveryScope] = [:]
  static let sampleLimit = 12_000

  init(file: URL) throws {
    self.file = file
    if FileManager.default.fileExists(atPath: file.path) {
      scopes = try PropertyListDecoder().decode(
        [String: DiscoveryScope].self, from: Data(contentsOf: file))
    }
  }

  private static func storageFile() throws -> URL {
    let folder = try FileManager.default.url(
      for: .applicationSupportDirectory, in: .userDomainMask, appropriateFor: nil, create: true)
    var directory = folder.appendingPathComponent("OnDeviceHealthDiscovery", isDirectory: true)
    try FileManager.default.createDirectory(
      at: directory, withIntermediateDirectories: true,
      attributes: [.protectionKey: FileProtectionType.complete])
    var attributes = URLResourceValues()
    attributes.isExcludedFromBackup = true
    try directory.setResourceValues(attributes)
    return directory.appendingPathComponent("discovery.plist")
  }

  static func open() throws -> Self {
    try Self(file: storageFile())
  }

  static func clearSavedState() throws {
    try removeFile(at: storageFile())
  }

  mutating func save(_ scope: DiscoveryScope, key: String) throws {
    var updated = scopes
    updated[key] = scope
    guard updated.values.reduce(0, { $0 + $1.retainedRecordCount }) <= Self.sampleLimit
    else { throw DiscoveryError.capacity }
    let encoder = PropertyListEncoder()
    encoder.outputFormat = .binary
    try encoder.encode(updated).write(to: file, options: [.atomic, .completeFileProtection])
    scopes = updated
  }

  mutating func clear() throws {
    try Self.removeFile(at: file)
    scopes = [:]
  }

  private static func removeFile(at file: URL) throws {
    if FileManager.default.fileExists(atPath: file.path) {
      try FileManager.default.removeItem(at: file)
    }
  }
}
