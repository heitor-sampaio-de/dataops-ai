import SwiftUI
import UIKit

final class AppDelegate: NSObject, UIApplicationDelegate {
  let model = AppModel()

  func application(
    _ application: UIApplication,
    didFinishLaunchingWithOptions options: [UIApplication.LaunchOptionsKey: Any]? = nil
  ) -> Bool {
    BackgroundCoordinator.shared.setHandler { [model] in await model.runBackgroundSync() }
    BackgroundCoordinator.shared.register()
    HealthKitStartup.shared.registerFromLaunch()
    return true
  }
}

@main
struct DataOpsHealthCollectorApp: App {
  @UIApplicationDelegateAdaptor(AppDelegate.self) private var delegate
  @Environment(\.scenePhase) private var scenePhase

  var body: some Scene {
    WindowGroup {
      RootView().environmentObject(delegate.model).onChange(of: scenePhase) { _, phase in
        if phase == .active { Task { await delegate.model.reconcile() } }
      }
    }
  }
}
