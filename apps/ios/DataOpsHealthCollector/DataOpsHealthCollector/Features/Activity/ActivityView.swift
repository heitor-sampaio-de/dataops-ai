import SwiftUI

struct ActivityView: View {
  @EnvironmentObject private var model: AppModel
  var body: some View {
    List {
      if model.activity.isEmpty {
        ContentUnavailableView(
          "No synchronization activity", systemImage: "tray",
          description: Text("Enroll and synchronize to create a privacy-safe operational history."))
      }
      ForEach(model.activity) { item in
        NavigationLink {
          BatchDetailView(item: item)
        } label: {
          VStack(alignment: .leading) {
            Text(item.id).font(.caption.monospaced()).lineLimit(1)
            HStack {
              Text(item.state.rawValue)
              Spacer()
              Text("\(item.batch.records.count) records")
            }.font(.caption).foregroundStyle(.secondary)
          }
        }
      }
    }.navigationTitle("Activity")
  }
}

private struct BatchDetailView: View {
  let item: QueueItem
  var body: some View {
    List {
      LabeledContent("Batch", value: item.id)
      LabeledContent("State", value: item.state.rawValue)
      LabeledContent("Records", value: String(item.batch.records.count))
      LabeledContent("Retries", value: String(item.attempts))
      LabeledContent("Created", value: item.createdAt.formatted())
      if let next = item.nextAttemptAt { LabeledContent("Next retry", value: next.formatted()) }
      Section {
        Text("Raw health payloads are intentionally not displayed.").foregroundStyle(.secondary)
      }
    }.navigationTitle("Batch details")
  }
}
