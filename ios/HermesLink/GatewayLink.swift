import Foundation
import CryptoKit
import SwiftUI

/// iOS 端到网关的单条 WebSocket。帧格式与 macOS 端**逐字同源**（macos/Sources/HermesLink/GatewayLink.swift），
/// 只有宿主 API（URLSessionWebSocketTask 在 iOS 上同样可用）与 UI 状态发布方式不同 —— 协议不自造一套。
///
/// 两条必须照抄的契约（抄错的表现都是"界面在线、什么都收不到"）：
///   1. `hello` 必须带 `profiles: [{node, profile}]`；不带 = 空订阅。
///   2. WS 握手 `Authorization` 只送 **device id**（不是 `id.secret`，REST 才是）。
final class GatewayLink: NSObject, ObservableObject {
    enum Status: String {
        case idle, connecting, online, offline, revoked
        var label: String {
            switch self {
            case .idle: return "未连接"
            case .connecting: return "连接中…"
            case .online: return "在线"
            case .offline: return "离线"
            case .revoked: return "已被吊销"
            }
        }
    }

    @Published private(set) var status: Status = .idle
    @Published private(set) var lastEvent: String = ""

    /// 收到任意一帧（认证之后）时回调。无头自测用它统计"订阅确实生效"的读数；
    /// 回调在 URLSession 的接收线程上，调用方自己负责线程安全。
    var onFrame: (([String: Any]) -> Void)?

    /// 收到的帧数（线程安全）。`hello.ack` 单独计一次，用于区分"只上线"与"真收到推送"。
    private let counterLock = NSLock()
    private var _frameCount = 0
    var frameCount: Int { counterLock.lock(); defer { counterLock.unlock() }; return _frameCount }

    private let config: AppConfig
    private let subscriptions: [(String, String)]
    private let clientId: String
    private let appVersion: String
    private var sinceSeq: Int64
    private var task: URLSessionWebSocketTask?
    private var session: URLSession!
    private var authed = false
    private var stopped = false
    private var retry = 0
    private var lastInbound = Date()

    init(config: AppConfig,
         subscriptions: [(String, String)],
         clientId: String,
         appVersion: String,
         sinceSeq: Int64 = 0) {
        self.config = config
        self.subscriptions = subscriptions
        self.clientId = clientId
        self.appVersion = appVersion
        self.sinceSeq = sinceSeq
        super.init()
        let cfg = URLSessionConfiguration.ephemeral
        cfg.waitsForConnectivity = false
        self.session = URLSession(configuration: cfg)
    }

    func start() {
        stopped = false
        connect()
    }

    func stop() {
        stopped = true
        task?.cancel(with: .goingAway, reason: nil)
        task = nil
        setStatus(.offline)
    }

    // MARK: - 连接

    private func connect() {
        guard !stopped else { return }
        setStatus(.connecting)
        guard config.isConfigured, let url = URL(string: wsBase() + "/app") else {
            lastEvent = "未配置网关（base/deviceId/secret 为空）"
            setStatus(.offline)
            return
        }
        var req = URLRequest(url: url)
        req.setValue("Bearer \(config.deviceId)", forHTTPHeaderField: "Authorization")
        let t = session.webSocketTask(with: req)
        task = t
        t.resume()
        authed = false
        receiveLoop(t)
    }

    private func wsBase() -> String {
        if config.base.hasPrefix("https://") { return "wss://" + config.base.dropFirst("https://".count) }
        if config.base.hasPrefix("http://") { return "ws://" + config.base.dropFirst("http://".count) }
        return "wss://" + config.base
    }

    private func scheduleReconnect() {
        guard !stopped else { return }
        retry = min(retry + 1, 6)
        let delay = min(pow(2.0, Double(retry - 1)), 30)
        lastEvent = "\(Int(delay))s 后重连（第 \(retry) 次）"
        DispatchQueue.global(qos: .utility).asyncAfter(deadline: .now() + delay) { [weak self] in
            self?.connect()
        }
    }

    private func receiveLoop(_ t: URLSessionWebSocketTask) {
        t.receive { [weak self] result in
            guard let self else { return }
            switch result {
            case .failure(let err):
                self.lastEvent = "ws closed: \(err.localizedDescription)"
                if !self.stopped {
                    self.setStatus(.offline)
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
            switch op {
            case "auth.challenge":
                let nonce = (obj["nonce"] as? String) ?? ""
                let ts = (obj["ts"] as? NSNumber)?.int64Value ?? 0
                send(authFrame(nonce: nonce, ts: ts))
            case "auth.ok":
                authed = true
                retry = 0
                setStatus(.online)
                send(helloFrame())
            case "error":
                lastEvent = "gateway error: \(obj["error"] ?? "")"
                if (obj["fatal"] as? Bool) == true { stop() }
            default:
                break
            }
            return
        }

        counterLock.lock(); _frameCount += 1; counterLock.unlock()
        switch op {
        case "ping": send(#"{"op":"pong"}"#)
        case "hello.ack": setStatus(.online)
        case "device.revoked": setStatus(.revoked)
        default: lastEvent = "帧 op=\(op)"
        }
        onFrame?(obj)
    }

    // MARK: - 帧

    private func authFrame(nonce: String, ts: Int64) -> String {
        let key = SymmetricKey(data: Data(config.secret.utf8))
        let mac = HMAC<SHA256>.authenticationCode(for: Data("\(nonce)|\(ts)".utf8), using: key)
        let hex = mac.map { String(format: "%02x", $0) }.joined()
        return #"{"op":"auth","nonce":"\#(nonce)","ts":\#(ts),"mac":"\#(hex)"}"#
    }

    private func helloFrame() -> String {
        let profiles = subscriptions.map { #"{"node":"\#($0.0)","profile":"\#($0.1)"}"# }.joined(separator: ",")
        return #"{"op":"hello","client_id":"\#(clientId)","app_version":"\#(appVersion)","app_build":\#(appBuild),"platform":"ios","model":"\#(deviceModel)","device_name":"\#(deviceModel)","os_version":"\#(osVersion)","profiles":[\#(profiles)],"since_seq":\#(sinceSeq)}"#
    }

    private func send(_ text: String) {
        task?.send(.string(text)) { [weak self] err in
            if let err { self?.lastEvent = "ws send failed: \(err.localizedDescription)" }
        }
    }

    // MARK: - 宿主信息

    private var appBuild: Int {
        Int(Bundle.main.infoDictionary?["CFBundleVersion"] as? String ?? "0") ?? 0
    }
    private var deviceModel: String {
        var sys = utsname(); uname(&sys)
        let m = Mirror(reflecting: sys.machine)
        return m.children.reduce(into: "") { acc, el in
            if let v = el.value as? Int8, v != 0 { acc.append(Character(UnicodeScalar(UInt8(v)))) }
        }
    }
    private var osVersion: String {
        ProcessInfo.processInfo.operatingSystemVersionString
    }

    /// 状态快照：@Published 只能在主线程更新，无头自测的等待循环跑在后台线程上，
    /// 读 @Published 会有数据竞争。这里存一份带锁的字符串给自测读，UI 仍走 @Published。
    private let statusLock = NSLock()
    private var _statusRaw = Status.idle.rawValue
    var rawStatus: String { statusLock.lock(); defer { statusLock.unlock() }; return _statusRaw }

    private func setStatus(_ s: Status) {
        statusLock.lock(); _statusRaw = s.rawValue; statusLock.unlock()
        DispatchQueue.main.async { self.status = s }
    }
}
