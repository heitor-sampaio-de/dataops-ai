import SwiftUI

struct RootView: View {
  var body: some View {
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
    }
  }
}
