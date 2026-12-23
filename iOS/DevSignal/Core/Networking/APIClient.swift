import Foundation

@MainActor
final class APIClient: APIClientProtocol {
    struct AccountIdentity: Decodable, Equatable {
        let id: String
        let email: String
        let plan: String

        private enum CodingKeys: String, CodingKey {
            case id, email, plan
        }

        init(from decoder: Decoder) throws {
            let container = try decoder.container(keyedBy: CodingKeys.self)
            let id = try container.decode(String.self, forKey: .id)
                .trimmingCharacters(in: .whitespacesAndNewlines)
            guard !id.isEmpty else {
                throw DecodingError.dataCorruptedError(
                    forKey: .id,
                    in: container,
                    debugDescription: "Missing account id"
                )
            }
            self.id = id
            self.email = try container.decodeIfPresent(String.self, forKey: .email) ?? ""
            self.plan = try container.decodeIfPresent(String.self, forKey: .plan) ?? ""
        }
    }

    static let shared = APIClient()

    private let session: URLSession
    private let environment: AppEnvironment

    private let decoder: JSONDecoder = {
        let decoder = JSONDecoder()
        decoder.dateDecodingStrategy = .iso8601
        return decoder
    }()

    init(session: URLSession, environment: AppEnvironment) {
        self.session = session
        self.environment = environment
    }

    private convenience init() {
        let configuration = URLSessionConfiguration.ephemeral
        configuration.timeoutIntervalForRequest = 15
        configuration.requestCachePolicy = .reloadIgnoringLocalCacheData
        self.init(session: URLSession(configuration: configuration), environment: .shared)
    }

    /// Confirms a client credential. Does not write the Keychain.
    /// `GET /auth/me` rejects the operator key, so that key cannot be saved.
    func probe(baseURL: String, apiKey: String) async throws -> AccountIdentity {
        let normalized: NormalizedServerURL
        do {
            normalized = try ConnectionURL.normalize(baseURL, policy: .current)
        } catch {
            throw APIError.invalidURL
        }
        let trimmedKey = apiKey.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmedKey.isEmpty else { throw APIError.unauthorized }
        let identity: AccountIdentity = try await fetch(
            path: "/auth/me",
            baseURL: normalized.requestBase,
            apiKey: trimmedKey
        )
        guard !identity.id.isEmpty else {
            throw APIError.decodingFailed("Missing account id")
        }
        return identity
    }

    func fetchJobs(
        minScore: Int = 0,
        remote: Bool? = nil,
        visa: Bool? = nil,
        source: String? = nil,
        daysFresh: Int = 30,
        page: Int = 1,
        perPage: Int = 25
    ) async throws -> JobsPage {
        var queryItems = [
            URLQueryItem(name: "min_score", value: "\(minScore)"),
            URLQueryItem(name: "days_fresh", value: "\(daysFresh)"),
            URLQueryItem(name: "page", value: "\(page)"),
            URLQueryItem(name: "per_page", value: "\(perPage)"),
        ]
        if let remote { queryItems.append(URLQueryItem(name: "remote", value: "\(remote)")) }
        if let visa { queryItems.append(URLQueryItem(name: "visa", value: "\(visa)")) }
        if let source { queryItems.append(URLQueryItem(name: "source", value: source)) }

        var components = URLComponents()
        components.queryItems = queryItems
        let queryString = components.percentEncodedQuery.map { "?\($0)" } ?? ""

        let request = try makeRequest(path: "/jobs\(queryString)")
        let (data, _) = try await perform(request)

        guard let envelope = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else {
            throw APIError.decodingFailed("Response is not a JSON object")
        }

        let total = envelope["total"] as? Int ?? 0
        let responsePage = envelope["page"] as? Int ?? page
        let responsePerPage = envelope["per_page"] as? Int ?? perPage
        let hasMore = envelope["has_more"] as? Bool ?? false

        var jobs: [Job] = []
        if let rawJobs = envelope["jobs"] as? [[String: Any]] {
            var skipped = 0
            for rawJob in rawJobs {
                if let jobData = try? JSONSerialization.data(withJSONObject: rawJob),
                   let job = try? decoder.decode(Job.self, from: jobData) {
                    jobs.append(job)
                } else {
                    skipped += 1
                }
            }
            if skipped > 0 {
                print("APIClient: skipped \(skipped) malformed Job records")
            }
        }

        return JobsPage(
            jobs: jobs,
            total: total,
            page: responsePage,
            perPage: responsePerPage,
            hasMore: hasMore
        )
    }

    func fetchJob(id: String) async throws -> Job {
        try await fetch(path: "/jobs/\(id)")
    }

    func fetchStats() async throws -> DashboardStats {
        try await fetch(path: "/stats")
    }

    func fetchOutreach(jobId: String) async throws -> OutreachMessage {
        try await fetch(path: "/jobs/\(jobId)/outreach")
    }

    func fetchOutreachBatch(jobIds: [String]) async throws -> [String: OutreachMessage] {
        guard !jobIds.isEmpty else { return [:] }

        let ids = jobIds.prefix(50).joined(separator: ",")
        var components = URLComponents()
        components.queryItems = [URLQueryItem(name: "ids", value: ids)]
        let queryString = components.percentEncodedQuery.map { "?\($0)" } ?? ""

        let raw: [String: OutreachBatchItem] = try await fetch(path: "/jobs/outreach\(queryString)")
        return raw.reduce(into: [:]) { dict, pair in
            dict[pair.key] = OutreachMessage(
                jobId: pair.key,
                message: pair.value.message,
                recruiterName: pair.value.recruiterName,
                recruiterEmail: pair.value.recruiterEmail,
                linkedinUrl: pair.value.linkedinUrl
            )
        }
    }

    func fetchJobsWithOutreach(page: Int = 1) async throws -> JobsPage {
        try await fetchJobs(minScore: 45, daysFresh: 90, page: page, perPage: 20)
    }

    func applyToJob(jobId: String, stage: String) async throws {
        let body = try JSONEncoder().encode(["stage": stage])
        try await send(path: "/jobs/\(jobId)/apply", method: "POST", body: body)
    }

    func fetchApplications() async throws -> [Application] {
        try await fetchArray(path: "/applications")
    }

    func updateApplication(
        applicationId: String,
        stage: String? = nil,
        notes: String? = nil
    ) async throws {
        var body: [String: String] = [:]
        if let stage { body["stage"] = stage }
        if let notes { body["notes"] = notes }
        let data = try JSONEncoder().encode(body)
        try await send(path: "/applications/\(applicationId)", method: "PATCH", body: data)
    }

    private func makeRequest(
        path: String,
        method: String = "GET",
        body: Data? = nil,
        baseURL: String? = nil,
        apiKey: String? = nil
    ) throws -> URLRequest {
        let base = baseURL ?? environment.baseURL
        let key = apiKey ?? environment.currentAPIKey()
        guard !base.isEmpty, var components = URLComponents(string: base + path) else {
            throw APIError.invalidURL
        }

        if method == "GET" {
            var items = components.queryItems ?? []
            items.append(URLQueryItem(
                name: "_ts",
                value: "\(Int(Date().timeIntervalSince1970 * 1000))"
            ))
            components.queryItems = items
        }

        guard let url = components.url else { throw APIError.invalidURL }

        var request = URLRequest(url: url)
        request.httpMethod = method
        request.cachePolicy = .reloadIgnoringLocalCacheData
        if !key.isEmpty {
            request.setValue(key, forHTTPHeaderField: "X-API-Key")
        }
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.setValue("no-cache", forHTTPHeaderField: "Cache-Control")
        request.timeoutInterval = 15
        if let body {
            request.httpBody = body
        }
        return request
    }

    private func perform(_ request: URLRequest) async throws -> (Data, HTTPURLResponse) {
        let data: Data
        let response: URLResponse
        do {
            (data, response) = try await session.data(for: request)
        } catch is CancellationError {
            throw APIError.cancelled
        } catch let urlError as URLError {
            if urlError.code == .cancelled {
                throw APIError.cancelled
            }
            if urlError.code == .notConnectedToInternet || urlError.code == .networkConnectionLost {
                throw APIError.networkUnavailable
            }
            throw APIError.unknown(urlError.localizedDescription)
        }

        guard let http = response as? HTTPURLResponse else {
            throw APIError.unknown("Invalid response type")
        }
        switch http.statusCode {
        case 200...299:
            return (data, http)
        case 401:
            throw APIError.unauthorized
        case 403:
            throw APIError.forbidden
        case 404:
            throw APIError.notFound
        case 429:
            throw APIError.rateLimited
        case 500...599:
            throw APIError.serverError(http.statusCode)
        default:
            throw APIError.unknown("HTTP \(http.statusCode)")
        }
    }

    private func fetchArray<T: Decodable>(path: String, method: String = "GET") async throws -> [T] {
        let request = try makeRequest(path: path, method: method)
        let (data, _) = try await perform(request)

        guard let rawArray = try? JSONSerialization.jsonObject(with: data) as? [[String: Any]] else {
            return (try? decoder.decode([T].self, from: data)) ?? []
        }

        var results: [T] = []
        var skipped = 0
        for element in rawArray {
            if let elementData = try? JSONSerialization.data(withJSONObject: element),
               let decoded = try? decoder.decode(T.self, from: elementData) {
                results.append(decoded)
            } else {
                skipped += 1
            }
        }
        if skipped > 0 {
            print("APIClient: skipped \(skipped) malformed \(T.self) records")
        }
        return results
    }

    private func fetch<T: Decodable>(
        path: String,
        method: String = "GET",
        body: Data? = nil,
        baseURL: String? = nil,
        apiKey: String? = nil
    ) async throws -> T {
        let request = try makeRequest(
            path: path,
            method: method,
            body: body,
            baseURL: baseURL,
            apiKey: apiKey
        )
        let (data, _) = try await perform(request)
        do {
            return try decoder.decode(T.self, from: data)
        } catch let decodingError as DecodingError {
            throw APIError.decodingFailed("\(decodingError)")
        }
    }

    @discardableResult
    private func send(path: String, method: String, body: Data? = nil) async throws -> Bool {
        let request = try makeRequest(path: path, method: method, body: body)
        _ = try await perform(request)
        return true
    }
}
