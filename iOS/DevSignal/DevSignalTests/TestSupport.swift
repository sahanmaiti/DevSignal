import Foundation
import XCTest
@testable import DevSignal

enum TestFixtures {
    static func job(id: String, score: Int = 70) -> Job {
        let json = """
        {"id":\(id),"title":"iOS Engineer","company":"Example","source":"fixture","url":"https://example.invalid/jobs/\(id)","score":\(score),"is_remote":false,"visa_sponsorship":false,"posted_at":"2026-12-17T12:00:00Z","discovered_at":"2026-12-17T12:00:00Z"}
        """
        return try! JSONDecoder().decode(Job.self, from: Data(json.utf8))
    }

    static func page(ids: [String], hasMore: Bool) -> JobsPage {
        let jobs = ids.map { job(id: $0) }
        return JobsPage(jobs: jobs, total: jobs.count, page: 1, perPage: 25, hasMore: hasMore)
    }

    @MainActor
    static func waitUntil(
        file: StaticString = #filePath,
        line: UInt = #line,
        _ predicate: @MainActor () -> Bool
    ) async {
        for _ in 0..<100 {
            if predicate() { return }
            try? await Task.sleep(nanoseconds: 20_000_000)
        }
        XCTFail("timed out", file: file, line: line)
    }
}

final class StubURLProtocol: URLProtocol, @unchecked Sendable {
    nonisolated(unsafe) static var handler: ((URLRequest) throws -> (Int, Data))?
    nonisolated(unsafe) static var lastRequest: URLRequest?

    override class func canInit(with request: URLRequest) -> Bool { true }

    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }

    override func startLoading() {
        guard let handler = Self.handler, let url = request.url else {
            client?.urlProtocol(self, didFailWithError: URLError(.badServerResponse))
            return
        }
        Self.lastRequest = request
        do {
            let (status, body) = try handler(request)
            let response = HTTPURLResponse(
                url: url,
                statusCode: status,
                httpVersion: nil,
                headerFields: ["Content-Type": "application/json"]
            )!
            client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
            client?.urlProtocol(self, didLoad: body)
            client?.urlProtocolDidFinishLoading(self)
        } catch {
            client?.urlProtocol(self, didFailWithError: error)
        }
    }

    override func stopLoading() {}
}

final class HangURLProtocol: URLProtocol, @unchecked Sendable {
    nonisolated(unsafe) static var started = false

    override class func canInit(with request: URLRequest) -> Bool { true }

    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }

    override func startLoading() {
        Self.started = true
    }

    override func stopLoading() {}
}

@MainActor
final class ScriptedClient: APIClientProtocol {
    private var waiters: [CheckedContinuation<JobsPage, Error>] = []

    var waiting: Int { waiters.count }

    func fetchJobs(
        minScore: Int,
        remote: Bool?,
        visa: Bool?,
        source: String?,
        daysFresh: Int,
        page: Int,
        perPage: Int
    ) async throws -> JobsPage {
        try await withCheckedThrowingContinuation { continuation in
            waiters.append(continuation)
        }
    }

    func resume(at index: Int, with page: JobsPage) {
        waiters.remove(at: index).resume(returning: page)
    }

    func fetchJob(id: String) async throws -> Job { throw APIError.notFound }
    func fetchStats() async throws -> DashboardStats { throw APIError.notFound }
    func fetchOutreach(jobId: String) async throws -> OutreachMessage { throw APIError.notFound }
    func fetchOutreachBatch(jobIds: [String]) async throws -> [String: OutreachMessage] { [:] }
    func fetchJobsWithOutreach(page: Int) async throws -> JobsPage {
        JobsPage(jobs: [], total: 0, page: 1, perPage: 20, hasMore: false)
    }
    func applyToJob(jobId: String, stage: String) async throws {}
    func fetchApplications() async throws -> [Application] { [] }
    func updateApplication(applicationId: String, stage: String?, notes: String?) async throws {}
}
