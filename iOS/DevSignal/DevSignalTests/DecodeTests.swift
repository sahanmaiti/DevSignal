import XCTest
@testable import DevSignal

@MainActor
final class DecodeTests: XCTestCase {
    func testGoldenJobKeepsZeroScoreAndFalseRemote() throws {
        let fixture = try fixtureObject()
        let jobData = try JSONSerialization.data(withJSONObject: fixture["job"] as Any)
        let job = try JSONDecoder().decode(Job.self, from: jobData)
        XCTAssertEqual(job.id, "1")
        XCTAssertEqual(job.score, 0)
        XCTAssertEqual(job.isRemote, false)
        XCTAssertEqual(job.visaSponsorship, false)
        XCTAssertNotEqual(job.postedAgoText, "Unknown date")
    }

    func testFractionalTimestampParses() throws {
        let fixture = try fixtureObject()
        let raw = try XCTUnwrap(fixture["fractional_timestamp_for_future_swift_decoder"] as? String)
        let whole = try XCTUnwrap(ISO8601Parsing.date(from: "2026-12-17T12:00:00Z"))
        let fractional = try XCTUnwrap(ISO8601Parsing.date(from: raw))
        XCTAssertEqual(fractional.timeIntervalSince(whole), 0.123, accuracy: 0.001)
        XCTAssertGreaterThan(fractional.timeIntervalSince(whole), 0)

        var job = fixture["job"] as! [String: Any]
        job["posted_at"] = raw
        let jobData = try JSONSerialization.data(withJSONObject: job)
        let decoded = try JSONDecoder().decode(Job.self, from: jobData)
        XCTAssertNotEqual(decoded.postedAgoText, "Unknown date")
    }

    func testOnlyWebListingsOpen() throws {
        func link(_ url: String) throws -> URL? {
            let json = #"{"id":1,"title":"T","company":"C","source":"s","url":"\#(url)"}"#
            return try JSONDecoder().decode(Job.self, from: Data(json.utf8)).listingURL
        }
        XCTAssertNotNil(try link("https://example.invalid/jobs/1"))
        XCTAssertNil(try link("javascript:alert(1)"))
        XCTAssertNil(try link("tel:5550100"))
        XCTAssertNil(try link(""))
    }

    private func fixtureObject() throws -> [String: Any] {
        let url = try XCTUnwrap(Bundle(for: DecodeTests.self).url(forResource: "api_job", withExtension: "json"))
        let data = try Data(contentsOf: url)
        return try XCTUnwrap(JSONSerialization.jsonObject(with: data) as? [String: Any])
    }
}
