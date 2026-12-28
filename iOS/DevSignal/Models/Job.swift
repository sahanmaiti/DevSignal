// PURPOSE:
//   The Swift representation of a job returned by GET /jobs and GET /jobs/{id}.
//   Every property name matches the JSON key your FastAPI returns exactly.
//
// CODABLE:
//   Adding ": Codable" to a struct means Swift can automatically:
//     - Decode JSON → Job  (when you receive data from the API)
//     - Encode Job → JSON  (if you ever need to send one back)
//
// IDENTIFIABLE:
//   Adding ": Identifiable" means SwiftUI's ForEach can use this type
//   directly. It requires an `id` property — which we already have.
//
// OPTIONAL PROPERTIES (marked with ?):
//   Some fields may be null in the JSON (e.g. visa_sponsorship might not
//   be known for every job). We mark those as optional with ?.
//   Swift will set them to nil if the JSON has null or the key is missing.
//
// CodingKeys:
//   Your API returns snake_case keys (is_remote, posted_at).
//   Swift conventionally uses camelCase (isRemote, postedAt).
//   CodingKeys is an enum that maps between the two.

import Foundation

struct Job: Codable, Identifiable {
    
    // id is stored as Int in Postgres but we keep it as String in Swift
    // so all URL building (  /jobs/\(job.id)  ) works without changes.
    // The custom init below handles the conversion transparently.
    
    // ── Core fields ───────────────────────────────────────────────────────
    let id: String
    let title: String?
    let company: String?
    let source: String
    let url: String
    
    // ── AI Score ──────────────────────────────────────────────────────────
    let score: Int?
    let scoreBreakdown: ScoreBreakdown?
    let scoreExplanation: String?
    
    // ── Job attributes ────────────────────────────────────────────────────
    let isRemote: Bool?
    let visaSponsorship: Bool?
    let isIosProduct: Bool?
    let experienceRequired: String?
    let location: String?
    let salary: String?
    
    // ── Timestamps ────────────────────────────────────────────────────────
    let postedAt: String?     // ISO 8601 string — we parse it when needed
    let discoveredAt: String?
    
    // ── Application tracking ──────────────────────────────────────────────
    let applicationStatus: String?
    
    // ── CodingKeys: maps Swift camelCase → JSON snake_case ────────────────
    // Every property that differs between Swift name and JSON key needs
    // an entry here. Properties with the same name (id, title, company,
    // source, url, score, location, salary) don't need one.
    enum CodingKeys: String, CodingKey {
        case id, title, company, source, url
        case score, location, salary
        case scoreBreakdown     = "score_breakdown"
        case scoreExplanation   = "score_explanation"
        case isRemote           = "is_remote"
        case visaSponsorship    = "visa_sponsorship"
        case isIosProduct       = "is_ios_product"
        case experienceRequired = "experience_required"
        case postedAt           = "posted_at"
        case discoveredAt       = "discovered_at"
        case applicationStatus  = "application_status"
        }
    
    // Custom decoder: id can be either Int or String in the JSON.
        // Postgres integer primary keys come back as JSON numbers.
        // We convert to String here so every other part of the app
        // treats id as a String — no changes needed anywhere else.
    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)

        // id: handle both Int and String from DB
        if let stringId = try? c.decode(String.self, forKey: .id) {
            id = stringId
        } else {
            let intId = try c.decode(Int.self, forKey: .id)
            id = "\(intId)"
        }

        title   = try c.decode(String.self, forKey: .title)
        company = try c.decode(String.self, forKey: .company)
        source  = try c.decode(String.self, forKey: .source)
        url     = try c.decode(String.self, forKey: .url)

        score             = try c.decodeIfPresent(Int.self,            forKey: .score)
        scoreBreakdown    = try c.decodeIfPresent(ScoreBreakdown.self, forKey: .scoreBreakdown)
        scoreExplanation  = try c.decodeIfPresent(String.self,         forKey: .scoreExplanation)
        experienceRequired = try c.decodeIfPresent(String.self,        forKey: .experienceRequired)
        location          = try c.decodeIfPresent(String.self,         forKey: .location)
        salary            = try c.decodeIfPresent(String.self,         forKey: .salary)
        postedAt          = try c.decodeIfPresent(String.self,         forKey: .postedAt)
        discoveredAt      = try c.decodeIfPresent(String.self,         forKey: .discoveredAt)
        applicationStatus = try c.decodeIfPresent(String.self,         forKey: .applicationStatus)
        isIosProduct      = try c.decodeIfPresent(Bool.self,           forKey: .isIosProduct)

        // The API sends true, false or null. Older servers sent "Yes"/"No"/"Unknown".
        isRemote = Self.decodeBoolOrString(c, forKey: .isRemote)
        visaSponsorship = Self.decodeBoolOrString(c, forKey: .visaSponsorship)
    }

    func encode(to encoder: Encoder) throws {
        var container = encoder.container(keyedBy: CodingKeys.self)
        if let intId = Int(id) {
            try container.encode(intId, forKey: .id)
        } else {
            try container.encode(id, forKey: .id)
        }
        try container.encodeIfPresent(title, forKey: .title)
        try container.encodeIfPresent(company, forKey: .company)
        try container.encode(source, forKey: .source)
        try container.encode(url, forKey: .url)
        try container.encodeIfPresent(score, forKey: .score)
        try container.encodeIfPresent(scoreBreakdown, forKey: .scoreBreakdown)
        try container.encodeIfPresent(scoreExplanation, forKey: .scoreExplanation)
        try container.encodeIfPresent(isRemote, forKey: .isRemote)
        try container.encodeIfPresent(visaSponsorship, forKey: .visaSponsorship)
        try container.encodeIfPresent(isIosProduct, forKey: .isIosProduct)
        try container.encodeIfPresent(experienceRequired, forKey: .experienceRequired)
        try container.encodeIfPresent(location, forKey: .location)
        try container.encodeIfPresent(salary, forKey: .salary)
        try container.encodeIfPresent(postedAt, forKey: .postedAt)
        try container.encodeIfPresent(discoveredAt, forKey: .discoveredAt)
        try container.encodeIfPresent(applicationStatus, forKey: .applicationStatus)
    }

    // Helper: tries Bool first, then interprets "Yes"/"yes"/"true"/"1" as true
    private static func decodeBoolOrString(
        _ c: KeyedDecodingContainer<CodingKeys>,
        forKey key: CodingKeys
    ) -> Bool? {
        // Try native Bool first
        if let b = try? c.decodeIfPresent(Bool.self, forKey: key) {
            return b
        }
        // Fall back to string interpretation
        if let s = try? c.decodeIfPresent(String.self, forKey: key) {
            switch s.lowercased() {
            case "yes", "true", "1": return true
            case "no", "false", "0": return false
            default: return nil
            }
        }
        return nil
    }
    
    // ── Computed helpers (not from JSON — derived in Swift) ───────────────
    
    // Safe score with fallback to 0
    var displayScore: Int { score ?? 0 }
    
    // The feed supplies this address, so only web links are opened.
    var listingURL: URL? {
        guard let parsed = URL(string: url),
              ["http", "https"].contains(parsed.scheme?.lowercased() ?? ""),
              parsed.host != nil else { return nil }
        return parsed
    }

    // Short source name for display
    var sourceDisplay: String { Self.sourceName(source) }

    static func sourceName(_ source: String) -> String {
        switch source.lowercased() {
        case "remoteok":       return "RemoteOK"
        case "hackernews":     return "HN"
        case "yc":             return "YC"
        case "remotive":       return "Remotive"
        case "himalayas":      return "Himalayas"
        case "weworkremotely": return "WWR"
        case "wellfound":      return "Wellfound"
        default:               return source.capitalized
        }
    }
    
    // Human-readable "posted X days ago" string
    var postedAgoText: String {
        guard let postedAt,
              let date = ISO8601Parsing.date(from: postedAt) else {
            return "Unknown date"
        }
        let days = Calendar.current.dateComponents([.day], from: date, to: Date()).day ?? 0
        switch days {
        case 0:  return "Today"
        case 1:  return "Yesterday"
        default: return "\(days)d ago"
        }
    }

    // Normalized title for UI. Falls back to parsing the URL when APIs send placeholders.
    var displayTitle: String {
        if let title {
            let trimmed = title.trimmingCharacters(in: .whitespacesAndNewlines)
            let normalized = trimmed.lowercased()
            if !trimmed.isEmpty && normalized != "untitled job" && normalized != "untitled" {
                return trimmed
            }
        }

        if let derived = deriveTitleFromURL() {
            return derived
        }

        return "Role"
    }
    
    // Whether this job has been applied to
    var isApplied: Bool {
        applicationStatus != nil && applicationStatus != ""
    }

    private func deriveTitleFromURL() -> String? {
        guard let parsedURL = URL(string: url) else { return nil }
        let rawSlug = parsedURL.lastPathComponent
        guard !rawSlug.isEmpty else { return nil }

        var pieces = rawSlug.split(separator: "-").map(String.init)
        guard !pieces.isEmpty else { return nil }

        // Remove likely opaque trailing token.
        if let last = pieces.last,
           last.count >= 7,
           last.range(of: "^[A-Za-z0-9]+$", options: .regularExpression) != nil {
            pieces.removeLast()
        }

        // Remove company prefix if the slug starts with company words.
        if let company {
            let companyTokens = company
                .lowercased()
                .split(whereSeparator: { !$0.isLetter && !$0.isNumber })
                .map(String.init)

            var matchCount = 0
            while matchCount < companyTokens.count &&
                    matchCount < pieces.count &&
                    pieces[matchCount].lowercased() == companyTokens[matchCount] {
                matchCount += 1
            }
            if matchCount > 0 && matchCount < pieces.count {
                pieces.removeFirst(matchCount)
            }
        }

        let candidate = pieces.joined(separator: " ").trimmingCharacters(in: .whitespacesAndNewlines)
        guard !candidate.isEmpty else { return nil }
        return candidate.capitalized
    }
}

// ── ScoreBreakdown ────────────────────────────────────────────────────────

/// Points per factor. Only the factors in the job's own breakdown are listed, so a
/// job scored under the first scoring model is not shown as six zeros.
struct ScoreBreakdown: Codable {
    typealias Factor = (name: String, points: Int, maxPoints: Int)

    private let points: [String: Int]

    private static let known: [(key: String, name: String, maxPoints: Int)] = [
        // Matches VALID_VALUES in run_scorer.py.
        ("ios_relevance",     "iOS Relevance", 30),
        ("remote",            "Remote",        20),
        ("experience_match",  "Experience",    20),
        ("product_quality",   "Product",       15),
        ("salary",            "Salary",        10),
        ("visa",              "Visa",           5),
        // First scoring model. Stored jobs still use it.
        ("remote_work",       "Remote",        20),
        ("visa_sponsorship",  "Visa",          15),
        ("swift_match",       "Swift",         15),
        ("ios_product",       "iOS Product",   15),
        ("experience_level",  "Experience",    10),
        ("salary_mentioned",  "Salary",        10),
        ("startup_potential", "Startup",       10),
        ("recency",           "Recency",        5),
    ]

    var factors: [Factor] {
        Self.known.compactMap { factor in
            points[factor.key].map { (factor.name, $0, factor.maxPoints) }
        }
    }

    // The score is extra detail, so an odd shape must not hide the job.
    init(from decoder: Decoder) throws {
        let container = try? decoder.container(keyedBy: AnyKey.self)
        points = (container?.allKeys ?? []).reduce(into: [:]) { result, key in
            result[key.stringValue] = try? container?.decode(Int.self, forKey: key)
        }
    }

    func encode(to encoder: Encoder) throws {
        var container = encoder.singleValueContainer()
        try container.encode(points)
    }

    private struct AnyKey: CodingKey {
        let stringValue: String
        let intValue: Int? = nil
        init(stringValue: String) { self.stringValue = stringValue }
        init?(intValue: Int) { nil }
    }
}
