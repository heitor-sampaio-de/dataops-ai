import SwiftUI

struct DiscoveryView: View {
  @EnvironmentObject private var app: AppModel
  @Environment(\.scenePhase) private var scenePhase
  @StateObject private var authorization = DiscoveryAuthorization()
  @State private var metricID = DiscoveryMetric.catalog[0].id
  @State private var window = DiscoveryWindow.week
  @State private var haloOnly = false
  @State private var sourceID: String?
  @State private var sources: [DiscoverySource] = []
  @State private var scope: DiscoveryScope?
  @State private var revision: String?
  @State private var average: Double?
  @State private var queryMessage: String?
  @State private var work: Task<Void, Never>?
  @State private var confirmClear = false
  @State private var scanRows: [DiscoveryScanRow] = []
  @State private var scannedWindow: DiscoveryWindow?
  @State private var scanComplete = false
  @State private var qualificationStarted = false
  @State private var qualificationPrompted = false

  private let provider = LocalDiscoveryProvider()
  private var metric: DiscoveryMetric { DiscoveryMetric.catalog.first { $0.id == metricID }! }
  private var visibleSources: [DiscoverySource] {
    visibleDiscoverySources(sources, haloOnly: haloOnly, identifier: \.id)
  }
  private var selectedSource: DiscoverySource? { visibleSources.first { $0.id == sourceID } }
  private var canScan: Bool {
    app.mode == .discovery && !app.changingMode && scenePhase == .active
      && LocalDiscoveryProvider.available && authorization.allowsQueries
  }
  private var canRead: Bool { canScan && metric.sampleType != nil }
  private var samples: [DiscoverySample] {
    scope?.samples(since: window.lowerBound(now: .now)) ?? []
  }
  private var availability: String {
    if metric.sampleType == nil { return "Unsupported" }
    if !LocalDiscoveryProvider.available { return "Unavailable on this device" }
    return samples.isEmpty ? "Not yet observed" : "Available"
  }

  var body: some View {
    discoveryForm
      .opacity(scenePhase == .active ? 1 : 0)
      .accessibilityHidden(scenePhase != .active)
      .allowsHitTesting(scenePhase == .active)
      .navigationTitle("Local Discovery")
      .privacySensitive()
      .toolbar {
        Button("Exit Discovery") {
          work?.cancel()
          Task { await app.selectMode(.synthetic) }
        }
        .disabled(app.changingMode || authorization.phase == .requesting)
      }
      .onDisappear { work?.cancel() }
      .onChange(of: scenePhase, initial: true) { _, phase in
        if phase == .background { work?.cancel() }
        #if DEBUG && !targetEnvironment(simulator)
          if phase == .active, app.mode == .discovery, !app.changingMode, !qualificationPrompted,
            authorization.phase == .needsRequest, DiscoveryQualificationEvidence.launchRun != nil
          {
            qualificationPrompted = true
            authorization.request { try await provider.requestReadAccess() }
          }
        #endif
      }
      .onChange(of: canScan, initial: true) { _, ready in
        #if DEBUG && !targetEnvironment(simulator)
          if ready, !qualificationStarted, let run = DiscoveryQualificationEvidence.launchRun {
            qualificationStarted = true
            scanAll(window: .all, qualification: run)
          }
        #endif
      }
  }

  private var discoveryForm: some View {
    Form {
      Section("Apple Health") {
        Text(
          "Discovery reads only after you act. Measurements stay on this iPhone. Synchronization is paused."
        )
        Button("Connect Apple Health") {
          guard app.mode == .discovery, !app.changingMode, scenePhase == .active else { return }
          authorization.request { try await provider.requestReadAccess() }
        }
        .disabled(
          !LocalDiscoveryProvider.available || work != nil || app.changingMode
            || authorization.phase == .requesting)
        Text(
          LocalDiscoveryProvider.available
            ? authorization.phase.message
            : "Apple Health Discovery requires a supported physical iPhone."
        )
        .accessibilityIdentifier("discoveryStatus")
        if work != nil { Button("Cancel query") { work?.cancel() } }
      }
      Section("Filter") {
        Picker("Metric", selection: $metricID) {
          ForEach(DiscoveryMetric.catalog) { Text($0.name).tag($0.id) }
        }
        Picker("Time window", selection: $window) {
          ForEach(DiscoveryWindow.allCases) { Text($0.rawValue).tag($0) }
        }
        Button("Find sources", action: findSources).disabled(!canRead)
        if metric.sampleType == nil {
          Text("Choose a supported HealthKit metric to find sources.")
        }
        if let queryMessage { Text(queryMessage).accessibilityIdentifier("discoveryQueryStatus") }
        Toggle("HALO sources only", isOn: $haloOnly)
        if !sources.isEmpty {
          if visibleSources.isEmpty {
            Text("No matching HALO source. Turn off the filter to review all sources.")
          } else {
            Picker("Source application", selection: $sourceID) {
              Text("Choose a source").tag(String?.none)
              ForEach(visibleSources) { Text($0.name).tag(Optional($0.id)) }
            }
            Text("Confirm the source using its displayed name and bundle identifier.")
              .font(.footnote)
          }
        }
      }
      .disabled(work != nil || app.changingMode)
      Section("Metric scan") {
        Button("Scan All Metrics") { scanAll(window: window) }
          .disabled(!canScan || work != nil)
        if let scannedWindow {
          LabeledContent("Scan window", value: scannedWindow.rawValue)
          LabeledContent(
            "Latest synchronization",
            value: scanComplete
              ? "Local scan complete · upload disabled" : "Local scan partial · upload disabled")
          DisclosureGroup("Metric results") {
            ForEach(scanRows.filter { !haloOnly || $0.status == .halo }) { row in
              VStack(alignment: .leading) {
                Text(row.metric.name).font(.headline)
                Text(row.metric.identifier).font(.footnote)
                Text(row.status.rawValue).font(.footnote)
                LabeledContent("Unit", value: row.metric.unitLabel)
                LabeledContent(
                  "Query duration",
                  value: row.duration.formatted(.units(allowed: [.seconds, .milliseconds])))
                ForEach(visibleDiscoverySources(row.sources, haloOnly: haloOnly, identifier: \.id))
                { source in
                  LabeledContent(source.name, value: countText(source.count))
                }
              }
            }
          }
        }
      }
      Section("Local results") {
        LabeledContent("Availability", value: availability)
        LabeledContent("HealthKit identifier", value: metric.identifier)
        LabeledContent("Unit", value: metric.unitLabel)
        if let source = selectedSource {
          LabeledContent("Application", value: source.name)
          LabeledContent("Bundle identifier", value: source.id)
          LabeledContent(
            "Observed source revision", value: revision ?? samples.last?.revision ?? "—")
          Button(scope?.mayHaveMore == false ? "Check for changes" : "Read next page") {
            readPage(for: source)
          }
          .disabled(!canRead || work != nil || app.changingMode)
        }
        LabeledContent("Sample count in scanned pages", value: samples.count.formatted())
        LabeledContent("Latest measurement", value: samples.last.map { format($0.value) } ?? "—")
        LabeledContent("Latest sample (UTC)", value: utc(samples.last?.time))
        LabeledContent("Earliest scanned sample (UTC)", value: utc(samples.first?.time))
        LabeledContent("Observed sample spacing", value: spacing)
        if let average {
          LabeledContent("HealthKit heart rate mean", value: format(average))
        }
        if let scope {
          LabeledContent(
            "Incremental status",
            value: scope.mayHaveMore ? "More pages may be available" : "Caught up at last scan")
          LabeledContent("Duplicates seen", value: scope.duplicateCount.formatted())
          LabeledContent("Local samples deleted", value: scope.removedCount.formatted())
        }
      }
      Button("Clear Local Discovery State", role: .destructive) { confirmClear = true }
        .disabled(work != nil || app.changingMode)
        .confirmationDialog(
          "Clear saved Discovery results and anchors?", isPresented: $confirmClear
        ) {
          Button("Clear Local Discovery State", role: .destructive, action: clear)
        }
    }
    .onChange(of: metricID) { _, _ in resetSources() }
    .onChange(of: window) { _, _ in resetSources() }
    .onChange(of: haloOnly) { _, _ in sourceID = nil }
    .onChange(of: sourceID) { _, _ in resetResults() }
  }

  private func runQuery(
    _ progress: String, errorMessage: String,
    _ action: @escaping @MainActor () async throws -> Void
  ) {
    guard work == nil, canScan else { return }
    queryMessage = progress
    work = Task {
      defer { work = nil }
      do { try await action() } catch is CancellationError {
        queryMessage = "Query cancelled. Tap the query button to retry."
      } catch DiscoveryError.capacity {
        queryMessage = "Local storage limit reached. Clear results or choose a narrower window."
      } catch { queryMessage = errorMessage }
    }
  }

  private func findSources() {
    resetSources()
    runQuery(
      "Finding sources…",
      errorMessage:
        "HealthKit could not find sources. Unlock your iPhone and tap Find sources to retry."
    ) {
      let found = try await provider.sources(for: metric, since: window.lowerBound(now: .now))
      try Task.checkCancellation()
      sources = found
      queryMessage =
        found.isEmpty
        ? "No sources returned for this metric and window. Try a wider window or review access in Apple Health."
        : "Sources found. Choose one to read a page."
    }
  }

  private func countText(_ count: Int?) -> String {
    guard let count else { return "Query error" }
    return count == LocalDiscoveryProvider.pageLimit ? "\(count)+ samples" : "\(count) samples"
  }

  private func scanAll(window: DiscoveryWindow, qualification: String? = nil) {
    runQuery(
      "Scanning public HealthKit types…",
      errorMessage: "The scan could not complete. Unlock your iPhone and retry."
    ) {
      scanRows = []
      scannedWindow = window
      scanComplete = false
      let since = window.lowerBound(now: .now)
      var rows: [DiscoveryScanRow] = []
      for metric in DiscoveryMetric.inventory {
        try Task.checkCancellation()
        rows.append(try await provider.scan(metric, since: since))
      }
      scanRows = rows
      scanComplete = true
      queryMessage =
        "Scan complete. An empty result cannot establish whether read access was granted."
      #if DEBUG && !targetEnvironment(simulator)
        if let qualification {
          let anchored = (try? await provider.verifyAnchoredHaloRead(rows)) ?? false
          try Task.checkCancellation()
          try DiscoveryQualificationEvidence(
            run: qualification,
            metrics: rows.map {
              .init(
                id: $0.id, identifier: $0.metric.identifier,
                unit: $0.metric.unitLabel, status: $0.status)
            },
            anchoredHaloRead: anchored,
            haloBundleVerified: rows.contains { $0.status == .halo }
          ).save()
        }
      #endif
    }
  }

  private func readPage(for source: DiscoverySource) {
    runQuery(
      "Reading a page…",
      errorMessage: "The HealthKit page could not be read. Unlock your iPhone and retry."
    ) {
      let metric = self.metric
      let since = window.lowerBound(now: .now)
      let key = "\(metric.id)|\(source.id)|\(window.rawValue)"
      var ledger = try DiscoveryLedger.open()
      var next = ledger.scopes[key] ?? DiscoveryScope(lowerBound: since)
      let page = try await provider.page(for: metric, from: source, scope: next)
      try Task.checkCancellation()
      try next.apply(page, limit: DiscoveryLedger.sampleLimit)
      try ledger.save(next, key: key)
      scope = next
      queryMessage =
        next.samples(since: since).isEmpty
        ? "No samples returned for this source and window. Try a wider window or review access in Apple Health."
        : "Page saved on this iPhone."
      do {
        revision = try await provider.latestRevision(for: metric, from: source, since: since)
        average = try await provider.averageHeartRate(for: metric, from: source, since: since)
      } catch is CancellationError { throw CancellationError() } catch {
        queryMessage = "Page saved. Additional HealthKit statistics could not be loaded."
      }
    }
  }

  private func resetResults() {
    scope = nil
    revision = nil
    average = nil
  }

  private func resetSources() {
    sources = []
    sourceID = nil
    haloOnly = false
    queryMessage = nil
    resetResults()
  }

  private func clear() {
    do {
      try DiscoveryLedger.clearSavedState()
      resetSources()
      scanRows = []
      scannedWindow = nil
      scanComplete = false
      queryMessage = "Saved Discovery data cleared."
    } catch { queryMessage = "Could not clear local Discovery data." }
  }

  private func format(_ value: Double) -> String {
    "\(value.formatted(.number.precision(.fractionLength(0...2)))) \(metric.unitLabel)"
  }

  private func utc(_ date: Date?) -> String {
    date.map { ISO8601DateFormatter().string(from: $0) } ?? "—"
  }

  private var spacing: String {
    let rows = samples
    let intervals = zip(rows, rows.dropFirst()).map { $1.time.timeIntervalSince($0.time) }
    guard let shortest = intervals.min(), let longest = intervals.max() else { return "—" }
    let format = FloatingPointFormatStyle<Double>.number.precision(.fractionLength(0...1))
    return "\(shortest.formatted(format))–\(longest.formatted(format)) s"
  }
}
