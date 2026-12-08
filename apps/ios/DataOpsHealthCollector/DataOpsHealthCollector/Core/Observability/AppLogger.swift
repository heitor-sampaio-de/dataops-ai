import OSLog

enum AppLogger {
  enum Failure: String { case sync, backgroundSchedule, observerRegistration, observerStaging }

  private static let sync = Logger(
    subsystem: "com.heitorsampaio.DataOpsHealthCollector", category: "synchronization")
  static func failure(_ category: Failure) {
    sync.error("Operation failed category=\(category.rawValue, privacy: .public)")
  }
}
