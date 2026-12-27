import Foundation
import CryptoKit

/// 单条到网关的 WebSocket：握手（HMAC 挑战）、订阅、心跳、帧分发。
///
/// 这里有两条**必须照抄**的契约，抄错的表现都是"界面在线、什么都收不到"：
///   1. `hello` 必须带 `profiles: [{node, profile}]` —— 网关按订阅过滤推送，不带就是空订阅；
///   2. 订阅形状必须是对象数组，字符串数组会被网关判为致命错误并断开。
final class GatewayLink: NSObject, @unchecked Sendable, RuntimeFrameTransport {
    enum Status: String { case connecting, online, offline, revoked }

    private let base: String
    private let deviceId: String
    private let secret: String
    private let clientId: String
    private let appVersion: String
    /// 冷启动时告诉网关"我最后看到哪了"，只补差量。0 = 从头来（对端会按 REPLAY_LIMIT 截断）。
    private var sinceSeq: Int64
    private var task: URLSessionWebSocketTask?
    private var session: URLSession!
    private var subscriptions: [(String, String)] = []
    private var authed = false
    private var stopped = false
    /// 重连退避：1s → 2s → 4s … 上限 30s。连上就归零。
    private var retry: Int = 0
    /// 心跳定时器。Cloudflare 对空闲长连接会主动掐断，没有心跳就"看起来在线、实际已死"。
    private var heartbeat: DispatchSourceTimer?
    private var lastInbound = Date()

    var onFrame: (( [String: Any]) -> Void)?
    var onStatus: ((Status) -> Void)?
    var onLog: ((String) -> Void)?

    init(base: String, deviceId: String, secret: String, clientId: String, appVersion: String, sinceSeq: Int64 = 0) {
        self.base = base
        self.deviceId = deviceId
        self.secret = secret
        self.clientId = clientId
        self.appVersion = appVersion
        self.sinceSeq = sinceSeq
        super.init()
        let cfg = URLSessionConfiguration.ephemeral
        cfg.waitsForConnectivity = false
        self.session = URLSession(configuration: cfg, delegate: PinnedSessionDelegate(), delegateQueue: nil)
    }

    /// 推送订阅集合；集合真的变了才发 `subscribe` 并返回 true。
    ///
    /// 返回值是「订阅集合变了没有」的读数：开着的会话盯它重问一次 `runtime` —— 首次
    /// `runtime.get` 的答案可能在订阅建立前被网关的 (node, profile) 扇出丢掉（Android A-285），
    /// 订阅一变就重问让徽标自愈。
    @discardableResult
    func updateSubscriptions(_ pairs: [(String, String)]) -> Bool {
        let normalized = pairs.map { ($0.0, $0.1) }
        if normalized.map({ "\($0.0)/\($0.1)" }) == subscriptions.map({ "\($0.0)/\($0.1)" }) { return false }
        subscriptions = normalized
        guard authed else { return true }
        send(subscribeFrame())
        return true
    }

    func start() {
        stopped = false
        connect()
    }

    func stop() {
        stopped = true
        stopHeartbeat()
        task?.cancel(with: .goingAway, reason: nil)
        task = nil
        onStatus?(.offline)
    }

    // MARK: - 连接

    private func connect() {
        onStatus?(.connecting)
        guard let url = URL(string: wsBase() + "/app") else {
            onStatus?(.offline)
            return
        }
        var req = URLRequest(url: url)
        // WS 握手只送 **device id**：网关在这里只用它当查找键（要求长度与 d_ 前缀完全匹配），
        // 真正的身份由随后的 HMAC 挑战证明。带 "id.secret" 会被判成"不是已知设备"而直接 401
        // —— REST 用的是 id.secret，两者不同，这一点踩过一次（2026-10-29）。
        req.setValue("Bearer \(deviceId)", forHTTPHeaderField: "Authorization")
        let t = session.webSocketTask(with: req)
        task = t
        t.resume()
        authed = false
        receiveLoop(t)
    }

    /// 15 秒一次 ping；45 秒没收到任何东西就判定连接已死并重连。
    ///
    /// 这两个数字是"静默丢消息"的窗口长度：Cloudflare 掐断空闲长连接时不会报错，
    /// 客户端只是再也收不到帧。90 秒的版本实测让消息最多晚到一分半，缩到 45 秒。
    /// 为什么要看 lastInbound 而不只看 ping 是否发出：半死的连接（NAT 超时、休眠唤醒）
    /// 发送不会报错，只有"对方不再说话"才暴露出来。
    private func startHeartbeat() {
        stopHeartbeat()
        let t = DispatchSource.makeTimerSource(queue: .global(qos: .utility))
        t.schedule(deadline: .now() + 15, repeating: 15)
        t.setEventHandler { [weak self] in
            guard let self, !self.stopped else { return }
            if Date().timeIntervalSince(self.lastInbound) > 45 {
                self.onLog?("ws heartbeat timeout (\(Int(Date().timeIntervalSince(self.lastInbound)))s)")
                self.task?.cancel(with: .goingAway, reason: nil)
                self.stopHeartbeat()
                self.onStatus?(.offline)
                self.scheduleReconnect()
                return
            }
            self.send("{\"op\":\"ping\"}")
        }
        heartbeat = t
        t.resume()
    }

    private func stopHeartbeat() {
        heartbeat?.cancel()
        heartbeat = nil
    }

    private func scheduleReconnect() {
        guard !stopped else { return }
        retry = min(retry + 1, 6)
        let delay = min(pow(2.0, Double(retry - 1)), 30)
        onLog?("ws reconnect in \(Int(delay))s (attempt \(retry))")
        DispatchQueue.global(qos: .utility).asyncAfter(deadline: .now() + delay) { [weak self] in
            guard let self, !self.stopped else { return }
            self.connect()
        }
    }

    private func wsBase() -> String {
        if base.hasPrefix("https://") { return "wss://" + base.dropFirst("https://".count) }
        if base.hasPrefix("http://") { return "ws://" + base.dropFirst("http://".count) }
        return "wss://" + base
    }

    private func receiveLoop(_ t: URLSessionWebSocketTask) {
        t.receive { [weak self] result in
            guard let self else { return }
            switch result {
            case .failure(let err):
                self.onLog?("ws closed: \(err.localizedDescription)")
                self.stopHeartbeat()
                if !self.stopped {
                    self.onStatus?(.offline)
                    self.scheduleReconnect()
                }
            case .success(let message):
                switch message {
                case .string(let text): self.handle(text)
                case .data(let data): self.handle(String(data: data, encoding: .utf8) ?? "")
                @unknown default: break
                }
                if !self.stopped { self.receiveLoop(t) }
            }
        }
    }

    private func handle(_ text: String) {
        guard let data = text.data(using: .utf8),
              let obj = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any] else { return }
        let op = (obj["op"] as? String) ?? ""
        lastInbound = Date()

        if !authed {
            onLog?("ws recv (preauth) op=\(op) len=\(text.count)")
            switch op {
            case "auth.challenge":
                let nonce = (obj["nonce"] as? String) ?? ""
                let ts = (obj["ts"] as? NSNumber)?.int64Value ?? 0
                send(authFrame(nonce: nonce, ts: ts))
            case "auth.ok":
                authed = true
                retry = 0
                lastInbound = Date()
                startHeartbeat()
                onStatus?(.online)
                send(helloFrame())
            case "error":
                let fatal = (obj["fatal"] as? Bool) ?? false
                onLog?("gateway error: \(obj["error"] ?? "")")
                if fatal { stop() }
            default:
                break
            }
            return
        }

        switch op {
        case "ping": send(#"{"op":"pong"}"#)
        case "hello.ack":
            onStatus?(.online)
        case "device.revoked":
            // 凭证被吊销：不断在这里猜，直接把状态交给上层去引导重新配对。
            onStatus?(.revoked)
        default:
            onFrame?(obj)
        }
    }

    // MARK: - 帧

    private func authFrame(nonce: String, ts: Int64) -> String {
        let key = SymmetricKey(data: Data(secret.utf8))
        let mac = HMAC<SHA256>.authenticationCode(for: Data("\(nonce)|\(ts)".utf8), using: key)
        let hex = mac.map { String(format: "%02x", $0) }.joined()
        return #"{"op":"auth","nonce":"\#(nonce)","ts":\#(ts),"mac":"\#(hex)"}"#
    }

    private func helloFrame() -> String {
        // 以前这里是手拼的 raw string：`\(sinceSeq)`（未转义）在 `#"""..."""#` 里不插值，
        // since_seq 永远 0 —— 表现是"重连之后一条历史都不回放"，查了三轮才定位。现在走生成类型，
        // 这类错误不存在了，字段名也由契约保证。
        let host = Host.current().localizedName ?? "Mac"
        return WireJSON.encode(Proto.HelloApp(
            op: "hello",
            client_id: clientId,
            app_version: appVersion,
            app_build: AppBuild.current(bundle: Bundle.main),
            platform: "macos",
            model: host,
            device_name: host,
            os_version: ProcessInfo.processInfo.operatingSystemVersionString,
            profiles: subscriptions.map { Proto.ProfileSubscription(node: $0.0, profile: $0.1) },
            since_seq: sinceSeq
        ))
    }

    private func subscribeFrame() -> String {
        WireJSON.encode(Proto.Subscribe(
            op: "subscribe",
            profiles: subscriptions.map { Proto.ProfileSubscription(node: $0.0, profile: $0.1) }
        ))
    }

    /// 发一帧 `runtime.get`（issue #21）。与 `send` 同一条连接；`AppState` 只把已经构造好的
    /// JSON 递进来（构造在 `RuntimeGet.json`，纯函数可单测）。连接没上线时 `task` 为 nil，no-op。
    func sendRuntimeGet(_ json: String) {
        send(json)
    }

    private func send(_ text: String) {
        if let d = text.data(using: .utf8),
           let o = (try? JSONSerialization.jsonObject(with: d)) as? [String: Any],
           let op = o["op"] as? String, op != "ping" {
            Log.traceEnter("GatewayLink.send", ["op": op, "chars": "\(text.count)"])
            // 拼装结果（判据 ②）：出站 WS 帧的**最终形态**（auth 里的 HMAC mac 会被掩码）。
            Log.traceAssembled("ws \(op)", text)
            Log.traceExit("GatewayLink.send", ["op": op, "chars": "\(text.count)"])
            onLog?("ws send op=\(op) len=\(text.count)")
        }
        task?.send(.string(text)) { [weak self] err in
            if let err { self?.onLog?("ws send failed: \(err.localizedDescription)") }
        }
    }
}
