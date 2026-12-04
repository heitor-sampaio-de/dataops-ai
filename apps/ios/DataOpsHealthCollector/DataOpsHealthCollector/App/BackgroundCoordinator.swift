import BackgroundTasks
import Foundation

final class BackgroundCoordinator: @unchecked Sendable {
  static let shared = BackgroundCoordinator()
  static let identifier = "com.heitorsampaio.DataOpsHealthCollector.refresh"
  private let lock = NSLock()
  private var storedHandler: (@Sendable () async -> Bool)?

  func setHandler(_ handler: @escaping @Sendable () async -> Bool) {
    lock.withLock { storedHandler = handler }
  }

  func register() {
    BGTaskScheduler.shared.register(forTaskWithIdentifier: Self.identifier, using: nil) {
      [weak self] task in
      guard let refresh = task as? BGAppRefreshTask else {
        task.setTaskCompleted(success: false)
        return
      }
      self?.handle(refresh)
    }
  }

  func schedule() {
    let request = BGAppRefreshTaskRequest(identifier: Self.identifier)
    request.earliestBeginDate = Date(timeIntervalSinceNow: 15 * 60)
    do { try BGTaskScheduler.shared.submit(request) } catch {
      AppLogger.failure("background_schedule")
    }
  }

  func cancel() {
    BGTaskScheduler.shared.cancel(taskRequestWithIdentifier: Self.identifier)
  }

  private func handle(_ task: BGAppRefreshTask) {
    let wrapped = SendableRefreshTask(task)
    let handler = lock.withLock { storedHandler }
    let work = Task { [handler, wrapped] in
      let success = await handler?() ?? false
      wrapped.task.setTaskCompleted(success: success)
    }
    task.expirationHandler = { work.cancel() }
  }
}

private final class SendableRefreshTask: @unchecked Sendable {
  let task: BGAppRefreshTask
  init(_ task: BGAppRefreshTask) { self.task = task }
}
