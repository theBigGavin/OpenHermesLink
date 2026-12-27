import Foundation
import os

/// 日志级别（与 Android `HlLog` 同一套分级；M-792 起加 `trace`）。
enum LogLevel: String {
    case trace = "TRACE"
    case debug = "DEBUG"
    case info = "INFO"
    case warn = "WARN"
    case error = "ERROR"
}

/// mac 端**唯一日志门面**（M-782 建；M-792 加 trace 级）。所有诊断日志只从这一处出口出去，别处不许自己
/// 调标准库 `print` / 调 `os_log` / 写文件 —— 判据 `macos_logging_facade` 机械核这条（散落裸 `print` 计数必须为 0）。
///
/// 三条通道，各司其职：
///   1. **分级日志** `trace/debug/info/warn/error`（含兼容入口 `write`）→ debug 构建下同时落
///      **环形缓冲**（最近 400 行，内存，崩溃前最后几行才是线索）+ `~/Library/Logs/HermesLink/app.log`
///      + **os_log**（subsystem `cd.hermes.hermeslink.mac` + category）；
///   2. **trace 级**（M-792，函数入口/出口 + 拼装结果）：**只进本机环形缓冲** —— 不写 app.log、
///      不进 os_log。因此 `raw()`（上传）永远带不走 trace；用户正文按 owner 2026-12-02 口径可记，
///      但只在本机内存，导出（自采诊断）时才出、导出件带掩码说明；
///   3. **构建开关（编译期分级）**：`#if DEBUG` 是编译开关，不是运行时 `if` ——
///      release 构建下 trace/debug/info **整段不评估、不产生日志**，只保留 warn/error（owner 口径）；
///      release 产物里 grep 不到 trace 哨兵 `HLTRACE_DEBUG_ONLY_MARKER`；
///   4. **程序输出** `out(...)`：CLI 探针（`--selftest` / `--render-*` / `*Probe`）的 stdout。
///      这是可执行文件的**输出**，不是诊断日志，release 也要能打（探针靠它给读数）。
///
/// 隐私边界（owner 2026-12-02 拍板）：secrets/token 一律掩码（`sanitize`）；用户内容只落本机环形缓冲、
/// 不上传；单字段超长截断并标注截断长度（`truncate`）。若日后出现**无法掩码又不该记**的数据类型，
/// 按 story 停止条件停下问 owner。
enum Log {
    /// os_log 子系统：与 `CFBundleIdentifier`（`macos/tools/make_app.sh`）同源，便于 `log show` 过滤。
    static let subsystem = "cd.hermes.hermeslink.mac"

    // MARK: - trace 级隐私口径（owner 2026-12-02）

    /// 单字段上限：超过就在尾部标注被截断的字符数，不静默丢。
    static let traceFieldLimit = 2048

    /// 掩码规则 `(正则, 替换)`。判据 `trace_logging_macos` 从源码里抽这三条，喂示例 token 断言不出现明文。
    /// 只掩码秘密类字段（token/secret/password/pin/api_key/authorization/mac）与 `Bearer …`；
    /// 用户正文按 owner 口径不掩码 —— 但它只进本机环形缓冲（见 `record`）。
    static let maskRules: [(String, String)] = [
        (#"(?i)("(?:device_secret|secret|token|password|passwd|pin|api[_-]?key|authorization|mac)"\s*:\s*")[^"]*(")"#, "$1***$2"),
        (#"(?i)(Bearer\s+)[A-Za-z0-9._\-]+"#, "$1***"),
        (#"(?i)\b(device_secret|secret|token|password|passwd|pin|api[_-]?key)\b\s*[=:]\s*[^\s,;"}]+"#, "$1=***"),
    ]

    /// 掩码：把秘密类值换成 `***`（判据 ④：示例 token 处理后不出现明文）。
    static func sanitize(_ text: String) -> String {
        var s = text
        for (pattern, replacement) in maskRules {
            s = s.replacingOccurrences(of: pattern, with: replacement, options: .regularExpression)
        }
        return s
    }

    /// 截断：单字段超长时截断并标注被截断的长度（超长不静默丢）。
    static func truncate(_ text: String, limit: Int = traceFieldLimit) -> String {
        guard text.count > limit else { return text }
        let dropped = text.count - limit
        return String(text.prefix(limit)) + "…[truncated \(dropped) of \(text.count) chars]"
    }

    // MARK: - 落盘 / 读取（release 也用，诊断面板要展示与导出）

    private static let url: URL = {
        let base = FileManager.default.urls(for: .libraryDirectory, in: .userDomainMask)[0]
            .appendingPathComponent("Logs/HermesLink", isDirectory: true)
        try? FileManager.default.createDirectory(at: base, withIntermediateDirectories: true)
        return base.appendingPathComponent("app.log")
    }()

    /// 日志目录（性能报告等旁挂文件写在它旁边，便于一起打包上传）。
    static var directory: URL { url.deletingLastPathComponent() }

    /// 日志文件路径（诊断面板要展示、也要能"在访达中显示"）。
    static var path: String { url.path }

    /// 最近 N 行的副本。优先取环形缓冲（内存里一定有），不足再读文件补历史。
    /// 读文件而不是只从内存取：崩溃前的最后几行才是线索。
    static func tail(_ lines: Int = 400) -> String {
        let memory = ringSnapshot()
        if memory.count >= lines { return memory.suffix(lines).joined(separator: "\n") }
        guard let text = try? String(contentsOf: url, encoding: .utf8) else {
            return memory.joined(separator: "\n")
        }
        let all = text.split(separator: "\n", omittingEmptySubsequences: false)
        return all.suffix(lines).joined(separator: "\n")
    }

    /// 环形缓冲快照（trace 级不落盘，只有这里有；判据 ①/② 的读数从这里取）。
    static func ringLines() -> [String] { ringSnapshot() }

    /// 上传用的原始字节（截断到 2 MB，避免把整个日志库推上去）。
    /// **只读落盘文件**：trace 级（含用户正文）不在文件里，因此上传永远带不走它。
    static func raw(maxBytes: Int = 2_000_000) -> Data {
        guard let data = try? Data(contentsOf: url), data.count > maxBytes else {
            return (try? Data(contentsOf: url)) ?? Data()
        }
        return data.suffix(maxBytes)
    }

    /// 诊断导出（判据 `macos_logging_facade` ④）：把内存环形缓冲与落盘尾部合成一份自采报告，
    /// 供用户在设置页一键导出成文件。**自采诊断时**才出，导出件带掩码说明（秘密类已掩码，用户正文未掩码）。
    static func export() -> String {
        let head = "=== HermesLink mac 诊断导出 · subsystem=\(subsystem) ===\n"
            + "掩码说明：secrets/token 已掩码（***）；用户正文按 owner 口径未掩码，仅本机自采诊断用，外发前请自行确认。\n"
            + "ring=\(ringSnapshot().count) 行 · app.log=\(url.path)\n"
        let ring = ringSnapshot().joined(separator: "\n")
        let file = (try? String(contentsOf: url, encoding: .utf8))?
            .split(separator: "\n", omittingEmptySubsequences: false).suffix(400).joined(separator: "\n") ?? ""
        return head + "=== ring (last \(ringCapacity)) ===\n" + ring
            + "\n=== app.log (last 400) ===\n" + file + "\n"
    }

    // MARK: - 分级日志（唯一出口；release 编译期分级剥除）

    static func debug(_ category: String, _ message: @autoclosure () -> String) { emit(.debug, category, message()) }
    static func info(_ category: String, _ message: @autoclosure () -> String) { emit(.info, category, message()) }
    static func warn(_ category: String, _ message: @autoclosure () -> String) { emit(.warn, category, message()) }
    static func error(_ category: String, _ message: @autoclosure () -> String) { emit(.error, category, message()) }

    /// 兼容入口（旧调用点统一走这里）：等价 `Log.info("app", ...)`。门面仍是唯一出口。
    static func write(_ message: String) { info("app", message) }

    // MARK: - trace 级（函数入口/出口 + 拼装结果；release 编译期整体剥除）

    /// 通用 trace 落点：**只进本机环形缓冲**，不写 app.log、不进 os_log —— 因此不会被 `raw()`（上传）
    /// 带走（owner 2026-12-02：用户内容只落本机、不上传）。release 构建下整段剥除（编译开关）。
    static func trace(_ category: String, _ message: @autoclosure () -> String) {
        #if DEBUG
        _ = traceOnlyMarker
        emit(.trace, category, message())
        #endif
    }

    /// 函数入口：函数名 + 关键传参读数。与 `traceExit` 成对（判据 ①）。
    static func traceEnter(_ fn: String, _ params: [String: String] = [:]) {
        #if DEBUG
        trace("trace", "entry \(fn)" + paramsSuffix(params))
        #endif
    }

    /// 函数出口：函数名 + 结果/传参读数 + 可选耗时。与 `traceEnter` **同名**成对（判据 ①）。
    static func traceExit(_ fn: String, _ params: [String: String] = [:], ms: Int? = nil) {
        #if DEBUG
        var suffix = paramsSuffix(params)
        if let ms { suffix += " ms=\(ms)" }
        trace("trace", "exit \(fn)\(suffix)")
        #endif
    }

    /// 拼装结果：请求体/提示词/数据**拼装完成的最终形态**（判据 ②），不记中间碎片。
    /// 先掩码 secrets/token，再超长截断并标注长度。
    static func traceAssembled(_ label: String, _ payload: @autoclosure () -> String) {
        #if DEBUG
        trace("trace", "assembled \(label) " + truncate(sanitize(payload())))
        #endif
    }

    private static func paramsSuffix(_ params: [String: String]) -> String {
        guard !params.isEmpty else { return "" }
        let body = params.keys.sorted()
            .map { "\($0)=\(truncate(sanitize(params[$0] ?? ""), limit: 256))" }
            .joined(separator: " ")
        return " " + body
    }

    // MARK: - 程序输出（stdout；CLI 探针用，release 也打）

    /// CLI / 工具的 stdout 输出。语义上等价标准库那个打印函数（多参数、分隔符、结尾符），但收口到门面。
    /// 与诊断日志分开：这是**程序输出**（探针读数），不是要按构建配置关闭的日志。
    static func out(_ items: Any..., separator: String = " ", terminator: String = "\n") {
        let line = items.map { String(describing: $0) }.joined(separator: separator) + terminator
        if let data = line.data(using: .utf8) { FileHandle.standardOutput.write(data) }
    }

    // MARK: - 内部：环形缓冲 / os_log / 文件（诊断日志，release 分级）

    private static let ringCapacity = 400
    private static let queue = DispatchQueue(label: "hermeslink.log")
    // 全局可变状态（Swift 6 语言模式下裸 static var 会报并发不安全）：所有读写都在 `queue`
    // 串行队列上，声明 `nonisolated(unsafe)` 承接这份人工纪律（同 `RenderProbe` 的写法）。
    nonisolated(unsafe) private static var ring: [String] = []

    private static func ringSnapshot() -> [String] { queue.sync { ring } }

    private static let stamp: DateFormatter = {
        let f = DateFormatter()
        f.dateFormat = "yyyy-MM-dd HH:mm:ss"
        return f
    }()

    private static let loggersLock = NSLock()
    nonisolated(unsafe) private static var loggers: [String: Logger] = [:]
    private static func logger(_ category: String) -> Logger {
        loggersLock.lock(); defer { loggersLock.unlock() }
        if let l = loggers[category] { return l }
        let l = Logger(subsystem: subsystem, category: category)
        loggers[category] = l
        return l
    }

    #if DEBUG
    /// 仅 debug 编译进产物的哨兵：release 构建的二进制里必须 grep 不到它（判据 `macos_logging_facade` ③）。
    static let debugOnlyMarker = "HLFACADE_DEBUG_ONLY_MARKER"
    /// 仅 trace 级 debug 构建才有的哨兵：release 产物里必须 grep 不到它（判据 `trace_logging_macos` ③）。
    static let traceOnlyMarker = "HLTRACE_DEBUG_ONLY_MARKER"
    #endif

    /// 分级日志的唯一落点。`#if DEBUG` 是**编译开关**：release 构建下 trace/debug/info 整段不评估，
    /// 只保留 warn/error（owner 2026-12-02 分级口径）—— 不是运行时 `if`。
    private static func emit(_ level: LogLevel, _ category: String, _ message: @autoclosure () -> String) {
        #if DEBUG
        _ = debugOnlyMarker   // 保留哨兵：release 产物里必须搜不到它
        record(level, category, message())
        #else
        switch level {
        case .warn, .error: record(level, category, message())
        case .trace, .debug, .info: break
        }
        #endif
    }

    /// 唯一落点：环形缓冲所有级别都留；trace 到此为止（不写盘、不进 os_log）→ 不上传、不落系统日志。
    private static func record(_ level: LogLevel, _ category: String, _ text: String) {
        let line = "\(stamp.string(from: Date())) [\(level.rawValue)] \(category) \(text)"
        queue.async {
            if ring.count >= ringCapacity { ring.removeFirst(ring.count - ringCapacity + 1) }
            ring.append(line)
            guard level != .trace else { return }
            guard let data = (line + "\n").data(using: .utf8) else { return }
            if let handle = try? FileHandle(forWritingTo: url) {
                handle.seekToEndOfFile()
                handle.write(data)
                try? handle.close()
            } else {
                try? data.write(to: url)
            }
        }
        guard level != .trace else { return }
        let lg = logger(category)
        switch level {
        case .trace: break
        case .debug: lg.debug("\(text, privacy: .public)")
        case .info: lg.info("\(text, privacy: .public)")
        case .warn: lg.warning("\(text, privacy: .public)")
        case .error: lg.error("\(text, privacy: .public)")
        }
    }
}
