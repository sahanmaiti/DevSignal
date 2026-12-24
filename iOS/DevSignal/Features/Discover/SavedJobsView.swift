import SwiftUI

/// Jobs saved on this device. Pushed from Discover.
struct SavedJobsView: View {
    @Environment(AppEnvironment.self) private var env
    @State private var jobs: [Job] = []

    var body: some View {
        List {
            ForEach(jobs) { job in
                NavigationLink(destination: JobDetailView(job: job)) {
                    DiscoverView.JobRow(job: job)
                }
                .listRowSeparator(.hidden)
                .listRowBackground(Color.clear)
                .listRowInsets(EdgeInsets(top: 6, leading: 16, bottom: 6, trailing: 16))
                .swipeActions {
                    Button("Remove", systemImage: "bookmark.slash", role: .destructive) {
                        _ = JobCache.shared.setSaved(false, job: job, scope: env.cacheScope)
                        reload()
                    }
                }
            }
        }
        .listStyle(.plain)
        .overlay {
            if jobs.isEmpty {
                ContentUnavailableView(
                    "No Saved Jobs",
                    systemImage: "bookmark",
                    description: Text("Tap the bookmark on a job to keep it here. Saved jobs stay on this iPhone.")
                )
            }
        }
        .navigationTitle("Saved")
        .navigationBarTitleDisplayMode(.inline)
        .onAppear(perform: reload)
    }

    private func reload() {
        jobs = JobCache.shared.savedJobs(scope: env.cacheScope)
    }
}
