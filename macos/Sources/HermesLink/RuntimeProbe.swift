import Foundation

/// 真链路读数：`HermesLink --runtime-probe <node/profile>`。
///
/// 只做一件事：用**真实凭据**连网关，订阅这一个会话，发 `runtime.get`，把节点回的
/// `op=runtime` 帧里的 model/provider 打出来，然后退出。用于留下可复跑的真读数，
/// 以及 owner 的多端一致性验收（同一会话在 mac 与 Android 上显示同一模型名）。
///
/// 刻意**不**复用 `AppState.connect()`：那条路会拉联系人、打开首个会话并上报已读 ——
/// 一个只读探针不该推动任何会话状态。这里只开一条 WS、只订目标会话、只发 runtime.get。
///
/// 不往任何会话发消息（runtime.get 不是消息，不落库、不产生未读）。
enum RuntimeProbe {
    /// 退出码只由**先到者**决定（回调与超时可能同时到），避免两个线程抢退出。
    private final class ExitBox: @unchecked Sendable {
        private let lock = NSLock()
        private var done = false
        func finish(_ code: Int32) {
            lock.lock(); defer { lock.unlock() }
            guard !done else { return }
            done = true
            exit(code)
        }
    }

    static func runAndExit(_ key: String) -> Never {
        let parts = key.split(separator: "/", maxSplits: 1).map(String.init)
        guard parts.count == 2, !parts[0].isEmpty, !parts[1].isEmpty else {
            Log.out("runtime-probe FAILED: 用法 --runtime-probe <node/profile>")
            exit(2)
        }
        let node = parts[0], profile = parts[1]
        guard let stored = CredentialsStore.load() else {
            Log.out("runtime-probe FAILED: 没有凭据（先配对）")
            exit(2)
        }
        guard let json = RuntimeGet.json(node: node, profile: profile) else {
            Log.out("runtime-probe FAILED: node/profile 为空")
            exit(2)
        }
        let box = ExitBox()
        let want = RuntimeFrame.key(node: node, profile: profile)

        Task {
            let creds = await CredentialsStore.refresh(stored)
            CertPin.configure(pins: creds.allPins)
            let base = await Endpoints.resolve(creds)
            // 版本号属性是 main-actor 隔离的；探针在后台 Task 里，显式回主 actor 取一次。
            let appVersion = await MainActor.run { "swift-\(Updater.currentVersion)" }
            Log.out("endpoint: \(base)")
            let link = GatewayLink(base: base, deviceId: creds.deviceId, secret: creds.secret,
                                   clientId: creds.clientId, appVersion: appVersion)
            // 只订目标会话：不订阅联系人，避免把这条探针连接变成"全部会话的推送接收者"。
            link.updateSubscriptions([(node, profile)])
            link.onStatus = { s in
                if s == .online {
                    Log.out("link online; sending runtime.get")
                    link.sendRuntimeGet(json)
                }
            }
            link.onFrame = { f in
                guard let parsed = RuntimeFrame.parse(f), parsed.key == want else { return }
                Log.out("runtime: node=\(node) profile=\(profile) "
                    + "model=\(parsed.model.model) provider=\(parsed.model.provider) "
                    + "base_url=\(parsed.model.baseUrl)")
                Log.out("runtime-probe ok")
                box.finish(0)
            }
            link.onLog = { Log.write($0) }
            link.start()

            // 20 秒没等到就如实报超时（不是"没有模型"，是"没收到帧"）。
            try? await Task.sleep(nanoseconds: 20_000_000_000)
            Log.out("runtime-probe TIMEOUT: 20s 内没收到 \(want) 的 op=runtime")
            box.finish(3)
        }
        dispatchMain()
    }
}
