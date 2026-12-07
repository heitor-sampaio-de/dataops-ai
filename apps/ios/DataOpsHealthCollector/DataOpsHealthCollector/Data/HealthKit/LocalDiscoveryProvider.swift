import Foundation
import HealthKit

struct DiscoverySource: Identifiable, Sendable {
  static let haloBundleID = "com.halo.HaloDevices"
  let source: HKSource
  var id: String { source.bundleIdentifier }
  var name: String { source.name }

  static func matchesHaloName(_ value: String) -> Bool {
    let words = value.lowercased().split { !$0.isLetter && !$0.isNumber }
    return words.first == "halo"
  }
}

func visibleDiscoverySources<Source>(
  _ sources: [Source], haloOnly: Bool, identifier: (Source) -> String
)
  -> [Source]
{
  haloOnly ? sources.filter { identifier($0) == DiscoverySource.haloBundleID } : sources
}

struct LocalDiscoveryProvider: Sendable {
  private let store = HKHealthStore()
  static let pageLimit = 250

  static var available: Bool {
    #if targetEnvironment(simulator)
      false
    #else
      HKHealthStore.isHealthDataAvailable()
    #endif
  }

  func requestReadAccess() async throws {
    guard Self.available else { throw DiscoveryError.unavailable }
    try await Self.requestReadAccess(using: store.requestAuthorization(toShare:read:completion:))
  }

  static func requestReadAccess(
    using request: (
      Set<HKSampleType>, Set<HKObjectType>,
      @escaping @Sendable (Bool, Error?) -> Void
    ) -> Void
  ) async throws {
    let types = Set<HKObjectType>(DiscoveryMetric.inventory.compactMap { $0.sampleType })
    try await withCheckedThrowingContinuation { (continuation: CheckedContinuation<Void, Error>) in
      request([], types) { completed, error in
        if let error {
          continuation.resume(throwing: error)
        } else if completed {
          continuation.resume()
        } else {
          continuation.resume(throwing: DiscoveryError.authorizationRequestFailed)
        }
      }
    }
  }

  func sources(for metric: DiscoveryMetric, since: Date?) async throws -> [DiscoverySource] {
    guard Self.available, let type = metric.sampleType else { throw DiscoveryError.unavailable }
    return try await query { finish in
      HKSourceQuery(
        sampleType: type, samplePredicate: Self.inventoryPredicate(metric, since: since)
      ) {
        _, sources, error in
        if let error {
          finish(.failure(error))
          return
        }
        finish(.success((sources ?? []).map(DiscoverySource.init).sorted { $0.name < $1.name }))
      }
    }
  }

  func sampleCount(for metric: DiscoveryMetric, from source: DiscoverySource, since: Date?)
    async throws -> Int
  {
    guard Self.available, let type = metric.sampleType else { throw DiscoveryError.unavailable }
    return try await query { finish in
      HKSampleQuery(
        sampleType: type,
        predicate: Self.inventoryPredicate(metric, source: source, since: since),
        limit: Self.pageLimit, sortDescriptors: nil
      ) { _, rows, error in
        if let error {
          finish(.failure(error))
          return
        }
        let count =
          rows?.filter { $0.sourceRevision.source.bundleIdentifier == source.id }.count ?? 0
        finish(.success(count))
      }
    }
  }

  func page(for metric: DiscoveryMetric, from source: DiscoverySource, scope: DiscoveryScope)
    async throws -> DiscoveryPage
  {
    guard Self.available, let type = metric.sampleType else { throw DiscoveryError.unavailable }
    let anchor: HKQueryAnchor?
    if let data = scope.anchor {
      guard
        let decoded = try NSKeyedUnarchiver.unarchivedObject(
          ofClass: HKQueryAnchor.self, from: data)
      else { throw DiscoveryError.invalidPage }
      anchor = decoded
    } else {
      anchor = nil
    }
    let predicate = Self.predicate(source, since: scope.lowerBound)
    return try await query { finish in
      HKAnchoredObjectQuery(type: type, predicate: predicate, anchor: anchor, limit: Self.pageLimit)
      {
        _, samples, deleted, next, error in
        if let error {
          finish(.failure(error))
          return
        }
        do {
          guard let next else { throw DiscoveryError.invalidPage }
          let data = try NSKeyedArchiver.archivedData(
            withRootObject: next, requiringSecureCoding: true)
          let added = samples ?? []
          let removed = deleted ?? []
          finish(
            .success(
              DiscoveryPage(
                samples: added.compactMap { sample in
                  guard sample.sourceRevision.source.bundleIdentifier == source.id,
                    let value = metric.value(sample), value.isFinite
                  else { return nil }
                  return DiscoverySample(
                    id: sample.uuid, time: sample.startDate, value: value,
                    revision: sample.sourceRevision.version)
                }, deleted: removed.map(\.uuid), anchor: data,
                mayHaveMore: added.count + removed.count >= Self.pageLimit
              )))
        } catch { finish(.failure(error)) }
      }
    }
  }

  func latestRevision(for metric: DiscoveryMetric, from source: DiscoverySource, since: Date?)
    async throws -> String?
  {
    guard Self.available, let type = metric.sampleType else { throw DiscoveryError.unavailable }
    return try await query { finish in
      HKSampleQuery(
        sampleType: type, predicate: Self.inventoryPredicate(metric, source: source, since: since),
        limit: 1,
        sortDescriptors: [NSSortDescriptor(key: HKSampleSortIdentifierStartDate, ascending: false)]
      ) {
        _, samples, error in
        if let error {
          finish(.failure(error))
          return
        }
        finish(.success(samples?.first?.sourceRevision.version))
      }
    }
  }

  func averageHeartRate(for metric: DiscoveryMetric, from source: DiscoverySource, since: Date?)
    async throws -> Double?
  {
    guard Self.available, metric.quantity == .heartRate,
      let type = metric.sampleType as? HKQuantityType,
      let unit = metric.unit
    else { return nil }
    return try await query { finish in
      HKStatisticsQuery(
        quantityType: type, quantitySamplePredicate: Self.predicate(source, since: since),
        options: .discreteAverage
      ) { _, stats, error in
        if let error {
          finish(.failure(error))
          return
        }
        finish(.success(stats?.averageQuantity()?.doubleValue(for: unit)))
      }
    }
  }

  private static func datePredicate(_ since: Date?) -> NSPredicate? {
    since.map { HKQuery.predicateForSamples(withStart: $0, end: nil, options: .strictStartDate) }
  }

  private static func inventoryPredicate(
    _ metric: DiscoveryMetric, source: DiscoverySource? = nil, since: Date?
  ) -> NSPredicate? {
    var parts: [NSPredicate] = []
    if let source { parts.append(HKQuery.predicateForObjects(from: source.source)) }
    if let date = datePredicate(since) { parts.append(date) }
    if let stage = metric.sleepStage {
      parts.append(HKQuery.predicateForCategorySamples(with: .equalTo, value: stage.rawValue))
    }
    return parts.isEmpty ? nil : NSCompoundPredicate(andPredicateWithSubpredicates: parts)
  }

  private static func predicate(_ source: DiscoverySource, since: Date?) -> NSPredicate {
    let origin = HKQuery.predicateForObjects(from: source.source)
    guard let date = datePredicate(since) else { return origin }
    return NSCompoundPredicate(andPredicateWithSubpredicates: [origin, date])
  }

  private func query<T: Sendable>(
    _ make: (@escaping @Sendable (Result<T, Error>) -> Void) -> HKQuery
  ) async throws -> T {
    let bridge = DiscoveryQueryBridge<T>(store: store)
    return try await withTaskCancellationHandler {
      try await withCheckedThrowingContinuation { continuation in
        bridge.start(continuation, make: make)
      }
    } onCancel: {
      bridge.cancel()
    }
  }
}

private final class DiscoveryQueryBridge<Value: Sendable>: @unchecked Sendable {
  private let store: HKHealthStore
  private let lock = NSLock()
  private var continuation: CheckedContinuation<Value, Error>?
  private var query: HKQuery?
  private var cancelled = false

  init(store: HKHealthStore) { self.store = store }

  func start(
    _ continuation: CheckedContinuation<Value, Error>,
    make: (@escaping @Sendable (Result<Value, Error>) -> Void) -> HKQuery
  ) {
    lock.withLock {
      guard !cancelled else {
        continuation.resume(throwing: CancellationError())
        return
      }
      self.continuation = continuation
      let request = make { [weak self] in self?.finish($0) }
      query = request
      store.execute(request)
    }
  }

  private func finish(_ result: Result<Value, Error>) {
    let pending = lock.withLock {
      let pending = continuation
      continuation = nil
      query = nil
      return pending
    }
    pending?.resume(with: result)
  }

  func cancel() {
    let (request, pending) = lock.withLock {
      cancelled = true
      let pair = (query, continuation)
      query = nil
      continuation = nil
      return pair
    }
    if let request { store.stop(request) }
    pending?.resume(throwing: CancellationError())
  }
}
