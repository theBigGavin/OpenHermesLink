import Foundation
import CryptoKit

/// 远程桌面的一条直连入口（节点上报的手机公网 IPv6 + 中继端口）。字段与 Android `VncDirect` 一一对应。
///
/// `ws` 是画面那条流；`health` 是**同一条 TCP/TLS 路径**上的探针（中继按源前缀放行，
/// 前缀变了它会先接受连接再断开 —— 只连 TCP 探不出来，必须真发一个 HTTPS 请求）；
/// `pin` 是对端证书指纹，探针与查看器都用它，不用 CA。
struct VncDirect: Equatable, Sendable {
    let device: String
    let ws: String
    let health: String
    let pin: String
    let ageS: Int
}

/// `/api/v1/vnc/url` 的一次分配：网关链路 + 若干直连候选。字段与 Android `VncAllocation` 一致。
struct VncAllocation: Equatable, Sendable {
    let url: String
    let direct: [VncDirect]
}

/// 择优结论：选中一条实测可达的直连，或明确**回退同源链路**。
/// 回退不是"没结果"，是要交给调用方/页面按现有语义处理的明确结论 —— 不许静默卡住。
enum VncLink: Equatable, Sendable {
    case direct(VncDirect)
    case gateway
}

/// 一次择优的**完整结论**：走哪条腿 + 交给页面的最终 URL。口径与 Android
/// `MiniApps.vncEntry` 的 compose 一致（见 `decide`）。
struct VncRouteDecision: Equatable, Sendable {
    let link: VncLink
    let url: String
}

/// macOS 侧的 VNC 直连择优。口径与 Android `VncDirectRoute` 一致：
/// **逐个探针**（同一条 TCP/TLS 路径真发一个 HTTPS GET，2xx 才算通），取第一个可达的 `ws`；
/// 全部不可达（或超出总预算）→ `.gateway`。**不另写一套选择逻辑**。
enum VncDirectRoute {
    /// 单条探针上限。候选串行累加。
    static let probeTimeout: TimeInterval = 2.5
    /// 一轮择优的总耗时上限：不让用户为"探一串地址"等几十秒。
    static let totalBudget: TimeInterval = 5.0

    /// 网关响应里带来的直连指纹。查看器那条 WS 用的是与网关其它链路同一张叶子；只登记
    /// **网关响应里**的指纹（受信来源），不是"连上了谁就信谁"。值与 Android `acceptedPins` 同语义。
    private static let pinLock = NSLock()
    nonisolated(unsafe) private static var pins: Set<String> = []

    static func acceptedPins() -> Set<String> {
        pinLock.lock(); defer { pinLock.unlock() }
        return pins
    }

    static func remember(_ allocation: VncAllocation) {
        pinLock.lock(); defer { pinLock.unlock() }
        for d in allocation.direct where !d.pin.isEmpty { pins.insert(d.pin) }
    }

    /// `/api/v1/vnc/url` 的响应 → 分配。缺 `ws` 或 `health` 的条目直接丢掉
    /// （"上报过但描述不全"，留着只会让客户端拼出连不上也探不了的地址）；空列表是正常状态。
    static func parse(_ o: [String: Any]) -> VncAllocation {
        let rows = (o["direct"] as? [[String: Any]]) ?? []
        let direct = rows.compactMap { d -> VncDirect? in
            let ws = (d["ws"] as? String) ?? ""
            let health = (d["health"] as? String) ?? ""
            guard !ws.isEmpty, !health.isEmpty else { return nil }
            return VncDirect(device: (d["device"] as? String) ?? "",
                             ws: ws,
                             health: health,
                             pin: (d["pin"] as? String) ?? "",
                             ageS: (d["age_s"] as? NSNumber)?.intValue ?? 0)
        }
        return VncAllocation(url: (o["url"] as? String) ?? "", direct: direct)
    }

    /// 逐个实测，返回第一条可达的直连；全不可达（或超出总预算）返回 `.gateway`。
    /// 探针抛错或超时按"这条不通"处理，**继续下一条** —— 一条异常不能让整轮失败。
    static func pick(
        _ allocation: VncAllocation,
        timeout: TimeInterval = VncDirectRoute.probeTimeout,
        budget: TimeInterval = VncDirectRoute.totalBudget,
        probe: @escaping @Sendable (VncDirect) async throws -> Bool = { try await VncDirectRoute.probe($0) }
    ) async -> VncLink {
        let started = Date()
        for entry in allocation.direct {
            if Date().timeIntervalSince(started) >= budget { break }
            let ok = await withTimeout(timeout) { (try? await probe(entry)) ?? false }
            if ok { return .direct(entry) }
        }
        return .gateway
    }

    /// 一次择优的**完整结论**：`/api/v1/vnc/url` 分配 + 本机网络事实 → 走哪条腿 + 最终页面 URL。
    /// 口径与 Android `MiniApps.vncEntry` 一致：
    ///
    /// - 本机没有公网 IPv6（`2000::/3`）时**不探** —— 直连那条腿一定连不上，探它只是白等 2.5s；
    /// - 有公网 v6 才逐条实测，取第一条可达的直连；
    /// - 无论走哪条腿，都把本机网络事实（`dev6`/`dev4`）交给页面：页面据此显示「走直连 / 走网关」，
    ///   并在 `dev6` 为空时**忽略** `direct`，省掉一次注定失败的握手。
    ///
    /// 过去 mac 侧少了「先看本机有没有 v6」这一步，也从不把 `dev6`/`dev4` 交给页面 ——
    /// 页面因此既不知道该设备有没有可用的直连腿，也无法如实显示，直连便携不上。
    static func decide(
        _ allocation: VncAllocation,
        device: DeviceNet,
        timeout: TimeInterval = VncDirectRoute.probeTimeout,
        budget: TimeInterval = VncDirectRoute.totalBudget,
        probe: @escaping @Sendable (VncDirect) async throws -> Bool = { try await VncDirectRoute.probe($0) }
    ) async -> VncRouteDecision {
        guard device.hasGlobalV6 else {
            return VncRouteDecision(link: .gateway,
                                    url: pageURL(allocation.url, direct: nil, device: device))
        }
        let link = await pick(allocation, timeout: timeout, budget: budget, probe: probe)
        switch link {
        case .direct(let entry):
            return VncRouteDecision(link: link, url: pageURL(allocation.url, direct: entry.ws, device: device))
        case .gateway:
            return VncRouteDecision(link: .gateway, url: pageURL(allocation.url, direct: nil, device: device))
        }
    }

    /// 把 `direct` 与本机网络事实拼进网关给的页面 URL。`dev6`/`dev4` **总是**带上（空也带）：
    /// 页面用 `has('dev6') && !dev6` 区分「没算过」与「算过、本机没有公网 v6」。
    static func pageURL(_ base: String, direct: String?, device: DeviceNet) -> String {
        var url = base
        if let direct, !direct.isEmpty {
            url += "&direct=" + percent(direct)
        }
        url += "&dev6=" + percent(device.v6 ?? "")
        url += "&dev4=" + percent(device.v4 ?? "")
        return url
    }

    private static func percent(_ s: String) -> String {
        s.addingPercentEncoding(withAllowedCharacters: .urlQueryAllowed) ?? s
    }

    /// WKWebView 的挑战回调用的信任判定：直连那条 WS 用的是**中继上那张自签叶子**
    /// （网关下发的 `pin` 就是它），它不在系统根里。Android 侧由 `MiniAppPins`（读本集合）放行；
    /// mac 侧过去没有这一步 —— 即使路由选中了直连，WKWebView 也会在 TLS 阶段拒掉，页面只能退网关。
    /// 只认**本次分配登记过**的指纹：受信来源是网关响应，不是「连上了谁就信谁」。
    static func trustsWebViewLeaf(_ leaf: String) -> Bool {
        let l = leaf.trimmingCharacters(in: .whitespaces)
        guard !l.isEmpty else { return false }
        return acceptedPins().contains(l)
    }

    /// 单条探针：HTTPS GET `health`，2xx 才算通；TLS 只认 `pin` 指认的那张叶子。
    /// 直连地址是 IP 字面量、证书 CN 是网关名，主机名校验在这里只会必然失败 —— 真正的凭据是指纹。
    static func probe(_ entry: VncDirect) async throws -> Bool {
        guard let url = URL(string: entry.health) else { return false }
        let cfg = URLSessionConfiguration.ephemeral
        cfg.timeoutIntervalForRequest = probeTimeout
        cfg.timeoutIntervalForResource = probeTimeout
        cfg.waitsForConnectivity = false
        let session = URLSession(configuration: cfg, delegate: ProbeTrustDelegate(pin: entry.pin),
                                 delegateQueue: nil)
        defer { session.finishTasksAndInvalidate() }
        var req = URLRequest(url: url)
        req.httpMethod = "GET"
        let (_, resp) = try await session.data(for: req)
        guard let http = resp as? HTTPURLResponse else { return false }
        return (200..<300).contains(http.statusCode)
    }

    /// 叶子证书 DER 的 SHA-256、base64 —— 与网关下发、与 Android 端同一算法。
    static func leafPin(_ trust: SecTrust) -> String? {
        guard let chain = SecTrustCopyCertificateChain(trust) as? [SecCertificate],
              let leaf = chain.first else { return nil }
        let der = SecCertificateCopyData(leaf) as Data
        return Data(SHA256.hash(data: der)).base64EncodedString()
    }

    /// 单条探针的完成竞速：超时返回 false 并取消另一条。总耗时因此由 timeout 兜住。
    private static func withTimeout(_ seconds: TimeInterval,
                                    _ op: @escaping @Sendable () async -> Bool) async -> Bool {
        await withTaskGroup(of: Bool.self) { group in
            group.addTask { await op() }
            group.addTask {
                try? await Task.sleep(nanoseconds: UInt64(max(0, seconds) * 1_000_000_000))
                return false
            }
            let first = await group.next() ?? false
            group.cancelAll()
            return first
        }
    }
}

/// 探针的证书挑战：只接受指纹指认过的那张叶子（地址是 IP 字面量，主机名校验没有意义）。
private final class ProbeTrustDelegate: NSObject, URLSessionDelegate {
    private let pin: String
    init(pin: String) { self.pin = pin }

    func urlSession(_ session: URLSession, didReceive challenge: URLAuthenticationChallenge,
                    completionHandler: @escaping (URLSession.AuthChallengeDisposition, URLCredential?) -> Void) {
        guard challenge.protectionSpace.authenticationMethod == NSURLAuthenticationMethodServerTrust,
              let trust = challenge.protectionSpace.serverTrust,
              let leaf = VncDirectRoute.leafPin(trust),
              !pin.isEmpty, leaf == pin.trimmingCharacters(in: .whitespaces) else {
            completionHandler(.performDefaultHandling, nil)
            return
        }
        completionHandler(.useCredential, URLCredential(trust: trust))
    }
}
