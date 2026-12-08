import Foundation

struct HealthAPIClient: NetworkTransporting {
  let baseURL: URL
  let session: URLSession

  init(
    baseURL: URL,
    session: URLSession = HealthAPIClient.privateSession()
  ) {
    self.baseURL = baseURL
    self.session = session
  }

  static func privateSession() -> URLSession {
    let configuration = URLSessionConfiguration.ephemeral
    configuration.httpShouldSetCookies = false
    configuration.httpCookieStorage = nil
    configuration.urlCredentialStorage = nil
    configuration.urlCache = nil
    return URLSession(configuration: configuration, delegate: NoRedirects(), delegateQueue: nil)
  }

  func submit(batch: CanonicalBatch, credential: String) async throws -> BatchAcknowledgement {
    guard batch.synthetic, !batch.records.isEmpty,
      batch.records.allSatisfy({
        $0.sourceApplication == "synthetic.health" && $0.recordID.hasPrefix("synthetic-")
          && $0.metadata.isEmpty
      })
    else { throw APIError.invalidResponse }
    let data = try batch.encoded()
    var request = URLRequest(url: baseURL.appending(path: "api/v1/health/batches"))
    request.httpMethod = "POST"
    request.httpBody = data
    request.timeoutInterval = 30
    request.setValue("application/json", forHTTPHeaderField: "Content-Type")
    request.setValue("Bearer \(credential)", forHTTPHeaderField: "Authorization")
    request.setValue(batch.batchID, forHTTPHeaderField: "Idempotency-Key")
    request.setValue(try batch.checksum(), forHTTPHeaderField: "X-Payload-SHA256")
    return try await decode(request, as: BatchAcknowledgement.self)
  }

  func capabilities(credential: String) async throws -> BackendCapabilities {
    var request = URLRequest(url: baseURL.appending(path: "api/v1/health/capabilities"))
    request.timeoutInterval = 15
    request.setValue("Bearer \(credential)", forHTTPHeaderField: "Authorization")
    return try await decode(request, as: BackendCapabilities.self)
  }

  func verifyReplacement(_ candidate: String, for deviceID: String) async throws
    -> BackendCapabilities
  {
    guard Self.matchesCredential(candidate, deviceID: deviceID) else {
      throw APIError.invalidResponse
    }
    let result = try await capabilities(credential: candidate)
    guard result.syntheticOnly, !result.realHealthkitEnabled,
      result.schemaVersions.contains(AppConfiguration.schemaVersion)
    else { throw APIError.invalidResponse }
    return result
  }

  static func matchesCredential(_ candidate: String, deviceID: String) -> Bool {
    guard let id = UUID(uuidString: deviceID) else { return false }
    let prefix = "dhc_\(id.uuidString.lowercased())_"
    return candidate.hasPrefix(prefix)
      && candidate.dropFirst(prefix.count).wholeMatch(of: /[A-Za-z0-9_-]{32,128}/) != nil
  }

  func probe() async throws {
    guard AppConfiguration.backendURL(baseURL.absoluteString) != nil else {
      throw APIError.invalidResponse
    }
    var request = URLRequest(url: baseURL.appending(path: "api/v1/health/probe"))
    request.timeoutInterval = 8
    request.httpShouldHandleCookies = false
    let (_, response) = try await CollectorNetwork.shared.send(request, using: session)
    guard let http = response as? HTTPURLResponse else { throw APIError.invalidResponse }
    guard http.statusCode == 204 else { throw APIError.status(http.statusCode) }
  }

  func lakeStatus(credential: String) async throws -> LakeStatus {
    var request = URLRequest(url: baseURL.appending(path: "api/v1/health/datasets"))
    request.timeoutInterval = 15
    request.setValue("Bearer \(credential)", forHTTPHeaderField: "Authorization")
    return try await decode(request, as: LakeStatus.self)
  }

  func batchStatus(id: String, credential: String) async throws -> BatchAcknowledgement {
    var request = URLRequest(
      url: baseURL.appending(path: "api/v1/health/batches").appending(
        path: id, directoryHint: .notDirectory))
    request.timeoutInterval = 15
    request.setValue("Bearer \(credential)", forHTTPHeaderField: "Authorization")
    return try await decode(request, as: BatchAcknowledgement.self)
  }

  func enroll(code: String, displayName: String) async throws -> EnrollmentResult {
    var request = URLRequest(url: baseURL.appending(path: "api/v1/health/devices/enroll"))
    request.httpMethod = "POST"
    request.timeoutInterval = 15
    request.setValue("application/json", forHTTPHeaderField: "Content-Type")
    request.httpBody = try JSONEncoder().encode(
      EnrollmentRequest(enrollmentCode: code, displayName: displayName, synthetic: true))
    return try await decode(request, as: EnrollmentResult.self)
  }

  private func decode<T: Decodable>(_ request: URLRequest, as type: T.Type) async throws -> T {
    guard AppConfiguration.backendURL(baseURL.absoluteString) != nil else {
      throw APIError.invalidResponse
    }
    let (data, response) = try await CollectorNetwork.shared.send(request, using: session)
    guard let http = response as? HTTPURLResponse else { throw APIError.invalidResponse }
    if http.statusCode == 429 || http.statusCode == 503,
      let date = Self.retryDeadline(http.value(forHTTPHeaderField: "Retry-After"))
    {
      throw APIError.retryAfter(date)
    }
    if http.statusCode == 429 { throw APIError.retryAfter(Date().addingTimeInterval(60)) }
    guard (200..<300).contains(http.statusCode) else { throw APIError.status(http.statusCode) }
    let decoder = JSONDecoder()
    decoder.dateDecodingStrategy = .custom { decoder in
      let container = try decoder.singleValueContainer()
      let value = try container.decode(String.self)
      let formatter = ISO8601DateFormatter()
      formatter.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
      if let date = formatter.date(from: value) { return date }
      formatter.formatOptions = [.withInternetDateTime]
      if let date = formatter.date(from: value) { return date }
      throw DecodingError.dataCorruptedError(
        in: container, debugDescription: "Invalid server timestamp")
    }
    return try decoder.decode(type, from: data)
  }

  static func retryDeadline(_ value: String?, now: Date = Date()) -> Date? {
    guard let value = value?.trimmingCharacters(in: .whitespaces) else { return nil }
    if let seconds = Int(value), seconds >= 0 { return now.addingTimeInterval(Double(seconds)) }
    let formatter = DateFormatter()
    formatter.locale = Locale(identifier: "en_US_POSIX")
    formatter.timeZone = TimeZone(secondsFromGMT: 0)
    formatter.dateFormat = "EEE',' dd MMM yyyy HH':'mm':'ss 'GMT'"
    return formatter.date(from: value).map { max(now, $0) }
  }
}

struct LakeStatus: Decodable, Sendable {
  let storage: String
  let freshness: [String: Date]
}

final class NoRedirects: NSObject, URLSessionTaskDelegate {
  func urlSession(
    _ session: URLSession,
    task: URLSessionTask,
    willPerformHTTPRedirection response: HTTPURLResponse,
    newRequest request: URLRequest,
    completionHandler: @escaping @Sendable (URLRequest?) -> Void
  ) {
    completionHandler(nil)
  }
}

private struct EnrollmentRequest: Encodable {
  let enrollmentCode: String
  let displayName: String
  let synthetic: Bool
  enum CodingKeys: String, CodingKey {
    case enrollmentCode = "enrollment_code"
    case displayName = "display_name"
    case synthetic
  }
}

struct EnrollmentResult: Decodable, Sendable {
  let deviceID: UUID
  let deviceToken: String
  let credentialExpiresAt: Date
  let datasets: [String]
  let syntheticOnly: Bool
  enum CodingKeys: String, CodingKey {
    case deviceID = "device_id"
    case deviceToken = "device_token"
    case credentialExpiresAt = "credential_expires_at"
    case datasets
    case syntheticOnly = "synthetic_only"
  }
}

enum APIError: LocalizedError {
  case networkBlocked
  case invalidResponse
  case retryAfter(Date)
  case status(Int)
  var errorDescription: String? {
    switch self {
    case .networkBlocked: "Network access is disabled outside Synthetic Mode."
    case .invalidResponse: "The backend returned an invalid response."
    case .retryAfter: "The backend requested a retry delay."
    case .status(let code): "The backend rejected the request (HTTP \(code))."
    }
  }
}
