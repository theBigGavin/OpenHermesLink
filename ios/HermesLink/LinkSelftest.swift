import Foundation
import CryptoKit

/// iOS 端无头自测：只用**真实网关 + 真实凭据**跑一条"连接 → 认证 → hello → 订阅 → 收帧 → 收发一条消息"
/// 的链路，打印一行行读数后退出。判据 `ios_builds_and_links`（构建产物 + 建链 + 收发一条消息）
/// 在模拟器里用 `simctl launch --console` 读它。
///
/// 与 macOS 的 `SelfTest.run()` 同一口径（见 macos/Sources/HermesLink/SelfTest.swift），
/// 但不依赖任何 macOS 专属 API（Host/NSApplication）；这里只做 iOS 骨架要的最小闭集：
///   1. 连上 `wss://<base>/app`，握手头只送 device id；
///   2. 认证（HMAC-SHA256(nonce|ts)）→ hello（带 profiles）→ 收帧；
///   3. 用 `/api/v1/contacts` 拿到 (node, profile) 当订阅集合；
///   4. 往**无节点的收藏夹坐标** `(_favorites, ios-selftest)` 发一条消息并收自己的回显 —— 选这个靶
///      是为了"收发一条消息"有读数，又不把测试消息塞进任何真实会话/不触发任何节点的 agent turn
///      （网关对收藏夹只落库 + 广播，绝不投给节点，app.py:3599）。回显到发起端要求 REST 发送不带
///      `client_id`（网关按 `exclude_client` 跳过发送方，app.py:3642）。收完把这条会话删掉自清。
///
/// 退出码：0 = 上线且收发闭环；4 = 未配置；5 = 链路或收发失败。
enum LinkSelftest {

    /// 测试靶的 profile（固定名，便于崩溃后的下一轮自清）；node 取网关声明的收藏夹坐标（`_favorites`）。
    static let selftestProfile = "ios-selftest"

    /// 由 App 在启动时调用。跑在后台线程上，主线程交给 `dispatchMain()` 保持运行 ——
    /// 否则 `GatewayLink.setStatus` 的 `DispatchQueue.main.async` 永远轮不到执行（我第一版
    /// 就是在主线程 sleep 等，结果 `ws_status` 一直停在 idle，而帧其实早就到了）。
    static func runAndExit() -> Never {
        DispatchQueue.global(qos: .userInitiated).async {
            let code = run()
            exit(code)
        }
        dispatchMain()
    }

    static func run() -> Int32 {
        let cfg = AppConfig.load()
        guard cfg.isConfigured else {
            print("ios_link=unconfigured（缺 base/deviceId/secret）")
            print("  base=\(cfg.base.isEmpty ? "<空>" : "设置") deviceId=\(cfg.deviceId.isEmpty ? "<空>" : "设置") secret=\(cfg.secret.isEmpty ? "<空>" : "设置")")
            return 4
        }

        let (contacts, favNode) = subscriptions(cfg)
        var subs = contacts
        if !favNode.isEmpty { subs.append((favNode, selftestProfile)) }
        print("subscriptions=\(subs.count) " + subs.prefix(5).map { "\($0.0)/\($0.1)" }.joined(separator: ","))
        print("selftest_target=\(favNode.isEmpty ? "<无收藏夹坐标>" : favNode)/\(selftestProfile)")

        let link = GatewayLink(
            config: cfg,
            subscriptions: subs,
            clientId: "ios_selftest",
            appVersion: Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String ?? "0.0.0")

        final class Box: @unchecked Sendable {
            private let lock = NSLock()
            private var seenOps: [String] = []
            private var messageSeqs: Set<Int64> = []
            func record(_ frame: [String: Any]) {
                lock.lock(); defer { lock.unlock() }
                seenOps.append((frame["op"] as? String) ?? "?")
                if (frame["op"] as? String) == "message", let n = frame["seq"] as? NSNumber {
                    messageSeqs.insert(n.int64Value)
                }
            }
            var ops: [String] { lock.lock(); defer { lock.unlock() }; return seenOps }
            var echoes: Set<Int64> { lock.lock(); defer { lock.unlock() }; return messageSeqs }
        }
        let box = Box()
        link.onFrame = { frame in box.record(frame) }
        link.start()

        // 等上线（最多 ~15s）。state 走 rawStatus（带锁快照），不读主线程的 @Published。
        var online = false
        for _ in 0..<60 {
            if link.rawStatus == GatewayLink.Status.online.rawValue { online = true; break }
            if link.rawStatus == GatewayLink.Status.revoked.rawValue { break }
            Thread.sleep(forTimeInterval: 0.25)
        }
        // 上线后再给订阅 ~10s 时间去收任何一帧（与 macOS 自测同一口径：不要求节点回复）。
        if online {
            for _ in 0..<40 where link.frameCount == 0 {
                Thread.sleep(forTimeInterval: 0.25)
            }
        }

        // 收发一条消息：往无节点的收藏夹坐标发一条，收自己的回显，然后删掉该会话自清。
        var sentSeq: Int64 = 0
        var recvSeq: Int64 = 0
        if online && !favNode.isEmpty {
            let text = "ios-selftest \(Int(Date().timeIntervalSince1970))"
            sentSeq = restSend(cfg, node: favNode, profile: selftestProfile, text: text)
            if sentSeq > 0 {
                for _ in 0..<48 where !box.echoes.contains(sentSeq) {
                    Thread.sleep(forTimeInterval: 0.25)
                }
                if box.echoes.contains(sentSeq) { recvSeq = sentSeq }
            }
            restDeleteConversation(cfg, node: favNode, profile: selftestProfile)
        }

        let statusSnapshot = link.rawStatus
        link.stop()

        let ops = box.ops
        print("ws_status=\(statusSnapshot)")
        print("frames=\(link.frameCount) ops=\(Set(ops).sorted().joined(separator: ","))")
        print("sent_seq=\(sentSeq)")
        print("recv_seq=\(recvSeq)")

        // 判据：认证后至少收到一帧（hello.ack / replay 都算）——证明握手、认证、hello 与订阅都被
        // 网关接受；再加上一条"发出去 → 收到自己回显（seq 对得上）"的写+读闭环，这是 M-855 的硬要求。
        let linkOK = link.frameCount > 0
        let echoOK = sentSeq > 0 && recvSeq == sentSeq
        print(linkOK ? "ios_link=PASS（连接/认证/hello/收帧都通）" : "ios_link=FAIL")
        print(echoOK ? "ios_echo=PASS（发送 seq=\(sentSeq) → 收到回显 seq=\(recvSeq)）"
                      : "ios_echo=FAIL（发送 seq=\(sentSeq) → 收到回显 seq=\(recvSeq)）")
        return linkOK && echoOK ? 0 : 5
    }

    /// 订阅集合与收藏夹坐标：优先 `/api/v1/contacts`（网关当前真实会话），从带 `favorites=true`
    /// 的行取收藏夹坐标（无节点的合成会话）；失败再退回环境变量 `HERMESLINK_SUBSCRIBE`
    /// （形如 `m1:default,node-3:default`），最后退回空集（只验证上线）。
    private static func subscriptions(_ cfg: AppConfig) -> ([(String, String)], String) {
        if let rows = fetchContacts(cfg), !rows.isEmpty {
            var subs: [(String, String)] = []
            var fav = ""
            for r in rows {
                let node = (r["node_id"] as? String) ?? ""
                let profile = (r["profile"] as? String) ?? ""
                if node.isEmpty || profile.isEmpty { continue }
                subs.append((node, profile))
                if (r["favorites"] as? Bool) == true { fav = node }
            }
            return (Array(subs.prefix(20)), fav)
        }
        if let raw = ProcessInfo.processInfo.environment["HERMESLINK_SUBSCRIBE"], !raw.isEmpty {
            let subs = raw.split(separator: ",").compactMap { pair in
                let parts = pair.split(separator: ":", maxSplits: 1)
                return parts.count == 2 ? (String(parts[0]), String(parts[1])) : nil
            }
            return (subs, "_favorites")
        }
        return ([], "")
    }

    private static func fetchContacts(_ cfg: AppConfig) -> [[String: Any]]? {
        let base = cfg.base.hasSuffix("/") ? String(cfg.base.dropLast()) : cfg.base
        guard let url = URL(string: base + "/api/v1/contacts") else { return nil }
        var req = URLRequest(url: url)
        req.timeoutInterval = 10
        req.setValue("Bearer \(cfg.deviceId).\(cfg.secret)", forHTTPHeaderField: "Authorization")
        let sem = DispatchSemaphore(value: 0)
        var out: [[String: Any]]? = nil
        URLSession.shared.dataTask(with: req) { data, resp, _ in
            defer { sem.signal() }
            guard let data,
                  (resp as? HTTPURLResponse).map({ (200..<300).contains($0.statusCode) }) ?? false,
                  let o = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any],
                  let rows = o["contacts"] as? [[String: Any]] else { return }
            out = rows
        }.resume()
        _ = sem.wait(timeout: .now() + 12)
        return out
    }

    /// 发一条消息（REST 写路径），返回网关分配的 seq（失败 0）。不带 `client_id` 才会收到自己的回显。
    private static func restSend(_ cfg: AppConfig, node: String, profile: String, text: String) -> Int64 {
        let base = cfg.base.hasSuffix("/") ? String(cfg.base.dropLast()) : cfg.base
        guard let url = URL(string: base + "/api/v1/send") else { return 0 }
        var req = URLRequest(url: url)
        req.httpMethod = "POST"
        req.timeoutInterval = 15
        req.setValue("Bearer \(cfg.deviceId).\(cfg.secret)", forHTTPHeaderField: "Authorization")
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        let body: [String: Any] = [
            "node": node, "profile": profile, "text": text,
            "msg_id": UUID().uuidString,
            "client_at": Int(Date().timeIntervalSince1970 * 1000),
        ]
        req.httpBody = try? JSONSerialization.data(withJSONObject: body)
        let sem = DispatchSemaphore(value: 0)
        var seq: Int64 = 0
        URLSession.shared.dataTask(with: req) { data, resp, _ in
            defer { sem.signal() }
            guard let data,
                  (resp as? HTTPURLResponse).map({ (200..<300).contains($0.statusCode) }) ?? false,
                  let o = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any],
                  let n = o["seq"] as? NSNumber else { return }
            seq = n.int64Value
        }.resume()
        _ = sem.wait(timeout: .now() + 18)
        return seq
    }

    /// 删掉自测会话（含 contact 行），让门禁可重复运行而不留残留（`drop_contact=1`）。
    private static func restDeleteConversation(_ cfg: AppConfig, node: String, profile: String) {
        let base = cfg.base.hasSuffix("/") ? String(cfg.base.dropLast()) : cfg.base
        var comps = URLComponents(string: base + "/api/v1/conversation")
        comps?.queryItems = [
            URLQueryItem(name: "node", value: node),
            URLQueryItem(name: "profile", value: profile),
            URLQueryItem(name: "drop_contact", value: "1"),
        ]
        guard let url = comps?.url else { return }
        var req = URLRequest(url: url)
        req.httpMethod = "DELETE"
        req.timeoutInterval = 15
        req.setValue("Bearer \(cfg.deviceId).\(cfg.secret)", forHTTPHeaderField: "Authorization")
        let sem = DispatchSemaphore(value: 0)
        URLSession.shared.dataTask(with: req) { _, _, _ in sem.signal() }.resume()
        _ = sem.wait(timeout: .now() + 18)
    }
}
