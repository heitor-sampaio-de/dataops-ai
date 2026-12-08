import SwiftUI

struct SettingsView: View {
  @EnvironmentObject private var model: AppModel
  @State private var confirmRemoval = false
  var body: some View {
    Form {
      Section("Synchronization") {
        Toggle(
          "Automatic synchronization",
          isOn: Binding(get: { model.automaticSync }, set: model.setAutomaticSync)
        ).accessibilityIdentifier("automaticSyncToggle")
        Button("Generate synthetic event") { Task { await model.receiveSyntheticEvent() } }
          .disabled(model.syncUnavailableReason != nil)
        if let reason = model.syncUnavailableReason { Text(reason).font(.footnote) }
        Text(
          "Native background uploads are deferred. iOS may allow queue reconciliation; uploads can pause while the app is suspended."
        )
        .font(.footnote).foregroundStyle(.secondary)
      }
      Section("Backend") {
        TextField("HTTPS URL", text: $model.backendURLText).textInputAutocapitalization(.never)
          .keyboardType(.URL)
        Button("Save backend") { model.saveBackend() }
        Text(
          "Use localhost for the simulator or a separate private Tailscale HTTPS endpoint."
        ).font(.footnote).foregroundStyle(.secondary)
      }
      Button("Check backend connectivity") { Task { await model.checkConnectivity() } }
      LabeledContent("Network", value: model.networkReachability)
      LabeledContent("HTTPS collector probe", value: model.backendReachability)
      LabeledContent("Authenticated API", value: model.connectivity)
      Section("Device enrollment") {
        SecureField("Single-use enrollment code", text: $model.enrollmentCode)
          .textInputAutocapitalization(.never).privacySensitive()
        Button("Enroll synthetic device") { Task { await model.enroll() } }.disabled(
          model.enrollmentUnavailableReason != nil)
        if let reason = model.enrollmentUnavailableReason { Text(reason).font(.footnote) }
        Text(model.enrollmentState).foregroundStyle(.secondary)
        if model.canReplaceCredential {
          SecureField("Operator-issued replacement credential", text: $model.replacementCredential)
            .textInputAutocapitalization(.never).autocorrectionDisabled().privacySensitive()
          Button("Verify and replace credential") {
            Task { await model.installReplacementCredential() }
          }
          .disabled(model.replacementCredential.isEmpty)
        }
      }
      Section("Collection") {
        LabeledContent("HealthKit", value: model.healthKitAvailability)
        Toggle("Real HealthKit collection", isOn: .constant(false)).disabled(true)
          .accessibilityIdentifier("realHealthKitToggle")
        Toggle("Synthetic demo mode", isOn: .constant(true)).disabled(true)
        Text(
          "Production collection and upload are disabled. Local Discovery uses a separate read-only store."
        ).font(.footnote).foregroundStyle(.secondary)
      }
      Section("Privacy and retention") {
        Text(
          "The local queue uses iOS file protection, is excluded from backup, and contains no credentials. Credentials are device-only Keychain items."
        )
        Button("Remove local credential and queue", role: .destructive) { confirmRemoval = true }
          .disabled(model.isWorking)
      }
    }.navigationTitle("Settings").confirmationDialog(
      "Remove the local credential and queued records?", isPresented: $confirmRemoval,
      titleVisibility: .visible
    ) {
      Button("Remove credential and queue", role: .destructive) {
        Task { await model.removeLocalData() }
      }
      Button("Cancel", role: .cancel) {}
    } message: {
      Text(
        "Unsynced records will be deleted from this device. Server records and enrollment will remain."
      )
    }
  }
}
