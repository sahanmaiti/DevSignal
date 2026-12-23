// PURPOSE:
//   Accessible from the Home tab via a gear icon.
//   Shows server connection status, allows credential reset,
//   and provides app info.

import SwiftUI

struct SettingsView: View {
    @Environment(AppEnvironment.self) private var env
    @Environment(\.dismiss) private var dismiss
    @State private var disconnectError: String? = nil

    var body: some View {
        NavigationStack {
            List {
                serverSection
                appSection
            }
            .listStyle(.insetGrouped)
            .navigationTitle("Settings")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .topBarTrailing) {
                    Button("Done") { dismiss() }
                        .fontWeight(.semibold)
                        .foregroundStyle(.indigo)
                }
            }
        }
        .presentationDetents([.large])
        .presentationCornerRadius(28)
    }

    private var serverSection: some View {
        Section("Connection") {
            HStack {
                Label("Status", systemImage: "circle.fill")
                    .foregroundStyle(.primary)
                Spacer()
                Text(env.isConfigured ? "Saved on this device" : "Not signed in")
                    .font(.subheadline)
                    .foregroundStyle(env.isConfigured ? .green : .secondary)
            }

            HStack {
                Label("Server", systemImage: "server.rack")
                Spacer()
                Text(env.baseURL.isEmpty ? "None" : env.baseURL)
                    .font(.caption)
                    .foregroundStyle(.secondary)
                    .multilineTextAlignment(.trailing)
            }

            if let disconnectError {
                Text(disconnectError)
                    .font(.caption)
                    .foregroundStyle(.red)
            }

            Button("Disconnect", role: .destructive) {
                disconnect()
            }
            .disabled(!env.isConfigured)
        }
    }


    // ── App section ───────────────────────────────────────────────────────

    private var appSection: some View {
        Section("About") {
            HStack {
                Label("Version", systemImage: "info.circle.fill")
                Spacer()
                Text(Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String ?? "1.0.0")
                    .foregroundStyle(.secondary)
            }

            HStack {
                Label("Built by", systemImage: "person.fill")
                Spacer()
                Text("Sahan Maiti")
                    .foregroundStyle(.secondary)
            }

            Link(destination: URL(string: "https://github.com/sahanmaiti/devsignal")!) {
                Label("GitHub Repository", systemImage: "chevron.left.forwardslash.chevron.right")
                    .foregroundStyle(.indigo)
            }
        }
    }

    private func disconnect() {
        let scope = env.cacheScope
        do {
            try env.clearCredentials()
        } catch {
            disconnectError = "Couldn't remove the saved sign-in. Try again."
            return
        }
        JobCache.shared.purge(scope: scope)
        dismiss()
    }
}

#Preview {
    SettingsView()
        .environment(AppEnvironment.shared)
}
