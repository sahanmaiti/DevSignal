import SwiftUI

enum ConnectionStoreError: Error {
    case emptyAccount
    case emptyKey
}

@Observable
final class AppEnvironment {
    static let shared = AppEnvironment(keychain: .production)

    private let keychain: KeychainManager

    private(set) var baseURL: String = ""
    private(set) var accountId: String = ""
    private var apiKey: String = ""
    var dataVersion: Int = 0

    var isConfigured: Bool {
        !baseURL.isEmpty && !accountId.isEmpty && !apiKey.isEmpty
    }

    var cacheScope: String {
        CacheScope.make(accountId: accountId, baseURL: baseURL)
    }

    init(keychain: KeychainManager) {
        self.keychain = keychain
        reload()
    }

    func currentAPIKey() -> String {
        apiKey
    }

    func saveCredentials(baseURL: String, apiKey: String, accountId: String) throws {
        let normalized = try ConnectionURL.normalize(baseURL, policy: .current)
        let trimmedKey = apiKey.trimmingCharacters(in: .whitespacesAndNewlines)
        let trimmedAccount = accountId.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmedKey.isEmpty else { throw ConnectionStoreError.emptyKey }
        guard !trimmedAccount.isEmpty else { throw ConnectionStoreError.emptyAccount }

        do {
            try keychain.save(normalized.requestBase, for: .baseURL)
            try keychain.save(trimmedKey, for: .apiKey)
            try keychain.save(trimmedAccount, for: .accountId)
        } catch {
            try? keychain.clearAll()
            reload()
            throw error
        }
        reload()
    }

    func clearCredentials() throws {
        try keychain.clearAll()
        baseURL = ""
        accountId = ""
        apiKey = ""
    }

    func markDataUpdated() {
        dataVersion += 1
    }

    private func reload() {
        baseURL = keychain.load(.baseURL) ?? ""
        accountId = keychain.load(.accountId) ?? ""
        apiKey = keychain.load(.apiKey) ?? ""
    }
}
