import XCTest
@testable import HermesLink

/// 维护面板（M-5）：指标行 → 卡片数据（空态/缺窗口）+ 热力图分档边界。口径与 Android 一致。
final class MaintenanceDashboardsTests: XCTestCase {
    private let b: Int64 = DashMetrics.bucketMs   // 15 分钟

    private func row(_ bucket: Int64, pct: Int? = nil, charging: Bool = false,
                     p50: Int? = nil, reconnects: Int = 0) -> MetricRow {
        MetricRow(bucketMs: bucket, batteryPct: pct, charging: charging, pingP50Ms: p50,
                  reconnects: reconnects, outboxPeak: 0, webviewsRunning: 0, firstRowsMs: nil, rssMb: 0)
    }

    // 桶对齐：同一窗口内多次采样只更新同一行（Android `Metrics.bucketOf`）。
    func testBucketAlignsDown() {
        XCTAssertEqual(DashMetrics.bucketOf(0), 0)
        XCTAssertEqual(DashMetrics.bucketOf(b - 1), 0)
        XCTAssertEqual(DashMetrics.bucketOf(b), b)
        XCTAssertEqual(DashMetrics.bucketOf(b + 12345), b)
    }

    // ① 指标行 → 卡片数据：空态（含只有 ping 行 = 没有电量数据）。
    func testBatteryEmptyState() {
        let none = BatterySeries.build([])
        XCTAssertEqual(none.state, .empty)
        XCTAssertNil(none.latest)
        XCTAssertNil(none.slopePerHour)
        XCTAssertNil(none.nowText)
        XCTAssertEqual(BatterySeries.build([row(b, p50: 12)]).state, .empty)
    }

    // ① 只有一个样本：给现读数，不给曲线。
    func testBatteryOnePoint() {
        let s = BatterySeries.build([row(b, pct: 80, charging: true)])
        XCTAssertEqual(s.state, .onePoint)
        XCTAssertEqual(s.latest?.pct, 80)
        XCTAssertEqual(s.startBucketMs, b)
        XCTAssertEqual(s.endBucketMs, b)
        XCTAssertNil(s.slopePerHour)
        XCTAssertEqual(s.nowText?.hasPrefix("80%"), true)
    }

    // ① 多个样本：按时间排序、过滤缺 batteryPct 的行（不插值成 0），给出窗口与斜率。
    func testBatterySeriesWindowAndSlope() {
        let rows = [row(b + 2 * b, pct: 60), row(b, pct: 80), row(b + b, p50: 20), row(b + b, pct: 70)]
        let s = BatterySeries.build(rows)
        XCTAssertEqual(s.state, .line)
        XCTAssertEqual(s.points.map { $0.pct }, [80, 70, 60])
        XCTAssertEqual(s.startBucketMs, b)
        XCTAssertEqual(s.endBucketMs, b + 2 * b)
        XCTAssertEqual(s.slopePerHour ?? -1, 40.0, accuracy: 0.0001)   // 0.5h 掉 20%
    }

    // 斜率阈值与 Android 同：跨度 ≤ 0.2h 不给斜率（同桶两行 = 跨度 0）。
    func testBatterySlopeThreshold() {
        let s = BatterySeries.build([row(b, pct: 90), row(b, pct: 50)])
        XCTAssertEqual(s.state, .line)
        XCTAssertNil(s.slopePerHour)
    }

    // ② 分档边界：照 Android `LATENCY_STEPS = [50,150,400,1000]`；missing 与 down 分开。
    func testHeatTierBoundariesAndMissingVsDown() {
        XCTAssertEqual(HeatTier.of(row(b, p50: 50)), .latency(0))
        XCTAssertEqual(HeatTier.of(row(b, p50: 51)), .latency(1))
        XCTAssertEqual(HeatTier.of(row(b, p50: 150)), .latency(1))
        XCTAssertEqual(HeatTier.of(row(b, p50: 151)), .latency(2))
        XCTAssertEqual(HeatTier.of(row(b, p50: 400)), .latency(2))
        XCTAssertEqual(HeatTier.of(row(b, p50: 401)), .latency(3))
        XCTAssertEqual(HeatTier.of(row(b, p50: 1001)), .latency(3))
        XCTAssertEqual(HeatTier.of(nil), .missing)
        XCTAssertEqual(HeatTier.of(row(b)), .missing)
        XCTAssertEqual(HeatTier.of(row(b, reconnects: 1)), .down)
        XCTAssertEqual(HeatTier.of(row(b, p50: 900, reconnects: 2)), .latency(3))
    }

    // 窗口形状：7 天 × 96 格 = 672；最右一列 = 现在。缺窗口留 missing，不插值。
    func testHeatmapWindowShapeAndGaps() {
        let now = DashMetrics.bucketOf(1_700_000_000_000)
        let empty = HeatmapData.build(rows: [], now: now)
        XCTAssertEqual(empty.cells.count, 672)
        XCTAssertEqual(empty.endBucketMs, now)
        XCTAssertEqual(empty.startBucketMs, now - Int64(672 - 1) * b)
        XCTAssertFalse(empty.anyData)
        XCTAssertEqual(empty.tierCounts["missing"], 672)

        let h = HeatmapData.build(rows: [row(now, p50: 200), row(now - 3 * b, p50: 30)], now: now)
        func tier(_ bucket: Int64) -> HeatTier? { h.cells.first { $0.bucketMs == bucket }?.tier }
        XCTAssertEqual(tier(now), .latency(2))
        XCTAssertEqual(tier(now - 3 * b), .latency(0))
        XCTAssertEqual(tier(now - b), .missing)
        XCTAssertTrue(h.anyData)
        XCTAssertEqual(h.tierCounts["latency0"], 1)
        XCTAssertEqual(h.tierCounts["latency2"], 1)
        XCTAssertEqual(h.tierCounts["missing"], 670)
    }

    // anyData：只有"连上过/断过"的证据才算有数据。
    func testHeatmapAnyData() {
        XCTAssertTrue(HeatmapData.build(rows: [row(b, p50: 10)], now: b).anyData)
        XCTAssertTrue(HeatmapData.build(rows: [row(b, reconnects: 1)], now: b).anyData)
        XCTAssertFalse(HeatmapData.build(rows: [row(b, pct: 50)], now: b).anyData)
    }
}
