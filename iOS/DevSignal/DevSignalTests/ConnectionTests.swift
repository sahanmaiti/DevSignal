import XCTest
@testable import DevSignal

@MainActor
final class ConnectionTests: XCTestCase {
    private var keychain: KeychainManager!
    private var environment: AppEnvironment!

    override func setUp() async throws {
        keychain = KeychainManager(service: "com.sahan.DevSignal.tests.\(UUID().uuidString)")
        environment = AppEnvironment(keychain: keychain)
        StubURLProtocol.handler = nil
        StubURLProtocol.lastRequest = nil
        HangURLProtocol.started = false
    }

    override func tearDown() async throws {
        StubURLProtocol.handler = nil
        try? keychain.clearAll()
    }

    func testURLPolicy() throws {
        let release = ConnectionPolicy(allowsInsecureLocalhost: false)
        let debug = ConnectionPolicy(allowsInsecureLocalhost: true)

        XCTAssertThrowsError(try ConnectionURL.normalize("http://127.0.0.1:8000", policy: release)) { error in
            XCTAssertEqual(error as? ConnectionURLError, .insecure)
        }
        XCTAssertThrowsError(try ConnectionURL.normalize("http://example.com", policy: release))
        let secure = try ConnectionURL.normalize("https://example.com/", policy: release)
        XCTAssertEqual(secure.requestBase, "https://example.com")
        XCTAssertEqual(secure.origin, "https://example.com")

        let local = try ConnectionURL.normalize("http://127.0.0.1:8000/", policy: debug)
        XCTAssertEqual(local.requestBase, "http://127.0.0.1:8000")
        XCTAssertEqual(local.origin, "http://127.0.0.1:8000")
        let localhost = try ConnectionURL.normalize("http://localhost:8000", policy: debug)
        XCTAssertEqual(localhost.origin, "http://localhost:8000")
        XCTAssertThrowsError(try ConnectionURL.normalize("http://example.com", policy: debug)) { error in
            XCTAssertEqual(error as? ConnectionURLError, .insecure)
        }
        XCTAssertThrowsError(try ConnectionURL.normalize("http://user:pass@127.0.0.1:8000", policy: debug)) { error in
            XCTAssertEqual(error as? ConnectionURLError, .invalid)
        }
        XCTAssertThrowsError(try ConnectionURL.normalize("   ", policy: debug)) { error in
            XCTAssertEqual(error as? ConnectionURLError, .empty)
        }
        XCTAssertThrowsError(try ConnectionURL.normalize("ftp://127.0.0.1", policy: debug))

        let withPath = try ConnectionURL.normalize("http://127.0.0.1:8000/api/", policy: debug)
        XCTAssertEqual(withPath.requestBase, "http://127.0.0.1:8000/api")
        XCTAssertEqual(withPath.origin, "http://127.0.0.1:8000")
    }

    func testProbeSuccessDoesNotSaveUntilCommit() async throws {
        StubURLProtocol.handler = { request in
            let body = Data(#"{"id":"user-1","email":"a@example.com","plan":"pilot"}"#.utf8)
            return (200, body)
        }
        let client = makeClient()
        let account = try await client.probe(baseURL: "http://127.0.0.1:8000", apiKey: "ds_client")
        XCTAssertEqual(account.id, "user-1")
        XCTAssertEqual(StubURLProtocol.lastRequest?.value(forHTTPHeaderField: "X-API-Key"), "ds_client")
        XCTAssertTrue(StubURLProtocol.lastRequest?.url?.path.hasSuffix("/auth/me") == true)
        XCTAssertNil(keychain.load(.apiKey))
        XCTAssertFalse(environment.isConfigured)

        try environment.saveCredentials(
            baseURL: "http://127.0.0.1:8000/",
            apiKey: "ds_client",
            accountId: account.id
        )
        XCTAssertTrue(environment.isConfigured)
        XCTAssertEqual(keychain.load(.apiKey), "ds_client")
        XCTAssertEqual(keychain.load(.accountId), "user-1")
        XCTAssertEqual(keychain.load(.baseURL), "http://127.0.0.1:8000")
        XCTAssertEqual(environment.cacheScope, "user-1|http://127.0.0.1:8000")
    }

    func testRejectedAndOfflineProbesLeaveKeychainEmpty() async {
        let client = makeClient()
        StubURLProtocol.handler = { _ in (401, Data(#"{"detail":"Authentication required."}"#.utf8)) }
        do {
            _ = try await client.probe(baseURL: "http://127.0.0.1:8000", apiKey: "operator-key")
            XCTFail("expected rejection")
        } catch APIError.unauthorized {
        } catch {
            XCTFail("unexpected \(error)")
        }
        XCTAssertNil(keychain.load(.apiKey))
        XCTAssertFalse(environment.isConfigured)

        StubURLProtocol.handler = { _ in throw URLError(.notConnectedToInternet) }
        do {
            _ = try await client.probe(baseURL: "http://127.0.0.1:8000", apiKey: "ds_client")
            XCTFail("expected offline")
        } catch APIError.networkUnavailable {
        } catch {
            XCTFail("unexpected \(error)")
        }
        XCTAssertNil(keychain.load(.apiKey))
        XCTAssertNil(keychain.load(.accountId))
    }

    func testCancellingProbeThrowsAndSavesNothing() async {
        let client = makeClient(protocolClass: HangURLProtocol.self)
        let task = Task { try await client.probe(baseURL: "http://127.0.0.1:8000", apiKey: "ds_client") }
        await TestFixtures.waitUntil { HangURLProtocol.started }
        task.cancel()
        do {
            _ = try await task.value
            XCTFail("expected cancellation")
        } catch APIError.cancelled {
        } catch is CancellationError {
        } catch {
            XCTFail("unexpected \(error)")
        }
        XCTAssertNil(keychain.load(.apiKey))
        XCTAssertFalse(environment.isConfigured)
    }

    func testDisconnectClearsKeychain() async throws {
        try environment.saveCredentials(
            baseURL: "http://127.0.0.1:8000",
            apiKey: "ds_client",
            accountId: "user-1"
        )
        try environment.clearCredentials()
        XCTAssertFalse(environment.isConfigured)
        XCTAssertNil(keychain.load(.apiKey))
        XCTAssertNil(keychain.load(.baseURL))
        XCTAssertNil(keychain.load(.accountId))
    }

    func testAppBinaryHasNoCompiledKey() throws {
        let executable = try XCTUnwrap(Bundle.main.executableURL)
        let bytes = try Data(contentsOf: executable)
        XCTAssertNil(bytes.range(of: Data("PLACEHOLDER_API_KEY".utf8)))
        XCTAssertNil(bytes.range(of: Data("PLACEHOLDER.duckdns.org".utf8)))
    }

    private func makeClient(protocolClass: AnyClass = StubURLProtocol.self) -> APIClient {
        let configuration = URLSessionConfiguration.ephemeral
        configuration.protocolClasses = [protocolClass]
        configuration.timeoutIntervalForRequest = 5
        return APIClient(session: URLSession(configuration: configuration), environment: environment)
    }
}
