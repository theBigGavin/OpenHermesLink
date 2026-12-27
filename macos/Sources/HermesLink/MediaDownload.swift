import Foundation
import Combine

/// 下载失败原因（#373）：把 URLError / HTTP 码 / 磁盘错归一成一行可读文本 —— 失败时界面要能说出
/// "为什么失败"，而不是只给一个转圈或空白。纯值类型，归类是纯函数，单测直接打。
enum DownloadFailure: Error, Equatable, Sendable {
    case http(Int)
    case timeout
    case offline
    case disk
    case cancelled
    case unknown

    /// 给用户看的原因。
    var reason: String {
        switch self {
        case .http(let code): return "服务器返回 HTTP \(code)"
        case .timeout: return "网络超时"
        case .offline: return "网络不可用"
        case .disk: return "写入磁盘失败"
        case .cancelled: return "已取消"
        case .unknown: return "未知错误"
        }
    }

    /// 值得再试一次吗（取消是用户意图，不算可重试）。
    var isRetryable: Bool { self != .cancelled }

    /// HTTP 码 → 失败；2xx 视为成功（nil）。
    static func classify(status: Int) -> DownloadFailure? {
        (200..<300).contains(status) ? nil : .http(status)
    }

    /// 异常 → 归一（纯函数）。
    static func classify(_ error: Error) -> DownloadFailure {
        if let g = error as? GatewayError { return g.status > 0 ? .http(g.status) : .unknown }
        if error is CancellationError { return .cancelled }
        let ns = error as NSError
        if ns.domain == NSURLErrorDomain {
            switch ns.code {
            case NSURLErrorTimedOut: return .timeout
            case NSURLErrorCancelled: return .cancelled
            case NSURLErrorNotConnectedToInternet, NSURLErrorNetworkConnectionLost,
                 NSURLErrorCannotConnectToHost, NSURLErrorCannotFindHost,
                 NSURLErrorDNSLookupFailed, NSURLErrorDataNotAllowed:
                return .offline
            default: return .unknown
            }
        }
        if ns.domain == NSCocoaErrorDomain { return .disk }
        return .unknown
    }
}

/// 一次下载的进度读数（#373）：已下 / 总量 / 预计剩余。总量未知时只有已下字节，界面退化成"转圈"。
struct DownloadProgress: Equatable, Sendable {
    var received: Int64
    var total: Int64?
    var startedAt: Date
    var updatedAt: Date

    /// 0…1 的完成比例；总量未知 → nil。
    var fraction: Double? {
        guard let total, total > 0 else { return nil }
        return min(1, max(0, Double(received) / Double(total)))
    }

    /// 预计剩余秒数：按"已用时间 / 已下字节"线性外推；样本不足或总量未知 → nil。
    var remainingSeconds: Double? {
        guard let total, total > received else { return nil }
        let elapsed = updatedAt.timeIntervalSince(startedAt)
        guard elapsed > 0, received > 0 else { return nil }
        let rate = Double(received) / elapsed
        guard rate > 0 else { return nil }
        return Double(total - received) / rate
    }
}

/// 一份下载的可见状态。
enum MediaDownloadPhase: Equatable, Sendable {
    case downloading(DownloadProgress)
    case done
    case failed(DownloadFailure)
}

struct MediaDownload: Equatable, Sendable {
    var phase: MediaDownloadPhase

    var progress: DownloadProgress? {
        if case .downloading(let p) = phase { return p }
        return nil
    }
    var failure: DownloadFailure? {
        if case .failed(let f) = phase { return f }
        return nil
    }
    var isDownloading: Bool {
        if case .downloading = phase { return true }
        return false
    }
}

/// 后台下载台账（#374）：下载由本对象持有，**与视图生命周期解耦** —— 视图离开只是不再订阅，
/// 任务照跑；重进时以同一 `mediaId` 取回同一份进度。缓存命中直接返回、不建任务、不碰网关（#369）。
///
/// 断点续传（#373）在 `transport` 里：`AppState.imageBytes` 传进来的 transport 走
/// `MediaFileDownloader`，把半截文件留在缓存目录、重试带 `Range` 续传（服务端不认就整段重下）。
/// 台账只负责"谁在飞、进度多少、失败为什么"，与传输怎么续传解耦。
@MainActor
final class MediaDownloadCenter: ObservableObject {
    /// 真正打网关的次数 —— "缓存命中不打网关"的读数口径（#369）。
    private(set) var fetchCount = 0
    /// mediaId → 当前下载态。
    private(set) var jobs: [String: MediaDownload] = [:]
    /// 变化回调：`AppState` 用它转发 `objectWillChange`，视图才会随进度重绘。
    ///
    /// 类型标 `@MainActor`：`AppState` 在 `init` 里赋的是**直接读主 actor 的**闭包
    /// （`self?.objectWillChange.send()`）。非 `@Sendable` 闭包会继承所在上下文的隔离，
    /// 于是那个闭包是 `@MainActor () -> Void`；若这里声明成非隔离的 `() -> Void`，
    /// Swift 6 语言模式下会报「converting function value of type '@MainActor () -> Void'
    /// to '() -> Void' is a potential data race」。与 `ChatScroll.swift:416` 的
    /// `onBoundsChange: (@MainActor () -> Void)?` 同款。调用点 `setJob` 本身在主 actor 上，
    /// 语义不变。
    var onJobsChanged: (@MainActor () -> Void)?

    /// `onProgress` 必须 `@escaping`：传输层（`MediaFileDownloader`）把它存进 URLSession 回调，
    /// 在 transport 返回后仍要调 —— 与 `GatewayAPI.mediaDownload(onProgress:)` 的 `@escaping` 对齐。
    typealias Transport = @Sendable (_ mediaId: String,
                                     _ onProgress: @escaping @Sendable (Int64, Int64) -> Void) async throws -> Data

    /// M-457：文件附件那条传输 —— 落盘到带真实扩展名的本地路径（系统才知道拿什么打开），
    /// 返回该 URL。与图片那条分开，是因为图片进内存缓存（`Data`），大文件不该整份读进内存。
    typealias FileTransport = @Sendable (_ mediaId: String,
                                         _ onProgress: @escaping @Sendable (Int64, Int64) -> Void) async throws -> URL

    private let cache: MediaImageCache
    /// 在飞的下载任务。存在这里、不随调用方取消 —— 这就是"跨视图存活"的机制。
    private var tasks: [String: Task<Data?, Never>] = [:]
    /// 文件附件那条的对应物（同一份台账，图片/文件互不串）。
    private var fileTasks: [String: Task<URL?, Never>] = [:]
    /// mediaId → 已完成文件的本地路径（重进/滚动命中它，不再碰网关）。
    private var files: [String: URL] = [:]

    init(cache: MediaImageCache = MediaImageCache()) {
        self.cache = cache
    }

    func cached(_ mediaId: String) -> Data? { cache.cached(mediaId) }
    func job(_ mediaId: String) -> MediaDownload? { jobs[mediaId] }

    /// 取字节：缓存 → 合并到在飞任务 → 新建后台任务。
    func load(_ mediaId: String, transport: @escaping Transport) async -> Data? {
        guard !mediaId.isEmpty else { return nil }
        if let hit = cache.cached(mediaId) { return hit }
        if let running = tasks[mediaId] { return await running.value }

        fetchCount += 1
        let started = Date()
        setJob(mediaId, MediaDownload(phase: .downloading(
            DownloadProgress(received: 0, total: nil, startedAt: started, updatedAt: started))))

        let cache = self.cache
        let task = Task<Data?, Never> { [weak self] in
            let result: Data?
            do {
                let data = try await transport(mediaId) { recv, total in
                    Task { @MainActor in
                        self?.note(mediaId, received: recv, total: total, started: started)
                    }
                }
                cache.store(mediaId, data)
                self?.setJob(mediaId, MediaDownload(phase: .done))
                result = data
            } catch {
                let f = DownloadFailure.classify(error)
                Log.error("media", "download failed id=\(mediaId) reason=\(f.reason)")
                self?.setJob(mediaId, MediaDownload(phase: .failed(f)))
                result = nil
            }
            // 完成即从台账移除（Task 自身跑在主 actor 上）。这样即使第一个等待方被取消，
            // 在飞任务仍在台账里 —— 重进会合并到同一份，不会重复下载（#374）。
            self?.tasks[mediaId] = nil
            return result
        }
        tasks[mediaId] = task
        return await task.value
    }

    /// M-457：取**文件附件**：本地已有 → 返回；在飞 → 合并；否则新建后台任务（离开视图不取消）。
    ///
    /// 进度口径与图片一致：`onProgress(received,total)` 来自传输层真实读到的字节数，界面据此画
    /// 百分比；失败落在同一份 `jobs` 台账里（`DownloadFailure` 可读原因），视图据此显示可重试。
    func loadFile(_ mediaId: String, transport: @escaping FileTransport) async -> URL? {
        guard !mediaId.isEmpty else { return nil }
        if let hit = files[mediaId], FileManager.default.fileExists(atPath: hit.path) { return hit }
        if let running = fileTasks[mediaId] { return await running.value }

        fetchCount += 1
        let started = Date()
        setJob(mediaId, MediaDownload(phase: .downloading(
            DownloadProgress(received: 0, total: nil, startedAt: started, updatedAt: started))))

        let task = Task<URL?, Never> { [weak self] in
            do {
                let url = try await transport(mediaId) { recv, total in
                    Task { @MainActor in
                        self?.note(mediaId, received: recv, total: total, started: started)
                    }
                }
                self?.files[mediaId] = url
                self?.setJob(mediaId, MediaDownload(phase: .done))
                self?.fileTasks[mediaId] = nil
                return url
            } catch {
                let f = DownloadFailure.classify(error)
                Log.error("media", "attachment download failed id=\(mediaId) reason=\(f.reason)")
                self?.setJob(mediaId, MediaDownload(phase: .failed(f)))
                self?.fileTasks[mediaId] = nil
                return nil
            }
        }
        fileTasks[mediaId] = task
        return await task.value
    }

    private func note(_ mediaId: String, received: Int64, total: Int64, started: Date) {
        let t: Int64? = total > 0 ? total : nil
        setJob(mediaId, MediaDownload(phase: .downloading(
            DownloadProgress(received: received, total: t, startedAt: started, updatedAt: Date()))))
    }

    private func setJob(_ mediaId: String, _ job: MediaDownload) {
        jobs[mediaId] = job
        onJobsChanged?()
    }
}
