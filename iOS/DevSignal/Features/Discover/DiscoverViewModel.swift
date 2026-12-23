import Foundation
import Combine

@MainActor
final class DiscoverViewModel: ObservableObject {
    @Published var jobs: [Job] = []
    @Published var isLoading = false
    @Published var isLoadingMore = false
    @Published var errorMessage: String? = nil
    @Published var hasMore = false
    @Published var totalCount = 0
    @Published var cacheStatus: CacheStatus = .live

    @Published var minScore: Int = 0
    @Published var remoteOnly: Bool = false
    @Published var visaOnly: Bool = false
    @Published var daysFresh: Int = 30

    private var currentPage = 1
    private var generation = 0
    private let api: any APIClientProtocol
    private let cache: JobCache
    private let scope: () -> String

    init(
        api: (any APIClientProtocol)? = nil,
        cache: JobCache? = nil,
        scope: (() -> String)? = nil
    ) {
        self.api = api ?? APIClient.shared
        self.cache = cache ?? .shared
        self.scope = scope ?? { AppEnvironment.shared.cacheScope }
    }

    func loadJobs() async {
        generation += 1
        let token = generation
        currentPage = 1
        isLoading = true
        isLoadingMore = false
        errorMessage = nil
        await fetchPage(1, token: token, replacing: true)
        guard token == generation else { return }
        isLoading = false
    }

    func loadNextPage() async {
        guard hasMore, !isLoadingMore, !isLoading else { return }
        let token = generation
        let nextPage = currentPage + 1
        isLoadingMore = true
        await fetchPage(nextPage, token: token, replacing: false)
        guard token == generation else { return }
        isLoadingMore = false
    }

    func refresh() async {
        generation += 1
        let token = generation
        currentPage = 1
        isLoadingMore = false
        await fetchPage(1, token: token, replacing: true)
    }

    func applyFilters(minScore: Int, remoteOnly: Bool, visaOnly: Bool, daysFresh: Int) async {
        self.minScore = minScore
        self.remoteOnly = remoteOnly
        self.visaOnly = visaOnly
        self.daysFresh = daysFresh
        await loadJobs()
    }

    private var query: JobQuery {
        JobQuery(minScore: minScore, remote: remoteOnly, visa: visaOnly, daysFresh: daysFresh)
    }

    private func fetchPage(_ page: Int, token: Int, replacing: Bool) async {
        let activeScope = scope()
        let activeQuery = query
        do {
            let result = try await api.fetchJobs(
                minScore: activeQuery.minScore,
                remote: activeQuery.remote ? true : nil,
                visa: activeQuery.visa ? true : nil,
                source: nil,
                daysFresh: activeQuery.daysFresh,
                page: page,
                perPage: 25
            )
            guard token == generation else { return }
            if replacing {
                jobs = result.jobs
                currentPage = 1
                cache.save(jobs: result.jobs, scope: activeScope, query: activeQuery)
            } else {
                jobs.append(contentsOf: result.jobs)
                currentPage = page
            }
            hasMore = result.hasMore
            totalCount = result.total
            cacheStatus = .live
            errorMessage = nil
        } catch APIError.cancelled {
            return
        } catch APIError.networkUnavailable {
            guard token == generation, replacing else { return }
            applyCache(scope: activeScope, query: activeQuery)
        } catch let apiError as APIError {
            guard token == generation else { return }
            if !replacing { return }
            errorMessage = apiError.errorDescription
        } catch {
            guard token == generation else { return }
            if !replacing { return }
            errorMessage = error.localizedDescription
        }
    }

    private func applyCache(scope: String, query: JobQuery) {
        let cached = cache.loadJobs(scope: scope, query: query)
        guard let cachedAt = cached.cachedAt, !cached.jobs.isEmpty else {
            errorMessage = "No internet connection and no cached data available."
            return
        }
        jobs = cached.jobs
        totalCount = cached.jobs.count
        hasMore = false
        currentPage = 1
        cacheStatus = cached.isStale ? .stale(cachedAt) : .cached(cachedAt)
        errorMessage = nil
    }
}
