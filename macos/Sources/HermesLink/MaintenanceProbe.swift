import Foundation

/// 维护面板真机探针：`HermesLink --maintenance-probe [--reset] [--no-backfill]`。
/// 打印两张卡的真读数（电量趋势 + 窗口、热力图分档计数）与空态。电量历史来自本机 `pmset -g log`，
/// 连通读数来自实时 `/healthz` 往返。
enum MaintenanceProbe {
    static func runAndExit(_ args: [String]) -> Never {
        Task { @MainActor in
            if args.contains("--reset") { LocalMetrics.reset() }
            Log.out("maintenance-probe")
            var endpoint = "-"
            var rtts: [Int] = []
            if let stored = CredentialsStore.load() {
                let creds = await CredentialsStore.refresh(stored)
                CertPin.configure(pins: creds.allPins)
                endpoint = await Endpoints.resolve(creds)
                let api = GatewayAPI(base: endpoint, deviceId: creds.deviceId, secret: creds.secret, timeout: 4)
                for _ in 0..<5 {
                    let t0 = Date()
                    if (try? await api.healthz()) != nil {
                        let ms = Int(Date().timeIntervalSince(t0) * 1000)
                        rtts.append(ms)
                        LocalMetrics.noteRtt(ms)
                    }
                }
            } else {
                Log.out("creds: none (skip link RTT)")
            }
            let sorted = rtts.sorted()
            Log.out("endpoint: \(endpoint) rtt_samples=\(rtts) p50=\(sorted.isEmpty ? "-" : "\(sorted[sorted.count / 2])")")

            if !args.contains("--no-backfill") {
                Log.out("backfill: \(LocalMetrics.importPowerLogHistory()) buckets from pmset log")
            }
            let live = LocalMetrics.sample()
            let rows = LocalMetrics.all()
            Log.out("live: bucket=\(live.bucketMs) (\(clockLabel(atMs: live.bucketMs))) battery=\(live.batteryPct.map { "\($0)%" } ?? "-")"
                  + " charging=\(live.charging) pingP50=\(live.pingP50Ms.map { "\($0)ms" } ?? "-")"
                  + " reconnects=\(live.reconnects) rssMb=\(live.rssMb) webviews=\(live.webviewsRunning)")

            let series = BatterySeries.build(rows)
            Log.out("battery-card: state=\(stateName(series.state)) now=\(series.nowText ?? "-")"
                  + " window=\(series.startBucketMs ?? 0)→\(series.endBucketMs ?? 0) n=\(series.points.count)"
                  + " values=[\(series.points.map { "\($0.pct)%" }.joined(separator: ","))]"
                  + " slope=\(series.slopePerHour.map { String(format: "%.2f%%/h", $0) } ?? "-")")

            let heat = HeatmapData.build(rows: rows, now: LocalMetrics.nowMs())
            let tiers = heat.tierCounts.sorted { $0.key < $1.key }.map { "\($0.key)=\($0.value)" }.joined(separator: ",")
            Log.out("heatmap-card: window=\(heat.startBucketMs)→\(heat.endBucketMs) anyData=\(heat.anyData)"
                  + " cells=\(heat.cells.count) tiers={\(tiers)}")

            let emptyHeat = HeatmapData.build(rows: [], now: LocalMetrics.nowMs())
            Log.out("empty: battery state=\(stateName(BatterySeries.build([]).state))"
                  + " text=\"\(L10n.t("还没有样本——开着 App 就会落下第一个。"))\";"
                  + " heatmap anyData=\(emptyHeat.anyData) text=\"\(L10n.t("这个窗口还没有采样。"))\"")
            Log.out("store: \(rows.count) rows at \(Log.directory.appendingPathComponent("metrics.json").path)")
            Log.out("maintenance-probe ok")
            exit(0)
        }
        dispatchMain()
    }

    private static func stateName(_ s: BatteryCardState) -> String {
        switch s {
        case .empty: return "empty"
        case .onePoint: return "onePoint"
        case .line: return "line"
        }
    }
}
