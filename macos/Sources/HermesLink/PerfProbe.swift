import Foundation
import AppKit
import SwiftUI

/// 设置 → 诊断 → **性能测试**：用真实数据量一遍每条热路径，把结果写进日志文件。
///
/// 为什么要有它：这次"整个 App 转圈"的问题，追了整整一轮才定位 —— 先靠系统 hang 报告，
/// 再靠临时打的 `HERMESLINK_PROFILE=1` 计数。这些都不该每次重复劳动：使用者点一下按钮，
/// 就能拿到一份"这台上、这个会话规模下，各段耗时是多少"的读数，贴给我即可。
///
/// 只测**不改变任何状态**：不写消息、不改游标、不落盘缓存。跑完生成：
/// `~/Library/Logs/HermesLink/perf-<时间>.log`，同时把摘要写进 app.log（便于随日志一起上传）。
enum PerfProbe {

    struct Report {
        var lines: [String]
        var path: String
        var summary: String { lines.joined(separator: "\n") }
    }

    /// CLI 入口：`HermesLink --perf` 跑完打印报告并退出。
    /// 这样"测一次性能"不需要有人坐在屏幕前点按钮，远端也能取读数。
    static func runCLIAndExit() -> Never {
        Task { @MainActor in
            let state = AppState()
            // 只读缓存：CLI 里连网关（WebSocket）会按退避重试，命令永远不返回（实测超时）。
            // 但网络往返这一段需要 REST 凭据 —— 只解析端点、建 API 客户端，不建长连接。
            state.loadCacheForProbe()
            state.prepareProbeNetwork()
            let report = await run(state: state)
            Log.out(report.summary)
            Log.out("")
            Log.out(report.path)
            exit(0)
        }
        dispatchMain()
    }

    @MainActor
    static func run(state: AppState) async -> Report {
        var out: [String] = []
        let started = Date()
        out.append("HermesLink 性能测试  \(ISO8601DateFormatter().string(from: started))")
        out.append("版本 \(Updater.currentVersion) (\(Updater.currentBuild))"
                   + "  macOS \(ProcessInfo.processInfo.operatingSystemVersionString)")

        // ---- 1. 数据规模：所有耗时都跟它强相关，必须写在最前面 ----
        let threads = state.threads
        let totalRows = threads.values.reduce(0) { $0 + $1.count }
        let largest = threads.max { $0.value.count < $1.value.count }
        let cacheBytes = (try? FileManager.default.attributesOfItem(atPath: ThreadCache.path) [.size] as? Int) ?? nil
        out.append("")
        out.append("[规模]")
        out.append("  会话 \(threads.count) 个，缓存消息 \(totalRows) 条，缓存文件 \(cacheBytes ?? 0) 字节")
        if let largest {
            out.append("  最大会话 \(largest.key)：\(largest.value.count) 条")
        }

        // ---- 2. 分组/日分隔（这次卡死的直接原因所在） ----
        var groupingMs = 0.0
        if let largest {
            let rows = largest.value
            out.append("")
            out.append("[分组 stamps + dayBreaks]  \(largest.key)  \(rows.count) 行 × 5 次")
            var times: [Double] = []
            for _ in 0..<5 {
                let t0 = Date()
                _ = ChatGrouping.stamps(for: rows)
                _ = ChatGrouping.dayBreaks(for: rows)
                times.append(Date().timeIntervalSince(t0) * 1000)
            }
            out.append("  " + times.map { String(format: "%.1fms", $0) }.joined(separator: " / "))
            out.append("  → 一次 body 里只允许算一遍，最小 \(String(format: "%.1fms", times.min() ?? 0))")
            groupingMs = times.min() ?? 0
        }

        // ---- 3. 日期解析（历史事故：每行 new 一个 ISO8601DateFormatter） ----
        let stamp = largest?.value.last?.at ?? "2026-10-30T09:03:00.123456+00:00"
        var t0 = Date()
        for _ in 0..<2000 { _ = WireDate.parse(stamp) }
        let timeParseMs = Date().timeIntervalSince(t0) * 1000
        out.append("")
        out.append("[日期解析]  2000 次 \(String(format: "%.1fms", timeParseMs))"
                   + "（>200ms 说明又在热路径里 new 格式化器了）")

        // ---- 4. Markdown：取最长的正文 ----
        let longestText = threads.values.flatMap { $0 }.map(\.text).max { $0.count < $1.count } ?? ""
        t0 = Date()
        for _ in 0..<20 { _ = MarkdownParser.parse(longestText) }
        let mdMs = Date().timeIntervalSince(t0) * 1000 / 20
        out.append("")
        out.append("[Markdown]  最长正文 \(longestText.count) 字符，单次 \(String(format: "%.2fms", mdMs))")

        // ---- 5. 引用查找（每行一次，O(n) 会变成 O(n²)） ----
        if let largest {
            let rows = largest.value
            t0 = Date()
            var hits = 0
            for row in rows where state.quote(for: row) != nil { hits += 1 }
            out.append("")
            out.append("[引用查找]  \(rows.count) 行全表 \(String(format: "%.1fms", Date().timeIntervalSince(t0) * 1000))"
                       + "，命中 \(hits)")
        }

        // ---- 6. 文本测量（气泡宽度靠它） ----
        if !longestText.isEmpty {
            t0 = Date()
            for _ in 0..<20 { _ = TextMeasure.width(String(longestText.prefix(600)), size: 13) }
            out.append("")
            out.append("[文本测量]  最长正文 20 次 \(String(format: "%.1fms", Date().timeIntervalSince(t0) * 1000))")
        }

        // ---- 7. 渲染：把最近 200 行真的画一遍（eager，最接近"整屏重算"的成本） ----
        if let largest {
            let rows = Array(largest.value.suffix(60))
            let view = ChatTranscript(rows: rows, quoteFor: { m in rows.first { $0.msgId == m.replyTo } },
                                      deliveredUpTo: rows.last?.seq ?? 0, running: false, draft: nil,
                                      eager: true, unreadFrom: 0, selecting: false, selected: [])
                .frame(width: 820, height: 1200)
                .environment(\.eagerRender, true)
                .environment(\.contentColumnWidth, 820)
                // 必须带上 AppState：气泡里的 AttachmentView 用 @EnvironmentObject 取它，
                // 缺了会走 EnvironmentObject.error() → 直接 SIGTRAP（实测点"性能测试"就崩）。
                .environmentObject(state)
            t0 = Date()
            let renderer = ImageRenderer(content: view)
            renderer.scale = 1
            _ = renderer.nsImage?.tiffRepresentation?.count
            out.append("")
            out.append("[渲染·平台特有]  \(rows.count) 行离屏渲染 \(String(format: "%.0fms", Date().timeIntervalSince(t0) * 1000))"
                       + "（约 \(String(format: "%.1f", Date().timeIntervalSince(t0) * 1000 / Double(max(1, rows.count))))ms/行）")
        }

        // ---- 8. 网络：一次 contacts 往返 ----
        t0 = Date()
        if let api = state.probeAPI {
            let ok = (try? await api.contacts()) != nil
            out.append("")
            out.append("[网络]  /api/v1/contacts 往返 \(String(format: "%.0fms", Date().timeIntervalSince(t0) * 1000))"
                       + (ok ? "" : "（失败）") + "，端点 \(state.probeEndpoint)")
        } else {
            out.append("")
            out.append("[网络]  未连接，跳过")
        }

        // ---- 统一指标（0.6.2）：与 Android 同一组字段名 ----
        // store_ms  = 缓存解码 200 条（Android 是 DB 读一屏 200 条 —— 同一个"打开会话"语义）
        // firstpaint_ms = 首屏模型就绪（200 行的 stamps+dayBreaks），不含 GPU 绘制
        var storeMs = 0.0
        var firstPaintMs = 0.0
        var rssMb = 0.0
        if let largest {
            let window = Array(largest.value.suffix(200))
            let enc = JSONEncoder()
            storeMs = (0..<5).map { _ in
                let t = Date()
                if let data = try? enc.encode(window) { _ = try? JSONDecoder().decode([Msg].self, from: data) }
                return Date().timeIntervalSince(t) * 1000
            }.min() ?? 0
            firstPaintMs = (0..<5).map { _ in
                let t = Date()
                _ = ChatGrouping.stamps(for: window)
                _ = ChatGrouping.dayBreaks(for: window)
                return Date().timeIntervalSince(t) * 1000
            }.min() ?? 0
        }
        var info = mach_task_basic_info()
        var count = mach_msg_type_number_t(MemoryLayout<mach_task_basic_info>.size / MemoryLayout<natural_t>.size)
        let kr = withUnsafeMutablePointer(to: &info) {
            $0.withMemoryRebound(to: integer_t.self, capacity: Int(count)) {
                task_info(mach_task_self_, task_flavor_t(MACH_TASK_BASIC_INFO), $0, &count)
            }
        }
        if kr == KERN_SUCCESS { rssMb = Double(info.resident_size) / 1_048_576.0 }

        let netLine = out.last { $0.hasPrefix("[网络]") } ?? "[网络]  未连接，跳过"
        let netMs = Self.number(in: netLine) ?? 0

        let header = [
            "platform=macos version=\(Updater.currentVersion)(\(Updater.currentBuild))",
            "scale convs=\(threads.count) msgs=\(totalRows) bytes=\(cacheBytes ?? 0)",
            "grouping_ms=\(fmt(groupingMs)) n=\(largest?.value.count ?? 0)",
            "timeparse_ms=\(fmt(timeParseMs)) n=2000",
            "store_ms=\(fmt(storeMs)) n=\(min(200, largest?.value.count ?? 0))",
            "net_ms=\(fmt(netMs)) n=1",
            "firstpaint_ms=\(fmt(firstPaintMs)) n=\(min(200, largest?.value.count ?? 0))",
            "rss_mb=\(fmt(rssMb))",
        ]
        out.insert(contentsOf: header, at: 1)

        let totalMs = Date().timeIntervalSince(started) * 1000
        out.append("")
        out.append("总耗时 \(String(format: "%.1fms", totalMs))")
        // 总量里最大的一块往往不是"框架慢"，而是"这一段包含了别人不测的东西"：
        // 渲染是 macOS 独有（Android 走 Compose），网络是一次真实往返。写清楚才不会被横比误导。
        if totalMs > 0 {
            out.append("口径：本机所有段落之和，含仅本平台测量的项（渲染、引用查找、文本测量）。")
            out.append("跨端可比项只有三项：分组 stamps+dayBreaks、时间解析 2000 次、网络 /api/v1/contacts 往返。")
        }

        // ---- 落盘 + 进主日志 ----
        let stampName = ISO8601DateFormatter().string(from: started)
            .replacingOccurrences(of: ":", with: "").replacingOccurrences(of: "-", with: "")
        let path = Log.directory.appendingPathComponent("perf-\(stampName).log")
        let body = out.joined(separator: "\n") + "\n"
        try? body.write(to: path, atomically: true, encoding: .utf8)
        Log.write("PERF-REPORT " + path.lastPathComponent)
        for line in out where !line.isEmpty { Log.write("  " + line) }
        return Report(lines: out, path: path.path)
    }

    private static func fmt(_ v: Double) -> String { String(format: "%.1f", v) }

    /// 从 "…往返 84ms…" 这类人读段落里取回毫秒数，供统一指标块复用同一次测量。
    private static func number(in line: String) -> Double? {
        guard let range = line.range(of: #"[0-9]+(\.[0-9]+)?"#, options: .regularExpression) else { return nil }
        return Double(line[range])
    }
}
