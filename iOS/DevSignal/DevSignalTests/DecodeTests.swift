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

    func testUnknownVisaIsNotANo() throws {
        func visa(_ value: String) throws -> Bool? { try job(#""visa_sponsorship":\#(value)"#).visaSponsorship }
        XCTAssertEqual(try visa("true"), true)
        XCTAssertEqual(try visa(#""No""#), false)
        XCTAssertNil(try visa(#""Unknown""#))
        XCTAssertNil(try visa("null"))
    }

    func testBreakdownReadsTheCurrentAndTheFirstScorer() throws {
        let current = try job(#""score_breakdown":{"ios_relevance":30,"remote":20,"experience_match":10,"product_quality":0,"salary":10,"visa":0}"#)
        XCTAssertEqual(
            current.scoreBreakdown?.factors.map(\.name),
            ["iOS Relevance", "Remote", "Experience", "Product", "Salary", "Visa"]
        )
        XCTAssertEqual(current.scoreBreakdown?.factors.map(\.points), [30, 20, 10, 0, 10, 0])

        // Rows scored before the six-factor model still hold these eight keys.
        let first = try job(#""score_breakdown":{"remote_work":20,"visa_sponsorship":15,"swift_match":8,"ios_product":15,"experience_level":5,"salary_mentioned":10,"startup_potential":5,"recency":5}"#)
        let factors = try XCTUnwrap(first.scoreBreakdown?.factors)
        XCTAssertEqual(factors.count, 8)
        XCTAssertEqual(factors.map(\.points).reduce(0, +), 83)
        XCTAssertEqual(factors.map(\.maxPoints).reduce(0, +), 100)

        // The offline cache stores the encoded job.
        let cached = try JSONDecoder().decode(Job.self, from: JSONEncoder().encode(first))
        XCTAssertEqual(cached.scoreBreakdown?.factors.map(\.points), factors.map(\.points))
    }

    func testAnUnreadableBreakdownDoesNotHideTheJob() throws {
        for shape in ["{}", "[]", #""none""#, #"{"remote":"yes"}"#] {
            let decoded = try job(#""score_breakdown":\#(shape)"#)
            XCTAssertEqual(decoded.id, "1", shape)
            XCTAssertEqual(decoded.scoreBreakdown?.factors.count, 0, shape)
        }
    }

    private func job(_ field: String) throws -> Job {
        let json = #"{"id":1,"title":"T","company":"C","source":"s","url":"https://example.invalid/1",\#(field)}"#
        return try JSONDecoder().decode(Job.self, from: Data(json.utf8))
    }

    private func fixtureObject() throws -> [String: Any] {
        let url = try XCTUnwrap(Bundle(for: DecodeTests.self).url(forResource: "api_job", withExtension: "json"))
        let data = try Data(contentsOf: url)
        return try XCTUnwrap(JSONSerialization.jsonObject(with: data) as? [String: Any])
    }
}
