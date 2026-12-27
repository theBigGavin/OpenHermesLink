import Foundation

// 客户端自采事件上报（mac）：字段与 kind 对齐 Android DiagnosticsReport.kt。绝不阻塞、一个会话只算
// 一次、只报数字（同 Android 三条纪律）。
enum DiagnosticsReport {

    static let kindChatLoad = "chat.load"
    static let kindRenderAnomaly = "render.anomaly"

    /// 请求体：`{kind, node, profile, app_version, app_build, payload}`（与 Android send() 逐键对齐）。
    static func body(kind: String, node: String, profile: String,
                     appVersion: String, appBuild: Int, payload: [String: Any]) -> [String: Any] {
        ["kind": kind, "node": node, "profile": profile,
         "app_version": appVersion, "app_build": appBuild, "payload": payload]
    }

    static func chatLoadBody(node: String, profile: String, appVersion: String, appBuild: Int,
                             firstPaintMs: Int64, rows: Int, cachedRows: Int,
                             renderTotal: Int, renderUnchanged: Int) -> [String: Any] {
        body(kind: kindChatLoad, node: node, profile: profile, appVersion: appVersion, appBuild: appBuild,
             payload: ["firstPaintMs": firstPaintMs, "rows": rows, "cachedRows": cachedRows,
                       "renderTotal": renderTotal, "renderUnchanged": renderUnchanged])
    }

    static func renderAnomalyBody(node: String, profile: String, appVersion: String, appBuild: Int,
                                  reason: String, renderTotal: Int, renderUnchanged: Int) -> [String: Any] {
        body(kind: kindRenderAnomaly, node: node, profile: profile, appVersion: appVersion, appBuild: appBuild,
             payload: ["reason": reason, "renderTotal": renderTotal, "renderUnchanged": renderUnchanged])
    }

    /// 与 Android 同一判据：无变化重排（unchanged > 0）或整表多排一遍（total > 行数 × 2）。
    static func isAnomaly(rows: Int, renderTotal: Int, renderUnchanged: Int) -> Bool {
        renderUnchanged > 0 || renderTotal > max(rows, 1) * 2
    }
}

// MARK: - 运行期上报（非阻塞）

/// 进程内上报器。调用点只入队，网络请求在后台队列里 —— 绝不在渲染热路径同步发请求。
final class DiagnosticsReporter: @unchecked Sendable {
    static let shared = DiagnosticsReporter()

    private let lock = NSLock()
    private var reported: Set<String> = []
    private let queue = DispatchQueue(label: "hermeslink.diagnostics")

    /// 会话首屏加载完调用一次；只在 `(node, profile)` 首次调用时上报。`appVersion/appBuild` 由
    /// MainActor 侧传进来（`Updater` 静态属性是 MainActor 隔离的）。2 秒后再取重组计数。
    func chatLoad(api: GatewayAPI?, node: String, profile: String, appVersion: String, appBuild: Int,
                  firstPaintMs: Int64, rows: Int, cachedRows: Int) {
        guard let api else { return }
        let key = "\(node)|\(profile)"
        lock.lock()
        let first = reported.insert(key).inserted
        lock.unlock()
        guard first else { return }
        Log.write("diagnostics queued \(key) paint=\(firstPaintMs)ms rows=\(rows) cached=\(cachedRows)")
        queue.asyncAfter(deadline: .now() + 2) { [weak self] in
            guard let self else { return }
            let (total, unchanged) = RenderProbe.totals()
            self.send(api: api, body: DiagnosticsReport.chatLoadBody(
                node: node, profile: profile, appVersion: appVersion, appBuild: appBuild,
                firstPaintMs: firstPaintMs, rows: rows, cachedRows: cachedRows,
                renderTotal: total, renderUnchanged: unchanged))
            if DiagnosticsReport.isAnomaly(rows: rows, renderTotal: total, renderUnchanged: unchanged) {
                self.send(api: api, body: DiagnosticsReport.renderAnomalyBody(
                    node: node, profile: profile, appVersion: appVersion, appBuild: appBuild,
                    reason: "chat.load", renderTotal: total, renderUnchanged: unchanged))
            }
        }
    }

    /// 上报失败不是用户的问题：不弹提示、不改 UI，只留在日志里。请求体先序列化成字符串
    /// （`[String: Any]` 不是 Sendable，序列化后跨并发边界才安全）。
    private func send(api: GatewayAPI, body: [String: Any]) {
        guard let data = try? JSONSerialization.data(withJSONObject: body),
              let json = String(data: data, encoding: .utf8) else { return }
        let kind = (body["kind"] as? String) ?? "?"
        Task.detached {
            do { _ = try await api.bridgeRequest(path: "/api/v1/diagnostics/report", method: "POST", body: json) }
            catch { Log.write("diagnostics report failed kind=\(kind) — \(error.localizedDescription)") }
        }
    }
}

// MARK: - 渲染计数

/// 与 Android `BubbleRenderProbe.totals()` 同义：总量 / 无变化量。由 `ChatView` 在**重算渲染行**
/// 时记录；读发生在诊断上报的延迟任务里。
enum RenderProbe {
    private static let lock = NSLock()
    nonisolated(unsafe) private static var total = 0
    nonisolated(unsafe) private static var unchanged = 0
    nonisolated(unsafe) private static var lastIDs: [String] = []

    static func record(rows: [Msg]) {
        let ids = rows.map(\.id)
        lock.lock()
        unchanged += zip(ids, lastIDs).filter { $0 == $1 }.count
        total += ids.count
        lastIDs = ids
        lock.unlock()
    }

    static func totals() -> (total: Int, unchanged: Int) {
        lock.lock(); defer { lock.unlock() }
        return (total, unchanged)
    }

    static func reset() { lock.lock(); total = 0; unchanged = 0; lastIDs = []; lock.unlock() }
}
