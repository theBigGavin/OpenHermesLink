import Foundation

/// 会话缓存：把最近的消息和游标落在磁盘上。
///
/// 为什么必须做：网关侧一次历史查询在隧道上是 13 s（40 KB）、25 s（167 KB）——
/// 实测读数，不是感觉。如果每次启动都从网络取首屏，那"打开 App 等十几秒"就是必然。
/// 有缓存之后首屏立刻出来，网络只负责补差量。
enum ThreadCache {
    /// 缓存格式版本。**改动 Msg 里的字段语义就加一**：旧缓存会被丢弃重新取，
    /// 否则旧数据会一直带着错误（2026-10-30：历史行没有 `at`，1024/2003 行的日期为空，
    /// 界面把每行都当"跨天"，冒出一长串"今天"和空白日期胶囊）。
    static let version = 2

    private struct Payload: Codable {
        var schema: Int?
        var cursor: Int64
        var threads: [String: [Msg]]
        /// 每个会话"本机读到哪"。网关的 read_state 按设备存，重装后新设备读到 0，
        /// 未读气泡就会跳回历史总量（实测重装后 m1/syslog 变 163）。本机这份是兜底。
        var reads: [String: Int64]?
    }

    private static var file: URL {
        let base = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
        return base.appendingPathComponent("HermesLink", isDirectory: true).appendingPathComponent("threads.json")
    }

    /// 缓存文件路径（性能报告要报它的大小）。
    static var path: String { file.path }

    /// 每个会话最多留这么多条：够首屏和往上翻一屏，再多的走网络。
    /// 每个会话缓存多少条。
    ///
    /// 60 条的时代是为了省启动时间；但一个几千条的会话重新打开时只剩最后一屏，
    /// 用户读到"上面还有，却翻不出来"（点一次顶部按钮才 100 条，5600 条要 55 次）。
    /// 400 条约 1-2 MB，落盘与首屏都还在一帧的量级内。
    static let keep = 400

    static func load() -> (cursor: Int64, threads: [String: [Msg]], reads: [String: Int64]) {
        guard let data = try? Data(contentsOf: file),
              let p = try? JSONDecoder().decode(Payload.self, from: data) else {
            return (0, [:], [:])
        }
        guard (p.schema ?? 0) == version else {
            Log.write("cache: 版本 \(p.schema ?? 0) != \(version)，丢弃旧缓存重新取")
            return (0, [:], [:])
        }
        return (p.cursor, p.threads, p.reads ?? [:])
    }

    static func save(cursor: Int64, threads: [String: [Msg]], reads: [String: Int64] = [:]) {
        var trimmed: [String: [Msg]] = [:]
        for (k, rows) in threads {
            trimmed[k] = Array(rows.suffix(keep))
        }
        let p = Payload(schema: version, cursor: cursor, threads: trimmed, reads: reads)
        guard let data = try? JSONEncoder().encode(p) else { return }
        try? FileManager.default.createDirectory(at: file.deletingLastPathComponent(), withIntermediateDirectories: true)
        try? data.write(to: file, options: .atomic)
    }

    static func clear() {
        try? FileManager.default.removeItem(at: file)
    }
}
