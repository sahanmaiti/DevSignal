import Foundation
import SwiftData

struct JobQuery: Equatable {
    var minScore: Int
    var remote: Bool
    var visa: Bool
    var daysFresh: Int

    var key: String {
        "min=\(minScore)|remote=\(remote)|visa=\(visa)|days=\(daysFresh)"
    }
}

struct CachedJobRead {
    var jobs: [Job]
    var cachedAt: Date?
    var isStale: Bool
}

struct CachedStatsRead {
    var stats: DashboardStats?
    var cachedAt: Date?
    var isStale: Bool
}

@Model
final class CachedJob {
    @Attribute(.unique) var rowId: String
    var scope: String
    var queryKey: String
    var jobId: String
    var jsonData: Data
    var score: Int
    var cachedAt: Date

    init(scope: String, queryKey: String, job: Job, jsonData: Data, cachedAt: Date) {
        self.rowId = scope + "\u{1e}" + queryKey + "\u{1e}" + job.id
        self.scope = scope
        self.queryKey = queryKey
        self.jobId = job.id
        self.jsonData = jsonData
        self.score = job.displayScore
        self.cachedAt = cachedAt
    }
}

@Model
final class CachedStats {
    @Attribute(.unique) var scope: String
    var jsonData: Data
    var cachedAt: Date

    init(scope: String, jsonData: Data, cachedAt: Date) {
        self.scope = scope
        self.jsonData = jsonData
        self.cachedAt = cachedAt
    }
}

/// The shortlist. It lives only on this device, so disconnecting keeps it.
@Model
final class SavedJob {
    @Attribute(.unique) var rowId: String
    var scope: String
    var jsonData: Data
    var savedAt: Date

    init(scope: String, jobId: String, jsonData: Data) {
        self.rowId = Self.rowId(scope: scope, jobId: jobId)
        self.scope = scope
        self.jsonData = jsonData
        self.savedAt = Date()
    }

    static func rowId(scope: String, jobId: String) -> String {
        scope + "\u{1e}" + jobId
    }
}

@MainActor
final class JobCache {
    static let shared = JobCache(inMemory: false)

    private var container: ModelContainer?
    private let ttl: TimeInterval = 24 * 60 * 60

    init(inMemory: Bool, url: URL? = nil) {
        do {
            let schema = Schema([CachedJob.self, CachedStats.self, SavedJob.self])
            let configuration: ModelConfiguration
            if inMemory {
                configuration = ModelConfiguration(
                    UUID().uuidString,
                    schema: schema,
                    isStoredInMemoryOnly: true,
                    cloudKitDatabase: .none
                )
            } else {
                let url = try url ?? Self.storeURL()
                configuration = ModelConfiguration(schema: schema, url: url, cloudKitDatabase: .none)
            }
            container = try ModelContainer(for: schema, configurations: configuration)
        } catch {
            print("JobCache: SwiftData init failed: \(error). Offline cache disabled.")
        }
    }

    func save(jobs: [Job], scope: String, query: JobQuery) {
        guard let container, !scope.isEmpty else { return }
        let context = ModelContext(container)
        let queryKey = query.key
        deleteJobs(scope: scope, queryKey: queryKey, context: context)

        let encoder = JSONEncoder()
        let cachedAt = Date()
        for job in jobs {
            guard let data = try? encoder.encode(job) else { continue }
            context.insert(CachedJob(
                scope: scope,
                queryKey: queryKey,
                job: job,
                jsonData: data,
                cachedAt: cachedAt
            ))
        }
        try? context.save()
    }

    func saveStats(_ stats: DashboardStats, scope: String) {
        guard let container,
              !scope.isEmpty,
              let data = try? JSONEncoder().encode(stats) else { return }
        let context = ModelContext(container)
        deleteStats(scope: scope, context: context)
        context.insert(CachedStats(scope: scope, jsonData: data, cachedAt: Date()))
        try? context.save()
    }

    func loadJobs(
        scope: String,
        query: JobQuery,
        limit: Int = 25,
        now: Date = Date()
    ) -> CachedJobRead {
        guard let container, !scope.isEmpty else {
            return CachedJobRead(jobs: [], cachedAt: nil, isStale: false)
        }
        let context = ModelContext(container)
        let queryKey = query.key
        let predicate = #Predicate<CachedJob> { row in
            row.scope == scope && row.queryKey == queryKey
        }
        guard let rows = try? context.fetch(FetchDescriptor(predicate: predicate)),
              !rows.isEmpty else {
            return CachedJobRead(jobs: [], cachedAt: nil, isStale: false)
        }

        let decoder = JSONDecoder()
        let jobs = rows
            .sorted { $0.score > $1.score }
            .prefix(limit)
            .compactMap { row -> Job? in
                try? decoder.decode(Job.self, from: row.jsonData)
            }
        let cachedAt = rows.map(\.cachedAt).min()
        let isStale = cachedAt.map { now.timeIntervalSince($0) > ttl } ?? false
        return CachedJobRead(jobs: jobs, cachedAt: cachedAt, isStale: isStale)
    }

    func loadStats(scope: String, now: Date = Date()) -> CachedStatsRead {
        guard let container, !scope.isEmpty else {
            return CachedStatsRead(stats: nil, cachedAt: nil, isStale: false)
        }
        let context = ModelContext(container)
        let predicate = #Predicate<CachedStats> { $0.scope == scope }
        guard let row = try? context.fetch(FetchDescriptor(predicate: predicate)).first,
              let stats = try? JSONDecoder().decode(DashboardStats.self, from: row.jsonData) else {
            return CachedStatsRead(stats: nil, cachedAt: nil, isStale: false)
        }
        let isStale = now.timeIntervalSince(row.cachedAt) > ttl
        return CachedStatsRead(stats: stats, cachedAt: row.cachedAt, isStale: isStale)
    }

    func isSaved(jobId: String, scope: String) -> Bool {
        guard let container else { return false }
        return savedRow(jobId: jobId, scope: scope, context: ModelContext(container)) != nil
    }

    /// Returns whether the job is saved afterwards, so a failed write is not shown as a success.
    func setSaved(_ saved: Bool, job: Job, scope: String) -> Bool {
        guard let container, !scope.isEmpty else { return false }
        let context = ModelContext(container)
        let row = savedRow(jobId: job.id, scope: scope, context: context)
        if saved, row == nil, let data = try? JSONEncoder().encode(job) {
            context.insert(SavedJob(scope: scope, jobId: job.id, jsonData: data))
        } else if !saved, let row {
            context.delete(row)
        }
        try? context.save()
        return isSaved(jobId: job.id, scope: scope)
    }

    func savedJobs(scope: String) -> [Job] {
        guard let container, !scope.isEmpty else { return [] }
        let descriptor = FetchDescriptor<SavedJob>(
            predicate: #Predicate { $0.scope == scope },
            sortBy: [SortDescriptor(\.savedAt, order: .reverse)]
        )
        let rows = (try? ModelContext(container).fetch(descriptor)) ?? []
        return rows.compactMap { try? JSONDecoder().decode(Job.self, from: $0.jsonData) }
    }

    private func savedRow(jobId: String, scope: String, context: ModelContext) -> SavedJob? {
        let rowId = SavedJob.rowId(scope: scope, jobId: jobId)
        return try? context.fetch(FetchDescriptor<SavedJob>(predicate: #Predicate { $0.rowId == rowId })).first
    }

    func purge(scope: String) {
        guard let container, !scope.isEmpty else { return }
        let context = ModelContext(container)
        deleteJobs(scope: scope, queryKey: nil, context: context)
        deleteStats(scope: scope, context: context)
        try? context.save()
    }

    private func deleteJobs(scope: String, queryKey: String?, context: ModelContext) {
        let predicate = #Predicate<CachedJob> { $0.scope == scope }
        let rows = try? context.fetch(FetchDescriptor(predicate: predicate))
        rows?
            .filter { queryKey == nil || $0.queryKey == queryKey }
            .forEach { context.delete($0) }
    }

    private func deleteStats(scope: String, context: ModelContext) {
        let predicate = #Predicate<CachedStats> { $0.scope == scope }
        let rows = try? context.fetch(FetchDescriptor(predicate: predicate))
        rows?.forEach { context.delete($0) }
    }

    private static func storeURL() throws -> URL {
        let base = try FileManager.default.url(
            for: .applicationSupportDirectory,
            in: .userDomainMask,
            appropriateFor: nil,
            create: true
        )
        let directory = base.appendingPathComponent("DevSignal", isDirectory: true)
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        return directory.appendingPathComponent("JobCache-v2.store")
    }
}
