import Foundation
import Security

enum KeychainKey: String {
    case apiKey = "apiKey"
    case baseURL = "baseURL"
    case accountId = "accountId"
}

enum KeychainError: Error, Equatable {
    case saveFailed(OSStatus)
    case deleteFailed(OSStatus)
    case emptyValue
}

final class KeychainManager {
    static let productionService = "com.sahan.DevSignal"
    static let production = KeychainManager(service: productionService)

    let service: String

    init(service: String) {
        self.service = service
    }

    func save(_ value: String, for key: KeychainKey) throws {
        guard !value.isEmpty, let data = value.data(using: .utf8) else {
            throw KeychainError.emptyValue
        }

        let deleteQuery = baseQuery(for: key)
        SecItemDelete(deleteQuery as CFDictionary)

        var addQuery = deleteQuery
        addQuery[kSecValueData as String] = data
        addQuery[kSecAttrAccessible as String] = kSecAttrAccessibleWhenUnlockedThisDeviceOnly

        let status = SecItemAdd(addQuery as CFDictionary, nil)
        guard status == errSecSuccess else {
            throw KeychainError.saveFailed(status)
        }
    }

    func load(_ key: KeychainKey) -> String? {
        var query = baseQuery(for: key)
        query[kSecReturnData as String] = true
        query[kSecMatchLimit as String] = kSecMatchLimitOne

        var result: AnyObject?
        let status = SecItemCopyMatching(query as CFDictionary, &result)
        guard status == errSecSuccess,
              let data = result as? Data,
              let value = String(data: data, encoding: .utf8),
              !value.isEmpty else {
            return nil
        }
        return value
    }

    func clearAll() throws {
        var failure: OSStatus?
        for key in [KeychainKey.apiKey, .baseURL, .accountId] {
            let status = SecItemDelete(baseQuery(for: key) as CFDictionary)
            if status != errSecSuccess && status != errSecItemNotFound {
                failure = status
            }
        }
        if let failure {
            throw KeychainError.deleteFailed(failure)
        }
    }

    private func baseQuery(for key: KeychainKey) -> [String: Any] {
        [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: key.rawValue,
        ]
    }
}
