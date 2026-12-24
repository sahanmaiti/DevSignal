import XCTest
@testable import DevSignal

@MainActor
final class TrackerTests: XCTestCase {
    func testNotesSurviveALaterMoveFromTheSameSheet() async throws {
        let client = TrackerClient()
        let model = TrackerViewModel(api: client)
        await model.load()
        let opened = try XCTUnwrap(model.applications.first)

        let stored = await model.saveNotes(for: opened, notes: "Call Friday")
        XCTAssertTrue(stored)
        await model.moveCard(opened, to: .interview)

        let card = try XCTUnwrap(model.cards(for: .interview).first)
        XCTAssertEqual(card.notes, "Call Friday")
        XCTAssertTrue(model.cards(for: .applied).isEmpty)
        XCTAssertNil(model.errorMessage)
    }

    func testRejectedChangesAreReportedAndUndone() async throws {
        let client = TrackerClient()
        let model = TrackerViewModel(api: client)
        await model.load()
        let opened = try XCTUnwrap(model.applications.first)
        client.failure = .networkUnavailable

        let stored = await model.saveNotes(for: opened, notes: "Lost")
        XCTAssertFalse(stored)
        await model.moveCard(opened, to: .offer)

        XCTAssertEqual(model.cards(for: .applied).count, 1)
        XCTAssertNil(model.applications.first?.notes)
        XCTAssertNotNil(model.errorMessage)
    }

    func testOutreachHidesWithheldDrafts() async {
        let model = OutreachViewModel(api: TrackerClient())
        await model.load()
        XCTAssertEqual(model.items.map(\.id), ["1"])
    }
}

@MainActor
private final class TrackerClient: APIClientProtocol {
    var failure: APIError?

    func fetchApplications() async throws -> [Application] {
        let json = #"[{"application_id":"a1","job_id":1,"company":"Example","title":"iOS Engineer","stage":"applied"}]"#
        return try JSONDecoder().decode([Application].self, from: Data(json.utf8))
    }

    func updateApplication(applicationId: String, stage: String?, notes: String?) async throws {
        if let failure { throw failure }
    }

    func fetchJobsWithOutreach(page: Int) async throws -> JobsPage {
        TestFixtures.page(ids: ["1", "2"], hasMore: false)
    }

    func fetchOutreachBatch(jobIds: [String]) async throws -> [String: OutreachMessage] {
        func draft(_ id: String, _ text: String?) -> OutreachMessage {
            OutreachMessage(jobId: id, message: text, recruiterName: nil, recruiterEmail: nil, linkedinUrl: nil)
        }
        return ["1": draft("1", "Review before sending."), "2": draft("2", nil)]
    }

    func fetchJobs(
        minScore: Int, remote: Bool?, visa: Bool?, source: String?,
        daysFresh: Int, page: Int, perPage: Int
    ) async throws -> JobsPage { throw APIError.notFound }
    func fetchJob(id: String) async throws -> Job { throw APIError.notFound }
    func fetchStats() async throws -> DashboardStats { throw APIError.notFound }
    func fetchOutreach(jobId: String) async throws -> OutreachMessage { throw APIError.notFound }
    func applyToJob(jobId: String, stage: String) async throws {}
}
