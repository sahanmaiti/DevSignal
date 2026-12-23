import XCTest
@testable import DevSignal

@MainActor
final class DiscoverRaceTests: XCTestCase {
    func testLateNextPageDoesNotAppendAfterRefresh() async {
        let client = ScriptedClient()
        let cache = JobCache(inMemory: true)
        let viewModel = DiscoverViewModel(
            api: client,
            cache: cache,
            scope: { "user-a|http://127.0.0.1:8000" }
        )

        let first = Task { await viewModel.loadJobs() }
        await TestFixtures.waitUntil { client.waiting == 1 }
        client.resume(at: 0, with: TestFixtures.page(ids: ["1"], hasMore: true))
        await first.value
        XCTAssertEqual(viewModel.jobs.map(\.id), ["1"])
        XCTAssertTrue(viewModel.hasMore)

        let next = Task { await viewModel.loadNextPage() }
        await TestFixtures.waitUntil { client.waiting == 1 }

        let refresh = Task { await viewModel.refresh() }
        await TestFixtures.waitUntil { client.waiting == 2 }
        client.resume(at: 1, with: TestFixtures.page(ids: ["9"], hasMore: false))
        await refresh.value
        XCTAssertEqual(viewModel.jobs.map(\.id), ["9"])

        client.resume(at: 0, with: TestFixtures.page(ids: ["2"], hasMore: false))
        await next.value
        XCTAssertEqual(viewModel.jobs.map(\.id), ["9"])
        XCTAssertFalse(viewModel.hasMore)
    }
}
