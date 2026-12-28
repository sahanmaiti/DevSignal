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

    func testAnEmptyReplyIsNotABrokenReply() async throws {
        let client = try connectedClient()
        StubURLProtocol.handler = { request in
            (200, Data((request.url?.path == "/applications" ? "[]" : Self.emptyPage).utf8))
        }
        let applications = try await client.fetchApplications()
        let jobs = try await client.fetchJobs().jobs
        XCTAssertTrue(applications.isEmpty)
        XCTAssertTrue(jobs.isEmpty)

        // Showing these as "nothing yet" would hide a server fault.
        for body in ["{}", "null", "<html>", #"[{"unexpected":1}]"#, #"{"jobs":[{"unexpected":1}]}"#] {
            StubURLProtocol.handler = { _ in (200, Data(body.utf8)) }
            await assertUnreadable(body) { _ = try await client.fetchApplications() }
            await assertUnreadable(body) { _ = try await client.fetchJobs() }
        }
    }

    func testEveryScreenReportsAnExpiredKey() async throws {
        let client = try connectedClient()
        StubURLProtocol.handler = { _ in (401, Data(#"{"detail":"Invalid API key."}"#.utf8)) }
        let cache = JobCache(inMemory: true)
        let home = HomeViewModel(api: client, cache: cache, scope: { "user-1" })
        let discover = DiscoverViewModel(api: client, cache: cache, scope: { "user-1" })
        let tracker = TrackerViewModel(api: client)
        let outreach = OutreachViewModel(api: client)
        let analytics = AnalyticsViewModel(api: client)
        await home.load()
        await discover.loadJobs()
        await tracker.load()
        await outreach.load()
        await analytics.load()

        let shown = [home.errorMessage, discover.errorMessage, tracker.errorMessage, outreach.errorMessage, analytics.errorMessage]
        XCTAssertEqual(shown, Array(repeating: APIError.unauthorized.errorDescription, count: 5))
        XCTAssertFalse(home.isLoading || discover.isLoading || tracker.isLoading || outreach.isLoading || analytics.isLoading)
        // Only Disconnect removes a key.
        XCTAssertEqual(keychain.load(.apiKey), "ds_client")
    }

    func testAnUnreachableServerShowsTheLastSavedJobs() async throws {
        let client = try connectedClient()
        let cache = JobCache(inMemory: true)
        StubURLProtocol.handler = Self.homeReply
        let online = HomeViewModel(api: client, cache: cache, scope: { "user-1" })
        await online.load()
        XCTAssertEqual(online.topJobs.map(\.id), ["7"])

        for code in [URLError.Code.notConnectedToInternet, .timedOut, .cannotConnectToHost, .cannotFindHost] {
            StubURLProtocol.handler = { _ in throw URLError(code) }
            let offline = HomeViewModel(api: client, cache: cache, scope: { "user-1" })
            await offline.load()
            XCTAssertEqual(offline.topJobs.map(\.id), ["7"], "\(code)")
            XCTAssertNil(offline.errorMessage, "\(code)")
        }
    }

    func testHomeLoadsAgainAfterACancelledLoad() async throws {
        let client = try connectedClient()
        let home = HomeViewModel(api: client, cache: JobCache(inMemory: true), scope: { "user-1" })
        // Switching tabs during the first load cancels it.
        StubURLProtocol.handler = { _ in throw URLError(.cancelled) }
        await home.load()
        XCTAssertFalse(home.isLoading)
        XCTAssertNil(home.errorMessage)

        StubURLProtocol.handler = Self.homeReply
        await home.load()
        XCTAssertEqual(home.topJobs.map(\.id), ["7"])
    }

    func testErrorTextMatchesTheProblem() {
        XCTAssertFalse(APIError.rateLimited.errorDescription!.localizedCaseInsensitiveContains("pipeline"))
        XCTAssertFalse(APIError.networkUnavailable.errorDescription!.localizedCaseInsensitiveContains("cached"))
        XCTAssertFalse(APIError.decodingFailed("keyNotFound").errorDescription!.contains("keyNotFound"))
    }

    nonisolated private static let emptyPage = #"{"jobs":[],"total":0,"page":1,"per_page":25,"has_more":false}"#

    nonisolated private static func homeReply(_ request: URLRequest) -> (Int, Data) {
        let stats = #"{"total_jobs":1,"avg_score":70.0,"jobs_above_70":1,"applied_count":0,"reply_rate":0.0,"interview_count":0,"pipeline_last_run":null,"score_distribution":[],"top_sources":[]}"#
        let jobs = #"{"jobs":[{"id":7,"title":"iOS Engineer","company":"Example","source":"fixture","url":"https://example.invalid/7","score":70}],"total":1,"page":1,"per_page":5,"has_more":false}"#
        return (200, Data((request.url?.path == "/stats" ? stats : jobs).utf8))
    }

    private func connectedClient() throws -> APIClient {
        try environment.saveCredentials(baseURL: "http://127.0.0.1:8000", apiKey: "ds_client", accountId: "user-1")
        return makeClient()
    }

    private func assertUnreadable(
        _ body: String,
        line: UInt = #line,
        _ call: () async throws -> Void
    ) async {
        do {
            try await call()
            XCTFail("read \(body) as an empty list", line: line)
        } catch APIError.decodingFailed {
        } catch {
            XCTFail("unexpected \(error) for \(body)", line: line)
        }
    }

    private func makeClient(protocolClass: AnyClass = StubURLProtocol.self) -> APIClient {
        let configuration = URLSessionConfiguration.ephemeral
        configuration.protocolClasses = [protocolClass]
        configuration.timeoutIntervalForRequest = 5
        return APIClient(session: URLSession(configuration: configuration), environment: environment)
    }
}
