import SwiftUI

struct RootView: View {
  @EnvironmentObject private var model: AppModel

  var body: some View {
    switch model.mode {
    case .synthetic: syntheticTabs
    case .discovery: NavigationStack { DiscoveryView() }
    case .production:
      NavigationStack {
        Form {
          Text("Production Sync is disabled.")
          Button("Return to Synthetic Mode") { Task { await model.selectMode(.synthetic) } }
        }
        .navigationTitle("Production Sync")
      }
    }
  }

  private var syntheticTabs: some View {
    TabView {
      NavigationStack { OverviewView() }.tabItem {
        Label("Overview", systemImage: "heart.text.square")
      }
      NavigationStack { SynchronizationView() }.tabItem {
        Label("Sync", systemImage: "arrow.triangle.2.circlepath")
      }
      NavigationStack { ActivityView() }.tabItem {
        Label("Activity", systemImage: "list.bullet.rectangle")
      }
      NavigationStack { SettingsView() }.tabItem { Label("Settings", systemImage: "gearshape") }
      NavigationStack {
        Form {
          Text(
            "Read selected Apple Health metrics on this iPhone. Entering Discovery pauses Synthetic Mode synchronization."
          )
          Button("Enter Local Discovery") { Task { await model.selectMode(.discovery) } }
            .disabled(model.changingMode)
        }
        .navigationTitle("Discovery")
      }.tabItem { Label("Discovery", systemImage: "magnifyingglass") }
    }
  }
}
