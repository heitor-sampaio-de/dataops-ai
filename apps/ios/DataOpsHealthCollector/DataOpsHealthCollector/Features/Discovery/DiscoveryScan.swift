import Foundation

enum DiscoveryStatus: String, Codable {
  case halo = "AVAILABLE_FROM_HALO"
  case other = "AVAILABLE_FROM_OTHER_SOURCE"
  case empty = "NO_SAMPLES_RETURNED"
  case error = "QUERY_ERROR"
  case unsupported = "NOT_SUPPORTED_BY_PUBLIC_HEALTHKIT_API"
}

struct DiscoveryScanRow: Identifiable {
  struct Source: Identifiable {
    let id: String
    let name: String
    let count: Int?
  }

  let metric: DiscoveryMetric
  let sources: [Source]
  let failed: Bool
  let duration: Duration
  var id: String { metric.id }

  var status: DiscoveryStatus {
    guard metric.sampleType != nil else { return .unsupported }
    if sources.contains(where: { $0.id == DiscoverySource.haloBundleID && ($0.count ?? 0) > 0 }) {
      return .halo
    }
    if failed || sources.contains(where: { $0.count == nil }) { return .error }
    return sources.contains(where: { ($0.count ?? 0) > 0 }) ? .other : .empty
  }
}

extension LocalDiscoveryProvider {
  func scan(_ metric: DiscoveryMetric, since: Date?) async throws -> DiscoveryScanRow {
    let start = ContinuousClock.now
    guard metric.sampleType != nil else {
      return DiscoveryScanRow(metric: metric, sources: [], failed: false, duration: .zero)
    }
    var counts: [DiscoveryScanRow.Source] = []
    do {
      for source in try await sources(for: metric, since: since) {
        try Task.checkCancellation()
        let count: Int?
        do {
          count = try await sampleCount(for: metric, from: source, since: since)
        } catch is CancellationError { throw CancellationError() } catch { count = nil }
        counts.append(.init(id: source.id, name: source.name, count: count))
      }
      return DiscoveryScanRow(
        metric: metric, sources: counts, failed: false,
        duration: start.duration(to: .now))
    } catch is CancellationError { throw CancellationError() } catch {
      return DiscoveryScanRow(
        metric: metric, sources: counts, failed: true,
        duration: start.duration(to: .now))
    }
  }

  #if DEBUG && !targetEnvironment(simulator)
    func verifyAnchoredHaloRead(_ rows: [DiscoveryScanRow]) async throws -> Bool {
      guard let metric = rows.first(where: { $0.status == .halo && $0.metric.unit != nil })?.metric,
        let halo = try await sources(for: metric, since: nil).first(where: {
          $0.id == DiscoverySource.haloBundleID
        })
      else { return false }
      var scope = DiscoveryScope()
      let first = try await page(for: metric, from: halo, scope: scope)
      try scope.apply(first, limit: Self.pageLimit)
      _ = try await page(for: metric, from: halo, scope: scope)
      return !first.samples.isEmpty && scope.anchor != nil
    }
  #endif
}

#if DEBUG && !targetEnvironment(simulator)
  struct DiscoveryQualificationEvidence: Encodable {
    struct Metric: Encodable {
      let id: String
      let identifier: String
      let unit: String
      let status: DiscoveryStatus
    }

    let run: String
    let metrics: [Metric]
    let anchoredHaloRead: Bool
    let haloBundleVerified: Bool

    static var launchRun: String? {
      let args = ProcessInfo.processInfo.arguments
      guard let flag = args.firstIndex(of: "--qualify-local-healthkit"),
        args.indices.contains(flag + 1), let id = UUID(uuidString: args[flag + 1])
      else { return nil }
      return id.uuidString.lowercased()
    }

    func save() throws {
      let data = try JSONEncoder().encode(self)
      let file = FileManager.default.temporaryDirectory.appendingPathComponent(
        "halo-qualification-\(run).json")
      try data.write(to: file, options: [.atomic, .completeFileProtection])
    }
  }
#endif
