import Foundation

enum AppConfig {
    /// Suggested server from the Debug plist. Empty in Release. Never a credential.
    static var suggestedBaseURL: String {
        let raw = Bundle.main.object(forInfoDictionaryKey: "DevSignalAPIBaseURL") as? String ?? ""
        return raw.trimmingCharacters(in: .whitespacesAndNewlines)
    }
}

struct ConnectionPolicy: Equatable {
    var allowsInsecureLocalhost: Bool

    static var current: ConnectionPolicy {
        #if DEBUG
        ConnectionPolicy(allowsInsecureLocalhost: true)
        #else
        ConnectionPolicy(allowsInsecureLocalhost: false)
        #endif
    }
}

enum ConnectionURLError: Error, Equatable {
    case empty
    case invalid
    case insecure
}

struct NormalizedServerURL: Equatable {
    /// Base used for requests. No trailing slash, query, or fragment.
    let requestBase: String
    /// Scheme, host, and port. Cache identity uses this, not the API key.
    let origin: String
}

enum ConnectionURL {
    static func normalize(_ raw: String, policy: ConnectionPolicy) throws -> NormalizedServerURL {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { throw ConnectionURLError.empty }
        guard var components = URLComponents(string: trimmed) else { throw ConnectionURLError.invalid }
        guard let scheme = components.scheme?.lowercased(),
              scheme == "http" || scheme == "https" else {
            throw ConnectionURLError.invalid
        }
        guard components.user == nil, components.password == nil else {
            throw ConnectionURLError.invalid
        }
        guard let host = components.host?.lowercased(), !host.isEmpty else {
            throw ConnectionURLError.invalid
        }
        if scheme == "http" {
            let isLoopback = host == "localhost" || host == "127.0.0.1"
            guard policy.allowsInsecureLocalhost && isLoopback else {
                throw ConnectionURLError.insecure
            }
        }

        components.scheme = scheme
        components.host = host
        components.query = nil
        components.fragment = nil
        components.user = nil
        components.password = nil
        var path = components.percentEncodedPath
        if path == "/" {
            path = ""
        } else if path.hasSuffix("/") {
            path.removeLast()
        }
        components.percentEncodedPath = path
        guard let url = components.url else { throw ConnectionURLError.invalid }

        var requestBase = url.absoluteString
        while requestBase.hasSuffix("/") {
            requestBase.removeLast()
        }
        let origin = origin(scheme: scheme, host: host, port: components.port)
        return NormalizedServerURL(requestBase: requestBase, origin: origin)
    }

    static func origin(of storedBase: String) -> String {
        guard let components = URLComponents(string: storedBase),
              let scheme = components.scheme?.lowercased(),
              let host = components.host?.lowercased(),
              !host.isEmpty else {
            return ""
        }
        return origin(scheme: scheme, host: host, port: components.port)
    }

    private static func origin(scheme: String, host: String, port: Int?) -> String {
        var components = URLComponents()
        components.scheme = scheme
        components.host = host
        components.port = port
        return components.string ?? ""
    }
}

enum CacheScope {
    static func make(accountId: String, baseURL: String) -> String {
        let account = accountId.trimmingCharacters(in: .whitespacesAndNewlines)
        let origin = ConnectionURL.origin(of: baseURL)
        guard !account.isEmpty, !origin.isEmpty else { return "" }
        return account + "|" + origin
    }
}
