import Foundation
import HealthKit

@MainActor
final class HealthKitStartup {
  static let shared = HealthKitStartup()
  private var registration: Task<Void, Never>?
  private var observers: [(HealthKitProvider, HKObserverQuery)] = []
  private var staging: [HealthKitProvider.Metric: Task<Void, Never>] = [:]

  func registerFromLaunch() {
    // Phase 6.6 cannot register observers, request permissions, or query HealthKit.
    guard AppConfiguration.realHealthCollectionEnabled, registration == nil else { return }
    registration = Task { [self] in
      guard let queue = try? QueueStore(storage: .healthKit) else { return }
      for metric in HealthKitProvider.Metric.allCases {
        let provider = HealthKitProvider(metric: metric, deviceID: "local-healthkit")
        do {
          let query = try await provider.observe { [weak self] in
            await self?.stage(provider, in: queue)
          }
          observers.append((provider, query))
        } catch {
          AppLogger.failure("healthkit_observer_registration")
        }
      }
    }
  }

  private func stage(_ provider: HealthKitProvider, in queue: QueueStore) async {
    guard AppConfiguration.realHealthCollectionEnabled else { return }
    let metric = provider.metric
    let previous = staging[metric]
    let task = Task {
      await previous?.value
      do {
        var anchor = try await queue.anchor(scope: metric.anchorScope)
        while !Task.isCancelled {
          let page = try await provider.collect(after: anchor)
          let batch =
            page.records.isEmpty
            ? nil
            : CanonicalBatch(
              schemaVersion: "1.0", batchID: UUID().uuidString.lowercased(),
              deviceID: provider.deviceID, dataset: "personal_health", synthetic: false,
              createdAt: Date(), records: page.records)
          try await queue.enqueue(batch, anchor: page.anchor, scope: metric.anchorScope)
          if page.records.isEmpty || anchor == page.anchor { break }
          anchor = page.anchor
        }
      } catch {
        AppLogger.failure("healthkit_observer_staging")
      }
    }
    staging[metric] = task
    await task.value
  }
}
