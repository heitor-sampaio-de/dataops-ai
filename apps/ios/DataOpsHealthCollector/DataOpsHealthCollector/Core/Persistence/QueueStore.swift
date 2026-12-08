import Foundation
import SQLite3

enum QueueState: String, Codable, Sendable {
  case pending = "PENDING"
  case inFlight = "IN_FLIGHT"
  case acknowledged = "ACKNOWLEDGED"
  case retryScheduled = "RETRY_SCHEDULED"
  case failed = "FAILED"
  case quarantined = "QUARANTINED"
  case authenticationRequired = "AUTH_REQUIRED"
  case securityHold = "SECURITY_HOLD"
  case serverBackoff = "SERVER_BACKOFF"
}

struct QueueItem: Identifiable, Sendable {
  let id: String
  let batch: CanonicalBatch
  let state: QueueState
  let attempts: Int
  let nextAttemptAt: Date?
  let createdAt: Date
}

enum QueueError: LocalizedError {
  case open
  case statement(String)
  case capacity
  var errorDescription: String? {
    switch self {
    case .open: "Unable to open the protected queue."
    case .statement(let message): "Queue operation failed: \(message)"
    case .capacity:
      "Queue capacity reached. Collection is paused until pending data is synchronized."
    }
  }
}

actor QueueStore {
  enum Storage: String {
    case synthetic = "health-queue"
    case healthKit = "healthkit-local-only"
  }
  nonisolated(unsafe) private var database: OpaquePointer?
  private let encoder: JSONEncoder
  private let decoder: JSONDecoder
  private let capacity: Int

  init(
    url: URL? = nil, capacity: Int = AppConfiguration.maxQueueRecords,
    storage: Storage = .synthetic
  ) throws {
    self.capacity = capacity
    encoder = JSONEncoder()
    encoder.dateEncodingStrategy = .iso8601
    encoder.outputFormatting = [.sortedKeys, .withoutEscapingSlashes]
    decoder = JSONDecoder()
    decoder.dateDecodingStrategy = .iso8601
    let target = try url ?? Self.defaultURL(storage)
    let protection =
      storage == .healthKit
      ? SQLITE_OPEN_FILEPROTECTION_COMPLETE
      : SQLITE_OPEN_FILEPROTECTION_COMPLETEUNTILFIRSTUSERAUTHENTICATION
    if sqlite3_open_v2(
      target.path, &database,
      SQLITE_OPEN_CREATE | SQLITE_OPEN_READWRITE | SQLITE_OPEN_FULLMUTEX | protection,
      nil) != SQLITE_OK
    {
      throw QueueError.open
    }
    guard
      sqlite3_exec(
        database,
        "PRAGMA journal_mode=WAL; PRAGMA synchronous=FULL; PRAGMA foreign_keys=ON; PRAGMA secure_delete=ON;",
        nil,
        nil, nil) == SQLITE_OK
    else { throw QueueError.statement("Unable to configure queue") }
    guard
      sqlite3_exec(
        database,
        "CREATE TABLE IF NOT EXISTS queue (batch_id TEXT PRIMARY KEY, payload BLOB NOT NULL, record_count INTEGER NOT NULL, state TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0, retry_at REAL, created_at REAL NOT NULL, updated_at REAL NOT NULL); CREATE INDEX IF NOT EXISTS queue_state_retry ON queue(state, retry_at, created_at); CREATE TABLE IF NOT EXISTS anchors (scope TEXT PRIMARY KEY, value BLOB NOT NULL, updated_at REAL NOT NULL);",
        nil, nil, nil) == SQLITE_OK
    else { throw QueueError.statement("Unable to initialize queue") }
  }

  deinit { sqlite3_close(database) }

  private static func defaultURL(_ storage: Storage) throws -> URL {
    let manager = FileManager.default
    let directory = try manager.url(
      for: .applicationSupportDirectory, in: .userDomainMask, appropriateFor: nil, create: true
    ).appendingPathComponent("DataOpsHealthCollector", isDirectory: true)
    try manager.createDirectory(
      at: directory, withIntermediateDirectories: true,
      attributes: [.protectionKey: FileProtectionType.completeUntilFirstUserAuthentication])
    var values = URLResourceValues()
    values.isExcludedFromBackup = true
    var protectedDirectory = directory
    try protectedDirectory.setResourceValues(values)
    return directory.appendingPathComponent("\(storage.rawValue).sqlite3")
  }

  func anchor(scope: String) throws -> Data? {
    var statement: OpaquePointer?
    try prepare("SELECT value FROM anchors WHERE scope = ?", &statement)
    defer { sqlite3_finalize(statement) }
    bind(scope, index: 1, statement: statement)
    guard sqlite3_step(statement) == SQLITE_ROW, let bytes = sqlite3_column_blob(statement, 0)
    else { return nil }
    return Data(bytes: bytes, count: Int(sqlite3_column_bytes(statement, 0)))
  }

  func enqueue(_ batch: CanonicalBatch?, anchor: Data, scope: String) throws {
    let existing = try pendingRecordCount()
    guard existing + (batch?.records.count ?? 0) <= capacity else { throw QueueError.capacity }
    let now = Date().timeIntervalSince1970
    try execute("BEGIN IMMEDIATE")
    do {
      if let batch {
        let payload = try encoder.encode(batch)
        var insert: OpaquePointer?
        try prepare(
          "INSERT INTO queue(batch_id,payload,record_count,state,created_at,updated_at) VALUES(?,?,?,'PENDING',?,?)",
          &insert)
        defer { sqlite3_finalize(insert) }
        bind(batch.batchID, index: 1, statement: insert)
        bind(payload, index: 2, statement: insert)
        sqlite3_bind_int(insert, 3, Int32(batch.records.count))
        sqlite3_bind_double(insert, 4, now)
        sqlite3_bind_double(insert, 5, now)
        try step(insert)
      }
      var anchorStatement: OpaquePointer?
      try prepare(
        "INSERT INTO anchors(scope,value,updated_at) VALUES(?,?,?) ON CONFLICT(scope) DO UPDATE SET value=excluded.value,updated_at=excluded.updated_at",
        &anchorStatement)
      defer { sqlite3_finalize(anchorStatement) }
      bind(scope, index: 1, statement: anchorStatement)
      bind(anchor, index: 2, statement: anchorStatement)
      sqlite3_bind_double(anchorStatement, 3, now)
      try step(anchorStatement)
      try execute("COMMIT")
    } catch {
      try? execute("ROLLBACK")
      throw error
    }
  }

  func nextBatch(now: Date = Date()) throws -> QueueItem? {
    var statement: OpaquePointer?
    try prepare(
      "SELECT batch_id,payload,state,attempts,retry_at,created_at FROM queue WHERE (state='PENDING' OR (state IN ('RETRY_SCHEDULED','SERVER_BACKOFF') AND retry_at<=?1)) AND NOT EXISTS (SELECT 1 FROM queue WHERE state='SERVER_BACKOFF' AND retry_at>?1) ORDER BY created_at LIMIT 1",
      &statement)
    defer { sqlite3_finalize(statement) }
    sqlite3_bind_double(statement, 1, now.timeIntervalSince1970)
    guard sqlite3_step(statement) == SQLITE_ROW else { return nil }
    return try item(statement)
  }

  func markInFlight(_ id: String) throws {
    try transition(
      id, from: ["PENDING", "RETRY_SCHEDULED", "SERVER_BACKOFF"], to: "IN_FLIGHT", retryAt: nil)
  }
  func acknowledge(_ id: String) throws {
    try transition(id, from: ["IN_FLIGHT"], to: "ACKNOWLEDGED", retryAt: nil)
  }

  func quarantine(_ id: String) throws {
    try transition(id, from: ["IN_FLIGHT"], to: "QUARANTINED", retryAt: nil)
  }

  func retryPending() throws {
    try execute(
      "UPDATE queue SET state='RETRY_SCHEDULED',retry_at=0 WHERE state IN ('RETRY_SCHEDULED','SECURITY_HOLD')"
    )
  }

  func hold(_ id: String, state: QueueState) throws {
    try transition(id, from: ["IN_FLIGHT"], to: state.rawValue, retryAt: nil)
  }

  func hasHold(_ state: QueueState) throws -> Bool {
    var statement: OpaquePointer?
    try prepare("SELECT 1 FROM queue WHERE state=? LIMIT 1", &statement)
    defer { sqlite3_finalize(statement) }
    bind(state.rawValue, index: 1, statement: statement)
    switch sqlite3_step(statement) {
    case SQLITE_ROW: return true
    case SQLITE_DONE: return false
    default: throw QueueError.statement("Unable to verify upload hold")
    }
  }

  func resumeAuthenticatedQueue() throws {
    try execute("UPDATE queue SET state='PENDING',retry_at=NULL WHERE state='AUTH_REQUIRED'")
  }

  func deferForServer(_ id: String, until: Date) throws {
    try transition(id, from: ["IN_FLIGHT"], to: QueueState.serverBackoff.rawValue, retryAt: until)
  }

  func nextRetryDate() throws -> Date? {
    var statement: OpaquePointer?
    try prepare(
      "SELECT COALESCE(MAX(CASE WHEN state='SERVER_BACKOFF' THEN retry_at END),MIN(retry_at)) FROM queue WHERE state IN ('RETRY_SCHEDULED','SERVER_BACKOFF')",
      &statement)
    defer { sqlite3_finalize(statement) }
    guard sqlite3_step(statement) == SQLITE_ROW,
      sqlite3_column_type(statement, 0) != SQLITE_NULL
    else { return nil }
    return Date(timeIntervalSince1970: sqlite3_column_double(statement, 0))
  }

  func reschedule(_ id: String, attempts: Int, now: Date = Date()) throws {
    let exponent = min(attempts, 8)
    let base = min(pow(2.0, Double(exponent)), 300.0)
    let jitter = Double(abs(id.hashValue % 1000)) / 1000.0 * min(base * 0.2, 30)
    try transition(
      id, from: ["IN_FLIGHT"], to: "RETRY_SCHEDULED",
      retryAt: now.addingTimeInterval(base + jitter), attempts: attempts)
  }

  func recoverInterrupted() throws {
    try execute(
      "UPDATE queue SET state='RETRY_SCHEDULED',retry_at=strftime('%s','now'),updated_at=strftime('%s','now') WHERE state='IN_FLIGHT'"
    )
  }

  func depth() throws -> Int {
    try scalar(
      "SELECT COALESCE(SUM(record_count),0) FROM queue WHERE state NOT IN ('ACKNOWLEDGED','QUARANTINED')"
    )
  }

  func recent(limit: Int = 25) throws -> [QueueItem] {
    var statement: OpaquePointer?
    try prepare(
      "SELECT batch_id,payload,state,attempts,retry_at,created_at FROM queue ORDER BY created_at DESC LIMIT ?",
      &statement)
    defer { sqlite3_finalize(statement) }
    sqlite3_bind_int(statement, 1, Int32(min(max(limit, 1), 100)))
    var result: [QueueItem] = []
    while sqlite3_step(statement) == SQLITE_ROW { result.append(try item(statement)) }
    return result
  }

  func removeAcknowledged() throws { try execute("DELETE FROM queue WHERE state='ACKNOWLEDGED'") }
  func pruneAcknowledged() throws {
    try execute(
      "DELETE FROM queue WHERE state='ACKNOWLEDGED' AND (updated_at < strftime('%s','now') - 604800 OR batch_id NOT IN (SELECT batch_id FROM queue WHERE state='ACKNOWLEDGED' ORDER BY updated_at DESC LIMIT 100))"
    )
  }
  func removeAll() throws {
    try execute("BEGIN IMMEDIATE")
    do {
      try execute("DELETE FROM queue; DELETE FROM anchors;")
      try execute("COMMIT")
    } catch {
      try? execute("ROLLBACK")
      throw error
    }
    var checkpoint: OpaquePointer?
    try prepare("PRAGMA wal_checkpoint(TRUNCATE)", &checkpoint)
    defer { sqlite3_finalize(checkpoint) }
    guard sqlite3_step(checkpoint) == SQLITE_ROW, sqlite3_column_int(checkpoint, 0) == 0
    else { throw QueueError.statement("queue cleanup incomplete") }
  }

  private func pendingRecordCount() throws -> Int {
    try scalar(
      "SELECT COALESCE(SUM(record_count),0) FROM queue WHERE state != 'ACKNOWLEDGED'"
    )
  }
  private func scalar(_ sql: String) throws -> Int {
    var statement: OpaquePointer?
    try prepare(sql, &statement)
    defer { sqlite3_finalize(statement) }
    guard sqlite3_step(statement) == SQLITE_ROW else { return 0 }
    return Int(sqlite3_column_int64(statement, 0))
  }

  private func item(_ statement: OpaquePointer?) throws -> QueueItem {
    let id = String(cString: sqlite3_column_text(statement, 0))
    let bytes = sqlite3_column_blob(statement, 1)
    let size = Int(sqlite3_column_bytes(statement, 1))
    let batch = try decoder.decode(CanonicalBatch.self, from: Data(bytes: bytes!, count: size))
    let state = QueueState(rawValue: String(cString: sqlite3_column_text(statement, 2))) ?? .failed
    let retry =
      sqlite3_column_type(statement, 4) == SQLITE_NULL
      ? nil : Date(timeIntervalSince1970: sqlite3_column_double(statement, 4))
    return QueueItem(
      id: id, batch: batch, state: state, attempts: Int(sqlite3_column_int(statement, 3)),
      nextAttemptAt: retry,
      createdAt: Date(timeIntervalSince1970: sqlite3_column_double(statement, 5)))
  }

  private func transition(
    _ id: String, from: [String], to: String, retryAt: Date?, attempts: Int? = nil
  ) throws {
    let allowed = from.map { "'\($0)'" }.joined(separator: ",")
    var statement: OpaquePointer?
    try prepare(
      "UPDATE queue SET state=?,retry_at=?,attempts=COALESCE(?,attempts),updated_at=? WHERE batch_id=? AND state IN (\(allowed))",
      &statement)
    defer { sqlite3_finalize(statement) }
    bind(to, index: 1, statement: statement)
    if let retryAt {
      sqlite3_bind_double(statement, 2, retryAt.timeIntervalSince1970)
    } else {
      sqlite3_bind_null(statement, 2)
    }
    if let attempts {
      sqlite3_bind_int(statement, 3, Int32(attempts))
    } else {
      sqlite3_bind_null(statement, 3)
    }
    sqlite3_bind_double(statement, 4, Date().timeIntervalSince1970)
    bind(id, index: 5, statement: statement)
    try step(statement)
    guard sqlite3_changes(database) == 1 else {
      throw QueueError.statement("invalid state transition")
    }
  }

  private func execute(_ sql: String) throws {
    if sqlite3_exec(database, sql, nil, nil, nil) != SQLITE_OK {
      throw QueueError.statement(errorMessage)
    }
  }
  private func prepare(_ sql: String, _ statement: inout OpaquePointer?) throws {
    if sqlite3_prepare_v2(database, sql, -1, &statement, nil) != SQLITE_OK {
      throw QueueError.statement(errorMessage)
    }
  }
  private func step(_ statement: OpaquePointer?) throws {
    guard sqlite3_step(statement) == SQLITE_DONE else { throw QueueError.statement(errorMessage) }
  }
  private var errorMessage: String {
    database.flatMap(sqlite3_errmsg).map(String.init(cString:)) ?? "unknown"
  }
  private func bind(_ value: String, index: Int32, statement: OpaquePointer?) {
    sqlite3_bind_text(
      statement, index, value, -1, unsafeBitCast(-1, to: sqlite3_destructor_type.self))
  }
  private func bind(_ value: Data, index: Int32, statement: OpaquePointer?) {
    _ = value.withUnsafeBytes {
      sqlite3_bind_blob(
        statement, index, $0.baseAddress, Int32(value.count),
        unsafeBitCast(-1, to: sqlite3_destructor_type.self))
    }
  }
}
