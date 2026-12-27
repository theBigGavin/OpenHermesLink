import Foundation
import IOKit.ps

/// macOS 侧本机指标采集/存储：**镜像** Android `Metrics.kt` —— 同字段、15 分钟一桶、留 14 天，
/// 只写本机文件、不上传。读不到写 nil（不写 0）：电量走 IOKit；连通走本窗口链路往返 p50，
/// 一次都没有 = nil，热力图据此区分"没连上"与"连得慢"。
enum LocalMetrics {
    static let bucketMs = DashMetrics.bucketMs
    static let keepMs = DashMetrics.keepMs
    private static let lock = NSLock()
    nonisolated(unsafe) private static var rtts: [Int] = []
    nonisolated(unsafe) private static var reconnects = 0
    nonisolated(unsafe) private static var outboxPeak = 0
    private static let storeURL = Log.directory.appendingPathComponent("metrics.json")

    static func nowMs() -> Int64 { Int64(Date().timeIntervalSince1970 * 1000) }
    static func bucketOf(_ now: Int64) -> Int64 { DashMetrics.bucketOf(now) }

    static func noteRtt(_ ms: Int) {
        lock.lock(); defer { lock.unlock() }
        if ms >= 0 && ms <= 60_000 { rtts.append(ms) }
    }
    static func noteDisconnect() { lock.lock(); reconnects += 1; lock.unlock() }
    static func noteOutbox(_ count: Int) { lock.lock(); if count > outboxPeak { outboxPeak = count }; lock.unlock() }

    /// IOKit 电源快照 → (电量 %, 是否接电)。与 Android BatteryManager 同语义。
    static func battery() -> (pct: Int?, charging: Bool) {
        guard let snapshot = IOPSCopyPowerSourcesInfo()?.takeRetainedValue(),
              let list = IOPSCopyPowerSourcesList(snapshot)?.takeRetainedValue() as? [CFTypeRef] else {
            return (nil, false)
        }
        for ps in list {
            guard let d = IOPSGetPowerSourceDescription(snapshot, ps)?.takeUnretainedValue() as? [String: Any],
                  (d[kIOPSTypeKey] as? String) == kIOPSInternalBatteryType else { continue }
            let cur = d[kIOPSCurrentCapacityKey] as? Int
            let max = d[kIOPSMaxCapacityKey] as? Int
            return ((cur != nil && (max ?? 0) > 0) ? Int((Double(cur!) * 100 / Double(max!)).rounded()) : nil,
                    (d[kIOPSPowerSourceStateKey] as? String) == kIOPSACPowerValue)
        }
        return (nil, false)
    }

    static func rssMb() -> Int {
        var info = mach_task_basic_info()
        var count = mach_msg_type_number_t(MemoryLayout<mach_task_basic_info>.size / MemoryLayout<natural_t>.size)
        let kr = withUnsafeMutablePointer(to: &info) {
            $0.withMemoryRebound(to: integer_t.self, capacity: Int(count)) {
                task_info(mach_task_self_, task_flavor_t(MACH_TASK_BASIC_INFO), $0, &count)
            }
        }
        return kr == KERN_SUCCESS ? Int(info.resident_size / 1_048_576) : 0
    }
    @MainActor static func webviewsRunning() -> Int { MiniAppSessionHost.shared.model.openCount }

    /// 采样一次并写当前桶（镜像 Android `Metrics.sample`；同桶 REPLACE）。
    @discardableResult
    @MainActor
    static func sample(now: Int64 = LocalMetrics.nowMs()) -> MetricRow {
        lock.lock()
        let snapshot = rtts.sorted()
        rtts.removeAll()
        let dis = reconnects; reconnects = 0
        let peak = outboxPeak; outboxPeak = 0
        lock.unlock()
        let b = battery()
        let row = MetricRow(bucketMs: bucketOf(now), batteryPct: b.pct, charging: b.charging,
                            pingP50Ms: snapshot.isEmpty ? nil : snapshot[snapshot.count / 2],
                            reconnects: dis, outboxPeak: peak, webviewsRunning: webviewsRunning(),
                            firstRowsMs: nil, rssMb: rssMb())
        merge([row], pruneNow: now)
        return row
    }

    static func all() -> [MetricRow] {
        guard let data = try? Data(contentsOf: storeURL),
              let rows = try? JSONDecoder().decode([MetricRow].self, from: data) else { return [] }
        return rows
    }
    static func rows(since: Int64) -> [MetricRow] { all().filter { $0.bucketMs >= since } }

    /// 同桶后写覆盖（Android REPLACE），并按 14 天窗口裁剪。
    static func merge(_ newRows: [MetricRow], pruneNow: Int64 = LocalMetrics.nowMs()) {
        lock.lock(); defer { lock.unlock() }
        var byBucket: [Int64: MetricRow] = [:]
        for r in all() { byBucket[r.bucketMs] = r }
        for r in newRows { byBucket[r.bucketMs] = r }
        let sorted = byBucket.values.filter { $0.bucketMs >= pruneNow - keepMs }.sorted { $0.bucketMs < $1.bucketMs }
        if let data = try? JSONEncoder().encode(sorted) { try? data.write(to: storeURL) }
    }

    static func reset() {
        lock.lock(); defer { lock.unlock() }
        rtts.removeAll(); reconnects = 0; outboxPeak = 0
        try? FileManager.default.removeItem(at: storeURL)
    }

    /// 从 `pmset -g log` 导入真机历史电量（值/时间来自本机电源日志，不回填当前桶；探针用）。
    @discardableResult
    static func importPowerLogHistory(pruneNow: Int64 = LocalMetrics.nowMs()) -> Int {
        guard let text = shell("/usr/bin/pmset", ["-g", "log"]) else { return 0 }
        let pattern = "^(\\d{4}-\\d{2}-\\d{2} \\d{2}:\\d{2}:\\d{2} [+-]\\d{4}).*Using (AC|Batt)\\(Charge: (\\d+)\\)"
        guard let re = try? NSRegularExpression(pattern: pattern, options: [.anchorsMatchLines]) else { return 0 }
        let fmt = DateFormatter()
        fmt.dateFormat = "yyyy-MM-dd HH:mm:ss Z"
        var byBucket: [Int64: MetricRow] = [:]
        let ns = text as NSString
        re.enumerateMatches(in: text, range: NSRange(location: 0, length: ns.length)) { m, _, _ in
            guard let m, let dt = fmt.date(from: ns.substring(with: m.range(at: 1))),
                  let charge = Int(ns.substring(with: m.range(at: 3))) else { return }
            let bucket = bucketOf(Int64(dt.timeIntervalSince1970 * 1000))
            if bucket >= bucketOf(pruneNow) { return }
            byBucket[bucket] = MetricRow(bucketMs: bucket, batteryPct: charge,
                                         charging: ns.substring(with: m.range(at: 2)) == "AC",
                                         pingP50Ms: nil, reconnects: 0, outboxPeak: 0,
                                         webviewsRunning: 0, firstRowsMs: nil, rssMb: 0)
        }
        guard !byBucket.isEmpty else { return 0 }
        merge(Array(byBucket.values), pruneNow: pruneNow)
        return byBucket.count
    }

    private static func shell(_ path: String, _ args: [String]) -> String? {
        let p = Process()
        p.executableURL = URL(fileURLWithPath: path)
        p.arguments = args
        let pipe = Pipe()
        p.standardOutput = pipe
        p.standardError = Pipe()
        guard (try? p.run()) != nil else { return nil }
        let data = pipe.fileHandleForReading.readDataToEndOfFile()
        p.waitUntilExit()
        return String(data: data, encoding: .utf8)
    }
}
