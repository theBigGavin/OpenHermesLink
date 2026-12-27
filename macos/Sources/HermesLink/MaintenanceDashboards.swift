import SwiftUI

// 维护面板（mac）：两张小卡，与 Android `MaintenanceDashboards.kt` 同一批指标行、同一聚合窗口、
// 同一空态文案语义。MetricRow 字段对齐 Android `MetricEntity`，分档照抄 LATENCY_STEPS。
struct MetricRow: Codable, Equatable {
    var bucketMs: Int64
    var batteryPct: Int?
    var charging: Bool
    var pingP50Ms: Int?   // 该桶链路往返 p50；null = 这个窗口一次都没连上
    var reconnects: Int
    var outboxPeak: Int
    var webviewsRunning: Int
    var firstRowsMs: Int?
    var rssMb: Int
}

/// 与 Android `Metrics` 同口径的窗口常量：15 分钟一桶、留 14 天、热力图 7 天 × 96 格。
enum DashMetrics {
    static let bucketMs: Int64 = 15 * 60_000
    static let keepMs: Int64 = 14 * 24 * 60 * 60 * 1000
    static let slotsPerDay = 96
    static let heatmapDays = 7
    static let latencySteps = [50, 150, 400, 1000]   // Android LATENCY_STEPS

    static func bucketOf(_ now: Int64) -> Int64 { now / bucketMs * bucketMs }
    static func startBucket(now: Int64) -> Int64 { bucketOf(now) - Int64(heatmapDays * slotsPerDay - 1) * bucketMs }

    static func rangeLabel(startMs: Int64, endMs: Int64) -> String {
        let f = DateFormatter()
        f.dateFormat = "MM-dd"
        let a = Date(timeIntervalSince1970: Double(startMs) / 1000)
        let b = Date(timeIntervalSince1970: Double(endMs) / 1000)
        return "\(f.string(from: a)) → \(f.string(from: b))"
    }
}

struct BatteryPoint: Equatable { let bucketMs: Int64; let pct: Int; let charging: Bool }
enum BatteryCardState: Equatable { case empty, onePoint, line }

/// 与 Android `BatteryChartCard` 同口径：先给当前读数，曲线/斜率是第二层信息。
struct BatterySeries: Equatable {
    let points: [BatteryPoint]
    var state: BatteryCardState { points.isEmpty ? .empty : (points.count < 2 ? .onePoint : .line) }
    var latest: BatteryPoint? { points.last }
    var startBucketMs: Int64? { points.first?.bucketMs }
    var endBucketMs: Int64? { points.last?.bucketMs }

    /// 与 Android 同：跨度 > 0.2 小时才给斜率（每小时掉电百分数），否则 nil。
    var slopePerHour: Double? {
        guard let first = points.first, let last = points.last else { return nil }
        let hours = Double(last.bucketMs - first.bucketMs) / 3_600_000
        guard hours > 0.2 else { return nil }
        return Double(first.pct - last.pct) / hours
    }
    var nowText: String? {
        guard let l = latest else { return nil }
        return "\(l.pct)% · \(l.charging ? L10n.t("充电中") : L10n.t("使用电池"))"
    }
    static func build(_ rows: [MetricRow]) -> BatterySeries {
        BatterySeries(points: rows.filter { $0.batteryPct != nil }.sorted { $0.bucketMs < $1.bucketMs }
            .map { BatteryPoint(bucketMs: $0.bucketMs, pct: $0.batteryPct ?? 0, charging: $0.charging) })
    }
}

/// 分档与 Android 一致：missing 无采样；down 有断但一次成功往返都没有；latency(depth) 按 LATENCY_STEPS。
enum HeatTier: Equatable {
    case missing, down
    case latency(Int)
    static func of(_ row: MetricRow?) -> HeatTier {
        guard let row else { return .missing }
        guard let p50 = row.pingP50Ms else { return row.reconnects == 0 ? .missing : .down }
        return .latency(DashMetrics.latencySteps.firstIndex { p50 <= $0 } ?? (DashMetrics.latencySteps.count - 1))
    }
    var label: String {
        switch self {
        case .missing: return "missing"
        case .down: return "down"
        case .latency(let depth): return "latency\(depth)"
        }
    }
}

struct HeatCell: Equatable { let bucketMs: Int64; let tier: HeatTier }

struct HeatmapData: Equatable {
    let startBucketMs: Int64
    let endBucketMs: Int64
    let cells: [HeatCell]
    let anyData: Bool
    static let windowBuckets = DashMetrics.heatmapDays * DashMetrics.slotsPerDay

    var tierCounts: [String: Int] {
        var out: [String: Int] = [:]
        for c in cells { out[c.tier.label, default: 0] += 1 }
        return out
    }
    static func build(rows: [MetricRow], now: Int64) -> HeatmapData {
        var byBucket: [Int64: MetricRow] = [:]   // Android associateBy：同桶后者覆盖
        for r in rows { byBucket[DashMetrics.bucketOf(r.bucketMs)] = r }
        let start = DashMetrics.startBucket(now: now)
        var cells: [HeatCell] = []
        cells.reserveCapacity(windowBuckets)
        for day in 0..<DashMetrics.heatmapDays {
            for slot in 0..<DashMetrics.slotsPerDay {
                let bucket = start + Int64(day * DashMetrics.slotsPerDay + slot) * DashMetrics.bucketMs
                cells.append(HeatCell(bucketMs: bucket, tier: HeatTier.of(byBucket[bucket])))
            }
        }
        return HeatmapData(startBucketMs: start, endBucketMs: start + Int64(windowBuckets - 1) * DashMetrics.bucketMs,
                           cells: cells, anyData: rows.contains { $0.pingP50Ms != nil || $0.reconnects > 0 })
    }
}

/// 卡壳：统一圆角、底色与内留白，两张图共用（Android `DashCard`）。
private struct DashCard<Content: View>: View {
    let header: String
    let trailing: String?
    @Environment(\.colorScheme) private var scheme
    @ViewBuilder var content: Content
    var body: some View {
        VStack(alignment: .leading, spacing: Ux.space2xs) {
            HStack(alignment: .center) {
                Text(L10n.t(header)).font(.system(size: Ux.labelSp, weight: .medium))
                    .foregroundStyle(Ux.onSurfaceVariant(scheme))
                Spacer(minLength: Ux.spaceXs)
                if let trailing {
                    Text(trailing).font(.system(size: Ux.labelSp, weight: .medium))
                        .foregroundStyle(Ux.onSurfaceVariant(scheme).opacity(0.8))
                }
            }
            content
        }
        .padding(Ux.spaceSm).frame(maxWidth: .infinity, alignment: .leading)
        .background(Ux.surfaceContainer(scheme))
        .clipShape(RoundedRectangle(cornerRadius: Ux.radiusCard))
        .overlay(RoundedRectangle(cornerRadius: Ux.radiusCard)
            .stroke(Ux.outlineVariant(scheme).opacity(0.6), lineWidth: Ux.hairline))
    }
}

/// 耗电趋势卡（Android `BatteryChartCard` 同口径）。
struct BatteryChartCard: View {
    let series: BatterySeries
    let header: String
    @Environment(\.colorScheme) private var scheme
    var body: some View {
        DashCard(header: header, trailing: series.nowText) {
            if series.points.count < 2 {
                hint(series.points.isEmpty ? L10n.t("还没有样本——开着 App 就会落下第一个。")
                                           : L10n.t("目前只有 1 个样本，等下一个 15 分钟的采样后就会出现曲线。"))
            } else {
                Canvas { ctx, size in
                    let grid = Ux.onSurfaceVariant(scheme).opacity(0.15)
                    for i in 0..<3 {
                        var p = Path()
                        p.move(to: CGPoint(x: 0, y: size.height * CGFloat(i) / 2))
                        p.addLine(to: CGPoint(x: size.width, y: size.height * CGFloat(i) / 2))
                        ctx.stroke(p, with: .color(grid), lineWidth: Ux.hairline)
                    }
                    let first = series.points.first?.bucketMs ?? 0
                    let span = max(Int64(1), (series.points.last?.bucketMs ?? first) - first)
                    var line = Path()
                    for (i, pt) in series.points.enumerated() {
                        let x = CGFloat(Double(pt.bucketMs - first) / Double(span)) * size.width
                        let y = size.height * (1 - CGFloat(pt.pct) / 100)
                        if i == 0 { line.move(to: CGPoint(x: x, y: y)) } else { line.addLine(to: CGPoint(x: x, y: y)) }
                    }
                    ctx.stroke(line, with: .color(Ux.primary(scheme)), lineWidth: 3)
                }
                .frame(height: Ux.spaceXl * 2).padding(.top, Ux.space2xs)
                if let slope = series.slopePerHour {
                    Text(String(format: L10n.t("每小时掉电 %1$.1f%%"), slope))
                        .font(.system(size: Ux.bodySmSp)).foregroundStyle(Ux.onSurfaceVariant(scheme))
                        .padding(.top, Ux.space2xs)
                }
            }
        }
    }
    private func hint(_ text: String) -> some View {
        Text(text).font(.system(size: Ux.bodySmSp)).foregroundStyle(Ux.onSurfaceVariant(scheme))
            .frame(maxWidth: .infinity, alignment: .leading).padding(.top, Ux.space2xs)
    }
}

/// 连通性热力图卡（Android `ConnectivityHeatmapCard` 同口径）。空态区分「没有数据」(missing /
/// 图例 `emptyLabel`) 与「没连上」(down = strong 档)。
struct ConnectivityHeatmapCard: View {
    let data: HeatmapData
    let header: String
    let emptyLabel: String
    @Environment(\.colorScheme) private var scheme
    var body: some View {
        let strong = Ux.primary(scheme)
        let faint = Ux.primary(scheme).opacity(0.16)
        let missing = Ux.onSurfaceVariant(scheme).opacity(0.22)
        let marker = Ux.onSurfaceVariant(scheme).opacity(0.5)
        DashCard(header: header, trailing: DashMetrics.rangeLabel(startMs: data.startBucketMs, endMs: data.endBucketMs)) {
            Canvas { ctx, size in
                let gap: CGFloat = 1
                let rowH = size.height / CGFloat(DashMetrics.heatmapDays) - gap
                let cell = size.width / CGFloat(DashMetrics.slotsPerDay) - gap
                for (i, c) in data.cells.enumerated() {
                    let color: Color
                    switch c.tier {
                    case .missing: color = missing
                    case .down: color = strong
                    case .latency(let depth): color = faint.opacity(0.16 + 0.21 * Double(depth))
                    }
                    ctx.fill(Path(CGRect(x: CGFloat(i % DashMetrics.slotsPerDay) * (cell + gap),
                                         y: CGFloat(i / DashMetrics.slotsPerDay) * (rowH + gap),
                                         width: cell, height: rowH)), with: .color(color))
                }
                var p = Path()
                p.move(to: CGPoint(x: size.width - cell, y: 0))
                p.addLine(to: CGPoint(x: size.width - cell, y: size.height))
                ctx.stroke(p, with: .color(marker), lineWidth: 2)
            }
            .frame(height: Ux.spaceXl * 1.6).padding(.top, Ux.space2xs)
            if !data.anyData {
                Text(L10n.t("这个窗口还没有采样。")).font(.system(size: Ux.bodySmSp))
                    .foregroundStyle(Ux.onSurfaceVariant(scheme))
                    .frame(maxWidth: .infinity, alignment: .leading).padding(.top, Ux.space2xs)
            }
            HStack(spacing: Ux.spaceSm) {
                LegendItem(text: L10n.t("快"), color: faint.opacity(0.37))
                LegendItem(text: L10n.t("慢 / 断"), color: strong)
                LegendItem(text: emptyLabel, color: missing)
            }.padding(.top, Ux.space2xs)
        }
    }
}

private struct LegendItem: View {
    let text: String
    let color: Color
    @Environment(\.colorScheme) private var scheme
    var body: some View {
        HStack(spacing: Ux.space2xs) {
            Canvas { ctx, size in ctx.fill(Path(CGRect(origin: .zero, size: size)), with: .color(color)) }
                .frame(width: Ux.spaceXs, height: Ux.spaceXs)
            Text(text).font(.system(size: Ux.labelSp, weight: .medium)).foregroundStyle(Ux.onSurfaceVariant(scheme))
        }
    }
}

/// 仪表盘段落内容：采样后读本机指标行，两张卡同源。外层用 `SettingsGroup` 包住。
struct MaintenanceDashboardCards: View {
    @EnvironmentObject private var state: AppState
    @State private var rows: [MetricRow] = []
    var body: some View {
        VStack(alignment: .leading, spacing: Ux.spaceSm) {
            BatteryChartCard(series: BatterySeries.build(rows), header: "耗电（最近 7 天，15 分钟一格）")
            ConnectivityHeatmapCard(data: HeatmapData.build(rows: rows, now: LocalMetrics.nowMs()),
                                    header: "与服务连通性（15 分钟一格）", emptyLabel: L10n.t("无数据"))
        }
        .task {
            await sample()
            while !Task.isCancelled {
                try? await Task.sleep(nanoseconds: UInt64(DashMetrics.bucketMs) * 1_000_000)
                await sample()
            }
        }
    }
    /// 与 Android `sampleLoop` 同语义：读实时电量 + 本窗口链路往返，写当前桶。
    @MainActor private func sample() async {
        if let api = state.probeAPI {
            for _ in 0..<3 {
                let t0 = Date()
                if (try? await api.healthz()) != nil { LocalMetrics.noteRtt(Int(Date().timeIntervalSince(t0) * 1000)) }
            }
        }
        LocalMetrics.sample()
        rows = LocalMetrics.rows(since: LocalMetrics.nowMs() - DashMetrics.keepMs)
    }
}
