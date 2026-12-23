import XCTest
@testable import DevSignal

@MainActor
final class CacheTests: XCTestCase {
    private let scopeA = "user-a|http://127.0.0.1:8000"
    private let scopeB = "user-b|http://127.0.0.1:8000"
    private let openQuery = JobQuery(minScore: 0, remote: false, visa: false, daysFresh: 30)
    private let remoteQuery = JobQuery(minScore: 0, remote: true, visa: false, daysFresh: 30)

    func testScopesAndQueriesStayIsolated() {
        let cache = JobCache(inMemory: true)
        cache.save(jobs: [TestFixtures.job(id: "1")], scope: scopeA, query: openQuery)
        cache.save(jobs: [TestFixtures.job(id: "2")], scope: scopeB, query: openQuery)
        cache.save(jobs: [TestFixtures.job(id: "3")], scope: scopeA, query: remoteQuery)

        XCTAssertEqual(cache.loadJobs(scope: scopeA, query: openQuery).jobs.map(\.id), ["1"])
        XCTAssertEqual(cache.loadJobs(scope: scopeB, query: openQuery).jobs.map(\.id), ["2"])
        XCTAssertEqual(cache.loadJobs(scope: scopeA, query: remoteQuery).jobs.map(\.id), ["3"])

        cache.purge(scope: scopeA)
        XCTAssertTrue(cache.loadJobs(scope: scopeA, query: openQuery).jobs.isEmpty)
        XCTAssertTrue(cache.loadJobs(scope: scopeA, query: remoteQuery).jobs.isEmpty)
        XCTAssertEqual(cache.loadJobs(scope: scopeB, query: openQuery).jobs.map(\.id), ["2"])
    }

    func testStaleReadKeepsTheOriginalCachedDate() throws {
        let cache = JobCache(inMemory: true)
        let before = Date()
        cache.save(jobs: [TestFixtures.job(id: "1")], scope: scopeA, query: openQuery)
        let later = before.addingTimeInterval(25 * 60 * 60)
        let loaded = cache.loadJobs(scope: scopeA, query: openQuery, now: later)
        XCTAssertTrue(loaded.isStale)
        let cachedAt = try XCTUnwrap(loaded.cachedAt)
        XCTAssertLessThan(abs(cachedAt.timeIntervalSince(before)), 5)
        XCTAssertGreaterThan(later.timeIntervalSince(cachedAt), 24 * 60 * 60)
    }
}
