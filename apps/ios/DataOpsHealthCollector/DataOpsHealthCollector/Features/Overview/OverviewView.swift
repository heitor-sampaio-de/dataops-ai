import SwiftUI

struct OverviewView: View {
  @EnvironmentObject private var model: AppModel
  private let metrics = [
    ("Heart rate", "heart.fill", "72 bpm"), ("HRV", "waveform.path.ecg", "48 ms"),
    ("Resting heart rate", "heart", "61 bpm"), ("Sleep", "bed.double.fill", "7h 20m"),
    ("Steps", "figure.walk", "6,420"), ("Active energy", "flame.fill", "410 kcal"),
    ("Workouts", "figure.run", "1"),
  ]

  var body: some View {
    ScrollView {
      VStack(alignment: .leading, spacing: 18) {
        HStack {
          VStack(alignment: .leading) {
            Text("DataOps Health Collector").font(.title2.bold())
            Text("Private synchronization and pipeline visibility").foregroundStyle(.secondary)
          }
          Spacer()
        }
        Label("SYNTHETIC DEMO DATA", systemImage: "testtube.2").font(.caption.bold())
          .foregroundStyle(.orange).padding(8).background(.orange.opacity(0.12), in: Capsule())
        statusCard
        LazyVGrid(columns: [GridItem(.adaptive(minimum: 145))], spacing: 12) {
          ForEach(metrics, id: \.0) { metric in
            MetricCard(title: metric.0, symbol: metric.1, value: metric.2)
          }
        }
        Button {
          Task { await model.syncNow() }
        } label: {
          Label(model.isWorking ? "Synchronizing…" : "Sync Now", systemImage: "arrow.clockwise")
            .frame(maxWidth: .infinity)
        }.buttonStyle(.borderedProminent).controlSize(.large).disabled(model.isWorking)
      }.padding()
    }.navigationTitle("Overview")
  }

  private var statusCard: some View {
    VStack(alignment: .leading, spacing: 10) {
      Label(
        model.enrollmentState,
        systemImage: model.enrollmentState.hasPrefix("Enrolled")
          ? "checkmark.shield" : "exclamationmark.shield")
      LabeledContent("Synchronization", value: model.snapshot.phase.rawValue.capitalized)
      LabeledContent("Pending records", value: String(model.snapshot.queueDepth))
      LabeledContent("Backend", value: model.connectivity)
      LabeledContent("Data Lake", value: model.lake?.storage ?? "Not yet observed")
      if let freshness = model.lake?.freshness["mobile_health_gold"] {
        LabeledContent("Gold published", value: freshness.formatted())
      }
    }.padding().background(.secondary.opacity(0.1), in: RoundedRectangle(cornerRadius: 16))
  }
}

private struct MetricCard: View {
  let title: String
  let symbol: String
  let value: String
  var body: some View {
    VStack(alignment: .leading, spacing: 8) {
      Image(systemName: symbol).foregroundStyle(.pink)
      Text(title).font(.caption).foregroundStyle(.secondary)
      Text(value).font(.title3.bold())
      Text("Demo").font(.caption2).foregroundStyle(.orange)
    }.frame(maxWidth: .infinity, alignment: .leading).padding().background(
      .background, in: RoundedRectangle(cornerRadius: 14)
    ).overlay(RoundedRectangle(cornerRadius: 14).stroke(.secondary.opacity(0.2)))
  }
}
