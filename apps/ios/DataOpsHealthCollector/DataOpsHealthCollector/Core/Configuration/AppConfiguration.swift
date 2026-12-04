import Foundation

struct AppConfiguration: Sendable, Equatable {
  static let defaultBackend = URL(string: "https://localhost:8443/")!
  static let realHealthCollectionEnabled = false
  static let schemaVersion = "1.0"
  static let maxBatchRecords = 250
  static let maxQueueRecords = 50_000

  var backendURL: URL
  var syntheticMode: Bool

  static func backendURL(_ input: String) -> URL? {
    guard let parts = URLComponents(string: input),
      parts.scheme == "https", let host = parts.host, !host.isEmpty,
      parts.user == nil, parts.password == nil, parts.query == nil,
      parts.fragment == nil, parts.path.isEmpty || parts.path == "/"
    else { return nil }
    let name = host.lowercased()
    guard
      name == "localhost" || name == "127.0.0.1"
        || name.wholeMatch(
          of: /^dataops-qualification[.][a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?[.]ts[.]net$/)
          != nil
    else { return nil }
    // Use a separate explicitly configured private endpoint during qualification.
    guard parts.port.map({ (1...65535).contains($0) }) ?? true
    else { return nil }
    return parts.url
  }

  static func load(defaults: UserDefaults = .standard) -> AppConfiguration {
    let url = defaults.string(forKey: "backendURL").flatMap(backendURL)
    return AppConfiguration(backendURL: url ?? defaultBackend, syntheticMode: true)
  }

  func save(defaults: UserDefaults = .standard) {
    defaults.set(backendURL.absoluteString, forKey: "backendURL")
  }
}
