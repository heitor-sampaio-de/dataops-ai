import Foundation
import Security

actor KeychainStore: DeviceCredentialReading {
  private struct Entry: Codable {
    let token: String
    let expiresAt: Date?
  }

  private let service: String

  init(service: String = "com.heitorsampaio.DataOpsHealthCollector") {
    self.service = service
  }

  private var identity: [String: Any] {
    [
      kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: service,
      kSecAttrAccount as String: "device-credential", kSecAttrSynchronizable as String: false,
    ]
  }

  func saveCredential(_ value: String, expiresAt: Date? = nil) throws {
    guard !value.isEmpty, expiresAt.map({ $0 > Date() }) ?? true else { throw KeychainError.write }
    let data = try JSONEncoder().encode(Entry(token: value, expiresAt: expiresAt))
    let attributes: [String: Any] = [
      kSecValueData as String: data,
      kSecAttrAccessible as String: kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly,
    ]
    let updated = SecItemUpdate(identity as CFDictionary, attributes as CFDictionary)
    if updated == errSecSuccess { return }
    guard updated == errSecItemNotFound,
      SecItemAdd(identity.merging(attributes) { _, new in new } as CFDictionary, nil)
        == errSecSuccess
    else { throw KeychainError.write }
  }

  func credential() throws -> String? {
    var query = identity
    query[kSecReturnData as String] = true
    query[kSecMatchLimit as String] = kSecMatchLimitOne
    var result: CFTypeRef?
    let status = SecItemCopyMatching(query as CFDictionary, &result)
    if status == errSecItemNotFound { return nil }
    guard status == errSecSuccess, let data = result as? Data else { throw KeychainError.read }
    if data.first == UInt8(ascii: "{") {
      guard let entry = try? JSONDecoder().decode(Entry.self, from: data) else {
        throw KeychainError.read
      }
      guard entry.expiresAt.map({ $0 > Date() }) ?? true else { return nil }
      return entry.token
    }
    // Pre-upgrade Keychain entries contain only the token. The server remains authoritative.
    return String(data: data, encoding: .utf8)
  }

  func removeCredential() throws {
    let status = SecItemDelete(identity as CFDictionary)
    guard status == errSecSuccess || status == errSecItemNotFound else { throw KeychainError.write }
  }
}

enum KeychainError: Error { case read, write }
