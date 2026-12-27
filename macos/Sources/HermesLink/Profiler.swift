import Foundation

/// 启动参数（目前只有复现用的 `--open-chat`）。
enum LaunchArgs {
    /// `node/profile`；非空时 App 启动后直接打开这个会话。
    nonisolated(unsafe) static var openChat: String = ""
}

/// 极轻的"这一屏多久重算一次"计数器。
///
/// 为什么需要：mac 端出现过"整个 App 100% CPU、转圈"的状态，sample 显示主线程全程在
/// `ChatView.body` 的 ForEach 闭包里，但看不出是"一次 pass 太慢"还是"pass 停不下来"。
/// 打开 `HERMESLINK_PROFILE=1` 后每 5 秒往日志写一行：次数、平均间隔、最慢间隔。
/// 默认关闭，不生效时代价只有一次静态判断。
enum Profiler {
    private static let enabled = ProcessInfo.processInfo.environment["HERMESLINK_PROFILE"] == "1"
    private static let queue = DispatchQueue(label: "hermeslink.profiler")
    nonisolated(unsafe) private static var last: Date?
    nonisolated(unsafe) private static var count = 0
    nonisolated(unsafe) private static var maxGap: TimeInterval = 0
    nonisolated(unsafe) private static var windowStart = Date()

    static func mark(_ label: String) {
        guard enabled else { return }
        let now = Date()
        queue.async {
            if let l = last {
                let gap = now.timeIntervalSince(l)
                if gap > maxGap { maxGap = gap }
            }
            last = now
            count += 1
            let span = now.timeIntervalSince(windowStart)
            if span >= 5 {
                Log.write(String(format: "profile %@: %d 次/%.1fs（间隔 平均 %.0fms 最大 %.0fms）",
                                 label, count, span, span * 1000 / Double(max(1, count)), maxGap * 1000))
                count = 0
                maxGap = 0
                windowStart = now
            }
        }
    }
}
