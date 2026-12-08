import Foundation
import Network

@MainActor
final class AppModel: ObservableObject {
  @Published var configuration = AppConfiguration.load()
  @Published var snapshot = SyncSnapshot()
  @Published var activity: [QueueItem] = []
  @Published var enrollmentCode = ""
  @Published var replacementCredential = ""
  @Published var backendURLText = AppConfiguration.load().backendURL.absoluteString
  @Published var enrollmentState = "Not enrolled"
  @Published var healthKitAvailability = "Checking"
  @Published var isWorking = false
  @Published var connectivity = "Not checked"
  @Published var networkReachability = "Checking"
  @Published var backendReachability = "Not checked"
  @Published var lake: LakeStatus?
  @Published var serverBatchStatus: String?
  @Published private(set) var automaticSync = UserDefaults.standard.bool(forKey: "automaticSync")
  @Published private(set) var mode = CollectorMode.saved
  @Published private(set) var changingMode = false

  private let keychain = KeychainStore()
  private var queue: QueueStore?
  private var engine: SyncEngine?
  private let network = NWPathMonitor()
  private var lastNetworkAvailable = false
  private var wakePending = false
  private var retryWake: Task<Void, Never>?
  private var syncTask: Task<SyncSnapshot, Never>?

  func selectMode(_ next: CollectorMode) async {
    guard !changingMode, mode != next else { return }
    changingMode = true
    defer { changingMode = false }
    if !next.allowsNetwork {
      mode = next
      UserDefaults.standard.set(next.rawValue, forKey: "collector-mode")
      retryWake?.cancel()
      syncTask?.cancel()
      wakePending = false
      BackgroundCoordinator.shared.cancel()
    }
    await CollectorNetwork.shared.changeMode(next)
    if !next.allowsNetwork { _ = await syncTask?.value }
    mode = next
    UserDefaults.standard.set(next.rawValue, forKey: "collector-mode")
  }

  var syncUnavailableReason: String? {
    if changingMode || !mode.allowsNetwork { return "Synchronization is disabled in this mode." }
    if isWorking { return "Another operation is in progress." }
    if queue == nil { return "Local queue storage is unavailable." }
    return engine == nil ? "Enroll this device before collecting synthetic records." : nil
  }

  var enrollmentUnavailableReason: String? {
    if changingMode || !mode.allowsNetwork {
      return "Enrollment is available only in Synthetic Mode."
    }
    if isWorking { return "Another operation is in progress." }
    if queue == nil { return "Local queue storage is unavailable." }
    if UserDefaults.standard.string(forKey: "deviceID") != nil {
      return engine != nil
        ? "This device is already enrolled."
        : "Remove the old local enrollment before enrolling again."
    }
    if AppConfiguration.backendURL(backendURLText) == nil {
      return "Enter an approved HTTPS backend origin."
    }
    return enrollmentCode.isEmpty ? "Enter a single-use enrollment code." : nil
  }

  var canReplaceCredential: Bool {
    mode.allowsNetwork && !changingMode && !isWorking && queue != nil
      && UserDefaults.standard.string(forKey: "deviceID") != nil
  }

  init() {
    do { queue = try QueueStore() } catch {
      snapshot.phase = .failed
      snapshot.lastError = "Protected queue storage is unavailable."
    }
    Task { await restore() }
    network.pathUpdateHandler = { [weak self] path in
      let available = path.status == .satisfied
      Task { @MainActor in await self?.networkChanged(available) }
    }
    network.start(queue: DispatchQueue(label: "dataops.collector.network"))
  }

  deinit {
    network.cancel()
    retryWake?.cancel()
  }

  func restore() async {
    let availability = await HealthKitProvider().availability
    healthKitAvailability =
      availability == .unavailable ? "Unavailable on this device" : "Available · access disabled"
    guard let queue else { return }
    activity = (try? await queue.recent()) ?? []
    if let deviceID = UserDefaults.standard.string(forKey: "deviceID") {
      let enrolledOrigin = UserDefaults.standard.string(forKey: "backendURL").flatMap(
        AppConfiguration.backendURL)
      if enrolledOrigin == configuration.backendURL, (try? await keychain.credential()) != nil {
        enrollmentState = "Enrolled (synthetic only)"
        configureEngine(deviceID: deviceID, queue: queue)
      } else {
        enrollmentState = "Stored enrollment is unavailable for this origin."
      }
    }
    await refreshSnapshot()
    await reconcile()
  }

  func enroll() async {
    guard enrollmentUnavailableReason == nil, let queue else { return }
    guard let url = AppConfiguration.backendURL(backendURLText) else {
      snapshot.lastError = "Use a valid HTTPS backend origin."
      return
    }
    isWorking = true
    defer { isWorking = false }
    let code = enrollmentCode
    enrollmentCode = ""
    do {
      let result = try await HealthAPIClient(baseURL: url).enroll(
        code: code, displayName: "DataOps Health Collector")
      guard result.syntheticOnly,
        HealthAPIClient.matchesCredential(result.deviceToken, deviceID: result.deviceID.uuidString)
      else { throw APIError.invalidResponse }
      try await keychain.saveCredential(result.deviceToken, expiresAt: result.credentialExpiresAt)
      let deviceID = result.deviceID.uuidString.lowercased()
      UserDefaults.standard.set(deviceID, forKey: "deviceID")
      configuration.backendURL = url
      configuration.save()
      enrollmentState = "Enrolled (synthetic only)"
      configureEngine(deviceID: deviceID, queue: queue)
      if automaticSync { await runSync(.syntheticEvent, refreshStatus: false) }
    } catch {
      snapshot.phase = .failed
      snapshot.lastError = "Enrollment failed. Check the backend and request a new enrollment code."
      enrollmentState = "Enrollment failed"
    }
  }

  func installReplacementCredential() async {
    guard canReplaceCredential, let queue,
      let deviceID = UserDefaults.standard.string(forKey: "deviceID"),
      let origin = UserDefaults.standard.string(forKey: "backendURL").flatMap(
        AppConfiguration.backendURL),
      origin == configuration.backendURL
    else { return }
    let candidate = replacementCredential.trimmingCharacters(in: .whitespacesAndNewlines)
    replacementCredential = ""
    isWorking = true
    defer { isWorking = false }
    do {
      let capabilities = try await HealthAPIClient(baseURL: origin)
        .verifyReplacement(candidate, for: deviceID)
      guard let expiration = capabilities.credentialExpiresAt else {
        throw APIError.invalidResponse
      }
      try await keychain.saveCredential(candidate, expiresAt: expiration)
      try await queue.resumeAuthenticatedQueue()
      configureEngine(deviceID: deviceID, queue: queue)
      snapshot = await engine?.current() ?? SyncSnapshot()
      enrollmentState = "Replacement stored. Retry the queue to resume."
    } catch {
      snapshot.lastError = "Replacement rejected. Request a current credential for this device."
    }
  }

  func syncNow(retryOnly: Bool = false, refreshStatus: Bool = true) async {
    guard !isWorking, mode.allowsNetwork, !changingMode else { return }
    guard engine != nil else {
      snapshot.phase = .waitingForEnrollment
      snapshot.lastError = "Enroll this device before collecting synthetic records."
      return
    }
    await runSync(retryOnly ? .manualRetry : .manual, refreshStatus: refreshStatus)
  }

  func setAutomaticSync(_ enabled: Bool) {
    automaticSync = enabled
    UserDefaults.standard.set(enabled, forKey: "automaticSync")
    if enabled {
      Task { await reconcile() }
    } else {
      retryWake?.cancel()
      BackgroundCoordinator.shared.cancel()
    }
  }

  func receiveSyntheticEvent() async {
    guard !isWorking, engine != nil else { return }
    await runSync(automaticSync ? .syntheticEvent : .stageSyntheticEvent, refreshStatus: false)
  }

  func reconcile() async {
    guard mode.allowsNetwork, !changingMode, automaticSync, engine != nil else { return }
    if isWorking {
      wakePending = true
      return
    }
    await runSync(.reconcile, refreshStatus: false)
  }

  private func networkChanged(_ available: Bool) async {
    let recovered = available && !lastNetworkAvailable
    lastNetworkAvailable = available
    networkReachability = available ? "Network path available" : "No network path"
    if !available { retryWake?.cancel() }
    if recovered { await reconcile() }
  }

  private func runSync(_ trigger: SyncTrigger, refreshStatus: Bool) async {
    guard mode.allowsNetwork, !changingMode, let engine else { return }
    isWorking = true
    let work = Task { await engine.synchronize(trigger) }
    syncTask = work
    snapshot = await withTaskCancellationHandler {
      await work.value
    } onCancel: {
      work.cancel()
    }
    syncTask = nil
    if let queue { activity = (try? await queue.recent()) ?? [] }
    if refreshStatus && !Task.isCancelled { await checkConnectivity() }
    let nextRetry = try? await queue?.nextRetryDate()
    let hold = (try? await queue?.hasHold(.securityHold)) ?? true
    isWorking = false
    guard mode.allowsNetwork, !changingMode else { return }
    retryWake?.cancel()
    guard snapshot.phase != .waitingForEnrollment, !hold else { return }
    if automaticSync && snapshot.queueDepth > 0 { BackgroundCoordinator.shared.schedule() }
    if automaticSync, lastNetworkAvailable, let nextRetry, nextRetry > Date() {
      retryWake = Task { [weak self] in
        do {
          try await Task.sleep(for: .seconds(max(0, nextRetry.timeIntervalSinceNow)))
          await self?.reconcile()
        } catch {}
      }
    }
    if wakePending && !Task.isCancelled {
      wakePending = false
      await reconcile()
    }
  }

  func checkConnectivity() async {
    guard mode.allowsNetwork, !changingMode else { return }
    let origin =
      engine == nil ? AppConfiguration.backendURL(backendURLText) : configuration.backendURL
    guard let origin else {
      backendReachability = "Invalid HTTPS origin"
      return
    }
    let client = HealthAPIClient(baseURL: origin)
    backendReachability = "Checking HTTPS"
    do {
      try await client.probe()
      backendReachability = "Collector API reachable"
    } catch {
      backendReachability = "Collector probe unavailable"
      connectivity = engine == nil ? "Not enrolled" : "Not verified"
      return
    }
    guard engine != nil, (try? await queue?.hasHold(.authenticationRequired)) == false,
      (try? await queue?.hasHold(.securityHold)) == false,
      let credential = try? await keychain.credential()
    else {
      connectivity = "Not enrolled"
      return
    }
    do {
      let capabilities = try await client.capabilities(credential: credential)
      guard capabilities.syntheticOnly, !capabilities.realHealthkitEnabled else {
        throw APIError.invalidResponse
      }
      connectivity = "Connected"
      lake = try await client.lakeStatus(credential: credential)
      if let accepted = activity.first(where: { $0.state == .acknowledged }) {
        serverBatchStatus = try await client.batchStatus(id: accepted.id, credential: credential)
          .status
      }
    } catch {
      connectivity = "Check failed"
      lake = nil
      serverBatchStatus = nil
    }
  }

  func runBackgroundSync() async -> Bool {
    guard mode.allowsNetwork, !changingMode, automaticSync, engine != nil, !isWorking else {
      return false
    }
    await reconcile()
    return !Task.isCancelled && snapshot.lastError == nil
  }

  func saveBackend() {
    guard let url = AppConfiguration.backendURL(backendURLText) else {
      snapshot.lastError = "Use a valid HTTPS backend origin."
      return
    }
    guard
      UserDefaults.standard.string(forKey: "deviceID") == nil
        || UserDefaults.standard.string(forKey: "backendURL").flatMap(AppConfiguration.backendURL)
          == url
    else {
      snapshot.lastError = "Remove the current local enrollment before changing the backend."
      return
    }
    configuration.backendURL = url
    configuration.save()
  }

  func removeLocalData() async {
    guard !isWorking else { return }
    isWorking = true
    retryWake?.cancel()
    BackgroundCoordinator.shared.cancel()
    defer { isWorking = false }
    do {
      try await keychain.removeCredential()
      try await queue?.removeAll()
      UserDefaults.standard.removeObject(forKey: "deviceID")
      engine = nil
      activity = []
      lake = nil
      connectivity = "Not checked"
      serverBatchStatus = nil
      snapshot = SyncSnapshot()
      enrollmentState = "Local credential removed; server revocation requires an operator."
    } catch { snapshot.lastError = "Local removal is incomplete. Retry before enrolling again." }
  }

  private func configureEngine(deviceID: String, queue: QueueStore) {
    engine = SyncEngine(
      provider: SyntheticHealthProvider(deviceID: deviceID), queue: queue,
      transport: HealthAPIClient(baseURL: configuration.backendURL), keychain: keychain,
      deviceID: deviceID)
  }

  private func refreshSnapshot() async { if let engine { snapshot = await engine.current() } }
}
