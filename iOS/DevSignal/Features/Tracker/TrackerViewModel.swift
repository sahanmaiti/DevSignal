// PURPOSE:
//   Manages all state for the Tracker Kanban board.
//
// KEY DESIGN: OPTIMISTIC UPDATES
//   When the user moves a card, we update the UI immediately (optimistic),
//   then send the PATCH request in the background.
//   If the request fails, we revert the card to its original column.
//
// DATA STRUCTURE:
//   applications: [Application] — flat list from the API
//   stageOverrides: [String: ApplicationStage] — local changes not yet
//     confirmed by the server. cards(for:) checks this first.

// Features/Tracker/TrackerViewModel.swift

import Foundation
import Combine

@MainActor
final class TrackerViewModel: ObservableObject {
    
    @Published var applications: [Application] = []
    @Published var isLoading = false
    @Published var errorMessage: String? = nil
    @Published var movedCardId: String? = nil
    @Published private var stageOverrides: [String: ApplicationStage] = [:]
    
    private let api: any APIClientProtocol
    private var generation = 0

    init(api: (any APIClientProtocol)? = nil) {
        self.api = api ?? APIClient.shared
    }
    
    // ── Derived ───────────────────────────────────────────────────────────
    
    func cards(for stage: ApplicationStage) -> [Application] {
        applications
            .filter { app in
                let effective = stageOverrides[app.applicationId] ?? app.stage
                return effective == stage
            }
            .sorted { ($0.updatedAt ?? "") > ($1.updatedAt ?? "") }
    }
    
    var totalCount: Int { applications.count }
    
    func countFor(_ stage: ApplicationStage) -> Int {
        cards(for: stage).count
    }
    
    // ── Load / Refresh ────────────────────────────────────────────────────
    
    func load() async {
        generation += 1
        let token = generation
        isLoading = true
        errorMessage = nil
        do {
            let fetched = try await api.fetchApplications()
            guard token == generation else { return }
            applications = fetched
        } catch let e as APIError {
            guard token == generation else { return }
            errorMessage = e.errorDescription
        } catch {
            guard token == generation else { return }
            errorMessage = error.localizedDescription
        }
        guard token == generation else { return }
        isLoading = false
    }
    
    func refresh() async {
        generation += 1
        let token = generation
        stageOverrides = [:]
        do {
            let fetched = try await api.fetchApplications()
            guard token == generation else { return }
            applications = fetched
            errorMessage = nil
        } catch let e as APIError {
            guard token == generation else { return }
            errorMessage = e.errorDescription
        } catch {
            guard token == generation else { return }
            errorMessage = error.localizedDescription
        }
    }
    
    func clearOverrides() {
        stageOverrides = [:]
    }
    
    // ── Move card (optimistic) ────────────────────────────────────────────
    
    func moveCard(_ application: Application, to newStage: ApplicationStage) async {
        let currentOverride = stageOverrides[application.applicationId]
        let oldStage = currentOverride ?? application.stage
        guard oldStage != newStage else { return }

        // A list read already in flight predates this move.
        generation += 1

        // 1. Optimistic update — UI moves immediately
        stageOverrides[application.applicationId] = newStage
        
        // 2. Brief highlight animation
        movedCardId = application.applicationId
        Task {
            try? await Task.sleep(nanoseconds: 800_000_000)
            if movedCardId == application.applicationId { movedCardId = nil }
        }
        
        // 3. Persist to server
        do {
            try await api.updateApplication(
                applicationId: application.applicationId,
                stage:         newStage.rawValue,
                notes:         nil
            )
            
            // SUCCESS: update the local array directly — no re-fetch needed.
            // This avoids the race where a second in-flight fetch overwrites
            // a concurrent optimistic move.
            updateLocal(application.applicationId) { $0.with(stage: newStage) }
            errorMessage = nil
        } catch {
            // FAILURE: dropping the override below puts the card back.
            errorMessage = "Couldn't move \(application.company). Check your connection and try again."
        }

        // A later move of the same card owns the override now.
        if stageOverrides[application.applicationId] == newStage {
            stageOverrides.removeValue(forKey: application.applicationId)
        }
    }
    
    // ── Save notes ────────────────────────────────────────────────────────
    
    /// Returns false when the server did not store the notes.
    func saveNotes(for application: Application, notes: String) async -> Bool {
        do {
            try await api.updateApplication(
                applicationId: application.applicationId,
                stage:         nil,
                notes:         notes
            )
        } catch {
            return false
        }
        generation += 1
        updateLocal(application.applicationId) { $0.with(notes: notes) }
        return true
    }

    private func updateLocal(_ id: String, _ change: (Application) -> Application) {
        guard let index = applications.firstIndex(where: { $0.applicationId == id }) else { return }
        applications[index] = change(applications[index])
    }
}
