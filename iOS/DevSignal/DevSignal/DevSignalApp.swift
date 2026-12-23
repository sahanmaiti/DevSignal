import SwiftUI

@main
struct DevSignalApp: App {
    private let environment = AppEnvironment.shared

    var body: some Scene {
        WindowGroup {
            RootView()
                .environment(environment)
                .preferredColorScheme(.light)
        }
    }
}

private struct RootView: View {
    @Environment(AppEnvironment.self) private var environment

    var body: some View {
        if environment.isConfigured {
            MainTabView()
        } else {
            OnboardingView()
        }
    }
}
