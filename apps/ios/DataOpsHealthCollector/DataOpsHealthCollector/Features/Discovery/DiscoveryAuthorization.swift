import SwiftUI

@MainActor
final class DiscoveryAuthorization: ObservableObject {
  enum Phase: Equatable {
    case needsRequest, requesting, completed, failed

    var message: String {
      switch self {
      case .needsRequest: "Tap Connect Apple Health before finding sources."
      case .requesting: "Finish the Apple Health permission prompt to continue."
      case .completed: "Authorization request completed. You can now find sources."
      case .failed:
        "The authorization request failed. Unlock your iPhone and tap Connect Apple Health to retry."
      }
    }
  }

  static let completionKey = "discovery.inventoryAuthorizationRequestCompleted"
  @Published private(set) var phase: Phase
  private let preferences: UserDefaults
  private var requestTask: Task<Void, Never>?

  init(preferences: UserDefaults = .standard) {
    self.preferences = preferences
    phase = preferences.bool(forKey: Self.completionKey) ? .completed : .needsRequest
  }

  var allowsQueries: Bool { phase == .completed }

  @discardableResult
  func request(_ action: @escaping @MainActor () async throws -> Void) -> Task<Void, Never>? {
    guard requestTask == nil else { return nil }
    phase = .requesting
    let task = Task { [weak self] in
      do {
        try await action()
        self?.finish(completed: true)
      } catch {
        self?.finish(completed: false)
      }
    }
    requestTask = task
    return task
  }

  private func finish(completed: Bool) {
    requestTask = nil
    phase = completed ? .completed : .failed
    preferences.set(completed, forKey: Self.completionKey)
  }
}
