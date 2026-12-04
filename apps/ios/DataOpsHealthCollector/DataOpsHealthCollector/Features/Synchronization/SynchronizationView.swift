import SwiftUI

struct SynchronizationView: View {
  @EnvironmentObject private var model: AppModel
  private let stages = ["Collection", "Local Queue", "API Acceptance", "Bronze", "Silver", "Gold"]
  var body: some View {
    List {
      Section("Current state") {
        if let reason = model.syncUnavailableReason { Text(reason).font(.footnote) }
        LabeledContent("Phase", value: model.snapshot.phase.rawValue)
        LabeledContent("Queue depth", value: String(model.snapshot.queueDepth))
        LabeledContent(
          "Last collection", value: model.snapshot.lastCollection?.formatted() ?? "Never")
        LabeledContent("Last upload", value: model.snapshot.lastUpload?.formatted() ?? "Never")
        if let error = model.snapshot.lastError {
          Label(error, systemImage: "exclamationmark.triangle.fill").foregroundStyle(.red)
        }
      }
      Section("Pipeline") {
        ForEach(Array(stages.enumerated()), id: \.offset) { index, stage in
          HStack {
            Image(systemName: stageSymbol(index)).foregroundStyle(stageColor(index))
            Text(stage)
            Spacer()
            Text(stageStatus(index)).font(.caption).foregroundStyle(.secondary)
          }
        }
      }
      Section {
        Button {
          Task { await model.syncNow() }
        } label: {
          Label("Synchronize now", systemImage: "arrow.clockwise")
        }.disabled(model.syncUnavailableReason != nil)
        Button {
          Task { await model.syncNow(retryOnly: true) }
        } label: {
          Label("Retry queued batches", systemImage: "arrow.clockwise.circle")
        }.disabled(model.syncUnavailableReason != nil || model.snapshot.queueDepth == 0)
      }
      Section("Background delivery") {
        Text(
          "iOS decides when reconciliation runs. Native background uploads are deferred; keep the app open to finish an upload. Manual synchronization remains available."
        ).font(.footnote).foregroundStyle(.secondary)
      }
    }.navigationTitle("Synchronization")
  }

  private func stageStatus(_ index: Int) -> String {
    if index < 2 { return model.snapshot.lastCollection == nil ? "Pending" : "Complete" }
    if index == 2 { return model.snapshot.lastUpload == nil ? "Pending" : "Accepted" }
    let stages = ["accepted", "bronze", "silver", "gold"]
    guard let current = model.serverBatchStatus else { return "Unavailable" }
    guard let level = stages.firstIndex(of: current) else { return current.capitalized }
    return level >= index - 2 ? "Complete" : "Pending"
  }
  private func stageSymbol(_ index: Int) -> String {
    stageStatus(index) == "Complete" || stageStatus(index) == "Accepted"
      ? "checkmark.circle.fill" : "clock"
  }
  private func stageColor(_ index: Int) -> Color {
    stageStatus(index) == "Complete" || stageStatus(index) == "Accepted" ? .green : .secondary
  }
}
