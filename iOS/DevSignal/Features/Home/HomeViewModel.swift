import Foundation
import Combine

@MainActor
final class HomeViewModel: ObservableObject {
    @Published var stats: DashboardStats? = nil
    @Published var topJobs: [Job] = []
    @Published var isLoading = false
    @Published var errorMessage: String? = nil
    @Published var cacheStatus: CacheStatus = .live

    private let api: any APIClientProtocol
    private let cache: JobCache
    private let scope: () -> String
    private var generation = 0

    private static let homeQuery = JobQuery(minScore: 45, remote: false, visa: false, daysFresh: 30)

    init(
        api: (any APIClientProtocol)? = nil,
        cache: JobCache? = nil,
        scope: (() -> String)? = nil
    ) {
        self.api = api ?? APIClient.shared
        self.cache = cache ?? .shared
        self.scope = scope ?? { AppEnvironment.shared.cacheScope }
    }

    func load(force: Bool = false) async {
        if isLoading && !force { return }
        generation += 1
        let token = generation
        isLoading = true
        errorMessage = nil

        let activeScope = scope()
        let query = Self.homeQuery

        do {
            async let statsResult = api.fetchStats()
            async let jobsResult = api.fetchJobs(
                minScore: query.minScore,
                remote: nil,
                visa: nil,
                source: nil,
                daysFresh: query.daysFresh,
                page: 1,
                perPage: 5
            )
            let latestStats = try await statsResult
            let latestJobs = try await jobsResult
            guard token == generation else { return }
            stats = latestStats
            topJobs = latestJobs.jobs
            cacheStatus = .live
            cache.saveStats(latestStats, scope: activeScope)
            cache.save(jobs: latestJobs.jobs, scope: activeScope, query: query)
        } catch APIError.cancelled {
            // Nothing to show. The next load must still be able to start.
        } catch APIError.rateLimited {
            guard token == generation else { return }
            applyCache(scope: activeScope, query: query, otherwise: .rateLimited)
        } catch APIError.networkUnavailable {
            guard token == generation else { return }
            applyCache(scope: activeScope, query: query, otherwise: .networkUnavailable)
        } catch let apiError as APIError {
            guard token == generation else { return }
            errorMessage = apiError.errorDescription
        } catch {
            guard token == generation else { return }
            errorMessage = error.localizedDescription
        }

        guard token == generation else { return }
        isLoading = false
    }

    private func applyCache(scope: String, query: JobQuery, otherwise error: APIError) {
        let cachedJobs = cache.loadJobs(scope: scope, query: query, limit: 5)
        let cachedStats = cache.loadStats(scope: scope)
        let dates = [cachedJobs.cachedAt, cachedStats.cachedAt].compactMap { $0 }
        guard let oldest = dates.min() else {
            errorMessage = error.errorDescription
            return
        }
        if let stats = cachedStats.stats {
            self.stats = stats
        }
        if !cachedJobs.jobs.isEmpty {
            topJobs = cachedJobs.jobs
        }
        let stale = cachedJobs.isStale || cachedStats.isStale
        cacheStatus = stale ? .stale(oldest) : .cached(oldest)
        errorMessage = nil
    }
}
