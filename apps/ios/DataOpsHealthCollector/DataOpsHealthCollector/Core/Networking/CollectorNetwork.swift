import Foundation

enum CollectorMode: String {
  case synthetic, discovery, production

  var allowsNetwork: Bool { self == .synthetic }

  static var saved: Self {
    guard let stored = UserDefaults.standard.string(forKey: "collector-mode") else {
      return .synthetic
    }
    return Self(rawValue: stored) ?? .production
  }
}

actor CollectorNetwork {
  static let shared = CollectorNetwork(mode: CollectorMode.saved)
  private var mode: CollectorMode
  private var requests: [UUID: Task<(Data, URLResponse), Error>] = [:]

  init(mode: CollectorMode) { self.mode = mode }

  func changeMode(_ next: CollectorMode) async {
    mode = next
    guard !next.allowsNetwork else { return }
    let active = Array(requests.values)
    for request in active { request.cancel() }
    for request in active { _ = await request.result }
  }

  func send(_ request: URLRequest, using session: URLSession) async throws -> (Data, URLResponse) {
    guard mode.allowsNetwork else { throw APIError.networkBlocked }
    try Task.checkCancellation()
    let id = UUID()
    let task = Task { try await session.data(for: request) }
    requests[id] = task
    defer { requests.removeValue(forKey: id) }
    return try await withTaskCancellationHandler {
      try await task.value
    } onCancel: {
      task.cancel()
    }
  }
}
