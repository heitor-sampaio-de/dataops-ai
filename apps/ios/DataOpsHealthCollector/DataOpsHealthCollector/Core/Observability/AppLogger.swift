import OSLog

enum AppLogger {
  static let sync = Logger(
    subsystem: "com.heitorsampaio.DataOpsHealthCollector", category: "synchronization")
  static func failure(_ category: String) {
    sync.error("Operation failed category=\(category, privacy: .public)")
  }
}
