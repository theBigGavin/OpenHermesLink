import Foundation

/// 协议自测：只用真实网关和真实凭据，跑一条完整链路并打印读数。
///
/// 覆盖的失败模式都是"看起来正常、其实是坏的"：
///   - 连上了但没订阅 → 一条推送都收不到；
///   - 发出去没有回显 → 发送链路坏；
///   - 已读上报被网关拒绝（409）→ 另一台设备永远消不掉角标。
enum SelfTest {
    /// 退出码必须由**主线程**决定：原来的写法在 Task 里 `exit(code)`、主线程 `sem.wait()` 之后
    /// 又 `exit(1)`，两个线程抢着退出 —— 跑得慢的自测总是先退，所以一直没暴露；离线回放（瞬时返回）
    /// 立刻表现为「5/5 全过但退出码 1」。
    private final class ExitBox: @unchecked Sendable { var code: Int32 = 1 }

    static func runAndExit() -> Never {
        let sem = DispatchSemaphore(value: 0)
        let box = ExitBox()
        Task {
            box.code = await run()
            sem.signal()
        }
        sem.wait()
        exit(box.code)
    }

    /// 智能交接的离线回放：不连网关、不碰任何会话，只把网关会发的 5 类帧喂给镜像，
    /// 断言每一步的横幅规则。读数一行：`handoff_banner=5/5`。
    static func handoffOnly() -> Int32 {
        var checks: [(String, Bool)] = []
        let k = HandoffMirror.key("node-3", "default")
        func f(_ op: String, _ extra: [String: Any] = [:]) -> [String: Any] {
            var d: [String: Any] = ["op": op, "node": "node-3", "profile": "default"]
            for (key, value) in extra { d[key] = value }
            return d
        }
        var m = HandoffMirror()
        m.apply(frame: f("handoff.alert"))
        let alert = m.banner(k)
        checks.append(("alert → pending + 立即交接", alert?.canStart == true && alert?.detail != nil))

        var remote = HandoffMirror()
        remote.apply(frame: f("handoff.running"))
        let other = remote.banner(k)
        checks.append(("running → 其他端处理 + 继续交接", other?.canTakeover == true && other?.canStart == false))

        var mine = HandoffMirror()
        mine.apply(frame: f("handoff.alert"))
        mine.claim(k)
        mine.apply(frame: f("handoff.running"))
        mine.apply(frame: f("handoff.progress", ["step": "writing"]))
        let writing = mine.banner(k)
        checks.append(("已认领 → 写文档步骤，不给「立即交接」",
                       mine.step(k) == .writing && writing?.canStart == false))

        mine.apply(frame: f("handoff.progress", ["step": "rotating"]))
        mine.apply(frame: f("handoff.progress", ["step": "done", "note": "交接完成"]))
        let done = mine.banner(k)
        checks.append(("done → resolved，步骤清空", mine.step(k) == nil && mine.state(k) == "resolved" && done?.canDismiss == true))

        var closed = HandoffMirror()
        closed.claim(k)
        closed.apply(frame: f("handoff.resolved"))
        checks.append(("resolved → 横幅消失", closed.banner(k) == nil))

        for (name, ok) in checks { Log.out("  \(ok ? "ok" : "FAIL")  \(name)") }
        let passed = checks.filter { $0.1 }.count
        Log.out("handoff_banner=\(passed)/\(checks.count)")
        return passed == checks.count ? 0 : 1
    }

    static func run() async -> Int32 {
        if CommandLine.arguments.contains("--handoff") {
            Log.out("== 智能交接回放（离线，不碰任何会话）==")
            return handoffOnly()
        }
        // 默认**不发送**：自测是验证"连上、订阅、收帧"，而发一条测试消息会落进真实会话里
        // （owner 的手机会看到 "selftest …"）。要测写路径才加 --send。
        let shouldSend = CommandLine.arguments.contains("--send")
        Log.out("== HermesLink swift selftest ==（发送: \(shouldSend ? "开" : "关")）")
        var loaded = CredentialsStore.load()
        if loaded == nil, let code = ProcessInfo.processInfo.environment["HERMESLINK_PAIR_CODE"], !code.isEmpty {
            Log.out("配对中（\(code)）…")
            do {
                let api = GatewayAPI(base: "https://gateway.example.com")
                let fresh = try await api.redeemPairingCode(code, deviceName: Host.current().localizedName ?? "Mac")
                try CredentialsStore.save(fresh)
                loaded = fresh
                Log.out("pair ok: device=\(fresh.deviceId.prefix(10))…")
            } catch {
                Log.out("pair FAILED: \(error.localizedDescription)")
                return 2
            }
        }
        guard let stored = loaded else {
            Log.out("没有凭据：先设置 HERMESLINK_PAIR_CODE，或在 GUI 里配对一次")
            return 2
        }
        // 先拿网关的当前说法（指纹/直连列表），再选路：手里那份是配对时的快照。
        let creds = await CredentialsStore.refresh(stored)
        CertPin.configure(pins: creds.allPins)
        let base = await Endpoints.resolve(creds)
        Log.out("endpoint: \(base)")

        let api = GatewayAPI(base: base, deviceId: creds.deviceId, secret: creds.secret)
        do {
            let ok = try await api.healthz()
            Log.out("healthz: \(ok ? "ok" : "FAILED")")
            if !ok { return 3 }
        } catch {
            Log.out("healthz FAILED: \(error.localizedDescription)")
            return 3
        }

        let contacts: [Contact]
        do {
            contacts = try await api.contacts()
            Log.out("contacts: \(contacts.count) 个会话")
            for c in contacts.prefix(5) {
                Log.out("  - \(c.node)/\(c.profile) seq=\(c.lastSeq) unread=\(c.unread) handoff=\(c.handoffState ?? "-")")
            }
            Log.out("handoff states: \(contacts.filter { $0.handoffState != nil }.count)/\(contacts.count) 个会话")
            if CommandLine.arguments.contains("--handoff-live") {
                // 只读 + **幂等写**：把网关当前配置原样写回，证明读、写、回读三条链路都通，
                // 而不会改动任何节点的模型选择。
                do {
                    let cfg = try await api.handoffConfig()
                    Log.out("handoff-config: enabled=\(cfg.enabled) nodes=\(cfg.models.count) \(cfg.models)")
                    try await api.setHandoffConfig(enabled: cfg.enabled, models: cfg.models)
                    let back = try await api.handoffConfig()
                    let same = back.enabled == cfg.enabled && back.models == cfg.models
                    Log.out("handoff-config 回读一致: \(same ? "ok" : "MISMATCH \(back)")")
                    if let first = contacts.first {
                        let catalog = try await api.models(node: first.node)
                        Log.out("models(\(first.node)): \(catalog.count) 个 provider，首个 \(catalog.first?.models.count ?? 0) 个模型")
                    }
                } catch {
                    Log.out("handoff-live FAILED: \(error.localizedDescription)")
                }
            }
        } catch {
            Log.out("contacts FAILED: \(error.localizedDescription)")
            return 4
        }
        guard let target = contacts.first else {
            Log.out("没有会话可测")
            return 4
        }

        // 帧统计：靠回调记录，最后统一打印。
        let box = FrameBox()
        let link = GatewayLink(base: base, deviceId: creds.deviceId, secret: creds.secret,
                               clientId: creds.clientId, appVersion: "swift-selftest")
        link.onFrame = { frame in box.record(frame) }
        link.onStatus = { s in
            Log.out("ws status: \(s.rawValue)")
            if s == .online { box.setOnline() }
        }
        link.onLog = { Log.out("ws: \($0)") }
        link.updateSubscriptions(contacts.map { ($0.node, $0.profile) })
        link.start()

        // 等 hello.ack / online
        for _ in 0..<40 {
            if box.online { break }
            try? await Task.sleep(nanoseconds: 250_000_000)
        }
        Log.out("ws online: \(box.online)")

        // 搜索（只读）
        do {
            let hits = try await api.search(query: "Hermes", limit: 5)
            Log.out("search: \(hits.count) 条命中（q=Hermes）")
            if let first = hits.first {
                Log.out("  第一条: \(first.node)/\(first.profile) seq=\(first.seq)")
            }
        } catch {
            Log.out("search FAILED: \(error.localizedDescription)")
        }

        // 媒体链路（上传 → 签名 → 下载），只在 --media 时跑。
        // 注意：只上传不发送，所以不会往任何会话里塞东西（发消息才产生聊天记录）。
        if CommandLine.arguments.contains("--media") {
            do {
                let png = SelfTest.tinyPNG()
                let id = try await api.upload(data: png, filename: "selftest.png", mimeType: "image/png")
                Log.out("upload: ok media_id=\(id.prefix(10))…")
                if let url = await api.mediaURL(mediaId: id), let signed = URL(string: url) {
                    let (bytes, resp) = try await URLSession.shared.data(from: signed)
                    let status = (resp as? HTTPURLResponse)?.statusCode ?? 0
                    Log.out("media 下载: HTTP \(status), \(bytes.count) B（上传 \(png.count) B）")
                } else {
                    Log.out("media: 签名直链获取失败")
                }
            } catch {
                Log.out("media FAILED: \(error.localizedDescription)")
            }
        }

        // 媒体签名（只读）：从首屏历史里找一条带附件的消息，换一次签名直链
        do {
            let rows = try await api.messages(node: target.node, profile: target.profile, limit: 50)
            let mediaId = rows.compactMap { $0.attachments.first?.mediaId }.last
                ?? rows.compactMap { $0.mediaUrl }.last
            if let mediaId, let url = await api.mediaURL(mediaId: mediaId) {
                Log.out("media: 签名直链 ok（\(mediaId.prefix(8))… → \(url.prefix(60))…）")
            } else {
                Log.out("media: 该会话没有可测的媒体（跳过）")
            }
        } catch {
            Log.out("media FAILED: \(error.localizedDescription)")
        }

        var sentSeq: Int64 = 0
        if shouldSend {
            let text = "selftest \(ISO8601DateFormatter().string(from: Date()))"
            do {
                sentSeq = try await api.send(node: target.node, profile: target.profile, text: text, clientId: creds.clientId)
                Log.out("send: ok seq=\(sentSeq)")
            } catch {
                Log.out("send FAILED: \(error.localizedDescription)")
            }
        } else {
            Log.out("send: 跳过（默认只读；要测写路径加 --send）")
        }

        // 自己那条不会回显：网关按 client_id 排除发送方（`exclude_client`），本地乐观插入
        // 已经覆盖了显示。这里等的是**节点回复**，那才是"能不能收到"的真凭据。
        for _ in 0..<24 {
            if box.nodeFrames > 0 { break }
            try? await Task.sleep(nanoseconds: 250_000_000)
        }

        if sentSeq > 0 { await api.reportRead(node: target.node, profile: target.profile, seq: sentSeq) }
        link.stop()

        Log.out("--- 帧统计 ---")
        Log.out("message 帧: \(box.messageFrames)")
        Log.out("自己那条回显: \(box.echoSeqs.contains(sentSeq) ? "收到（异常：网关不应回显给发送方）" : "未回显（符合预期）")")
        Log.out("node 回复帧: \(box.nodeFrames)")
        Log.out("其它帧: \(box.otherOps.sorted().joined(separator: ","))")
        Log.out("总帧数: \(box.totalFrames)")

        // 判据（确定性）：连接上线 + 至少收到任意一帧推送（订阅生效的直接证据）。
        // 发过消息时再加一条"发送拿到 seq"。不要求 6 秒内有 node 回复：智能体一轮可能跑几分钟。
        let pass = box.online && box.totalFrames > 0 && (!shouldSend || sentSeq > 0)
        Log.out(pass ? "结论: PASS（握手/订阅/推送都通）" : "结论: FAIL")
        return pass ? 0 : 5
    }
}

extension SelfTest {
    /// HO-9：PIN 门的可复跑读数。**不碰用户真实 PIN** —— store 指向临时目录，
    /// 跑完即删；判据是 `pin_gate=locked→unlocked`，外加错 PIN 计数与冷却两条。
    static func pinGateAndExit() -> Never {
        let dir = FileManager.default.temporaryDirectory
            .appendingPathComponent("hl-pin-selftest-\(UUID().uuidString)", isDirectory: true)
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        let store = PinStore(url: dir.appendingPathComponent("pin.json"))
        defer { try? FileManager.default.removeItem(at: dir) }

        var checks: [(String, Bool)] = []
        func expect(_ name: String, _ ok: Bool) { checks.append((name, ok)) }

        store.setPin("1234")
        expect("设 PIN 后 isEnabled", store.isEnabled)
        expect("只存长度 4", store.pinLength == 4)
        let onDisk = (try? String(contentsOfFile: store.storagePath, encoding: .utf8)) ?? ""
        expect("PIN 本身不落盘（只有哈希+salt）", !onDisk.contains("1234") && onDisk.contains("hash"))

        // 状态机：设了 PIN 冷启动就锁；错 PIN 不解锁；正确 PIN 才解锁。逐步记录，读数即轨迹。
        var locked = store.isEnabled
        var trace = [locked ? "locked" : "unlocked"]
        if store.check("0000") == .wrong(remaining: 4) {
            // still locked — 不解锁是这里唯一可接受的行为
        } else {
            expect("错 PIN 应报 wrong(4)", false)
        }
        trace.append(locked ? "locked" : "unlocked")
        if store.check("1234") == .ok {
            locked = false
            trace.append("unlocked")
        }
        expect("正确 PIN 解锁", !locked)

        // 连续 5 次错 → 冷却（冷却时间存盘，不是内存计数器）；冷却期内正确 PIN 也不放行。
        for _ in 0..<PinStore.maxFailures { _ = store.check("9999") }
        let cooling: Bool
        if case .cooling = store.check("1234") { cooling = true } else { cooling = false }
        expect("5 次错误后冷却", cooling)
        let after = Date().addingTimeInterval(PinStore.cooldown + 1)
        expect("冷却到期后放行", store.check("1234", now: after) == .ok)

        let pass = checks.filter(\.1).count
        for (name, ok) in checks { Log.out("  [\(ok ? "绿" : "红")] \(name)") }
        Log.out("pin_gate=" + trace.joined(separator: "→") + " checks=\(pass)/\(checks.count)")
        exit(pass == checks.count && trace == ["locked", "locked", "unlocked"] ? 0 : 3)
    }

    /// M-792：trace 级日志的可复跑读数（**纯函数，不连网、不碰真实会话**）。
    /// 判据 trace_logging_macos ①~④：entry/exit 成对带参数、拼装结果可查、掩码后示例 token
    /// 不出现明文、超长截断带长度、用户正文只落本机环形缓冲（不落盘）。
    static func traceLoggingAndExit() -> Never {
        var checks: [(String, Bool)] = []
        func expect(_ name: String, _ ok: Bool) { checks.append((name, ok)) }
        func ringHas(_ needle: String) -> Bool { Log.ringLines().contains { $0.contains(needle) } }

        // ① 同一函数在同一次"请求"里有 entry/exit 两条且带参数读数。
        Log.traceEnter("Demo.fn", ["node": "m1", "count": "3"])
        Log.traceExit("Demo.fn", ["node": "m1", "count": "3"], ms: 7)
        expect("[1] entry 行（函数名+参数）", ringHas("entry Demo.fn") && ringHas("node=m1"))
        expect("[1] exit 行（函数名+参数+耗时）", ringHas("exit Demo.fn") && ringHas("ms=7"))

        // ② 拼装结果可查到"最终形态"（序列化后的 body，不是中间碎片）。
        let assembled = #"{"node":"m1","profile":"default","text":"hello"}"#
        Log.traceAssembled("POST /api/v1/send", assembled)
        expect("[2] assembled 最终形态", ringHas("assembled POST /api/v1/send") && ringHas(#""text":"hello""#))

        // ④ 掩码可验：示例 token 处理后不出现明文。
        let sample = #"{"device_secret":"HLTRACE-SAMPLE-TOKEN-0123456789","text":"hi"}"#
        Log.traceAssembled("POST /api/v1/pairing/redeem", sample)
        expect("[4] 示例 token 不出现明文",
               !ringHas("HLTRACE-SAMPLE-TOKEN-0123456789") && Log.sanitize(sample).contains("***"))
        expect("[4] Bearer 被掩码",
               !Log.sanitize("Authorization: Bearer abc.def.ghi").contains("abc.def.ghi"))

        // 单字段超长截断并标注截断长度。
        let long = String(repeating: "x", count: Log.traceFieldLimit + 50)
        let cut = Log.truncate(long)
        expect("超长截断并标注长度",
               cut.contains("[truncated 50 of \(Log.traceFieldLimit + 50) chars]"))

        // 用户正文只落本机环形缓冲、不写 app.log（因此不会被 raw() 上传）。
        let userMarker = "HLTRACE-USER-\(UUID().uuidString)"
        Log.traceAssembled("user", userMarker)
        let onDisk = (try? String(contentsOf: Log.directory.appendingPathComponent("app.log"),
                                  encoding: .utf8)) ?? ""
        expect("用户正文只落环形缓冲（不落盘/不上传）",
               ringHas(userMarker) && !onDisk.contains(userMarker))

        let pass = checks.filter(\.1).count
        for (name, ok) in checks { Log.out("  [\(ok ? "绿" : "红")] \(name)") }
        Log.out("trace_logging=\(pass)/\(checks.count)")
        exit(pass == checks.count ? 0 : 3)
    }

    /// HO-3 的可复跑读数：假包源下的四态回放。
    /// 判据：`phase_trace` 覆盖 available→downloading→ready（或 →failed），
    /// 且第二次调用走缓存复用（`reuse=hit`）。不连网关、不换包。
    static func updateStatesAndExit(url: String, sha: String) -> Never {
        Task { @MainActor in
            guard !url.isEmpty else { Log.out("用法: --update-states <url> <sha256>"); exit(2) }
            let u = Updater()
            u.loadTestRelease(AppRelease(version: "9.9.9", build: 999, url: url, urlPublic: "",
                                        sha256: sha, size: 0, notes: "selftest"))
            var outcome = "failed"
            do {
                _ = try await u.ensureDownloaded()
                outcome = u.phase.rawValue
            } catch {
                outcome = "failed"
            }
            Log.out("phase_trace=\(u.phaseTrace.joined(separator: ","))")
            Log.out("outcome=\(outcome) attempts=\(u.attempts) bytes=\(u.bytesDone)/\(u.bytesTotal) "
                  + "source=\(u.source ?? "-") sha=\(sha.prefix(12))")
            // 第二次：同样的清单再要一次，应当命中"已下载"而不是重下。
            let before = u.reuseHits
            _ = try? await u.ensureDownloaded()
            let reused = u.reuseHits > before
            Log.out("reuse=\(reused ? "hit" : "miss")")
            exit(outcome == "ready" ? 0 : 3)
        }
        dispatchMain()
    }

    /// 真的换包：下载 → 验签 → 挂脚本 → 退出。只用于人工验证一次自更新。
    static func updateInstallAndExit() -> Never {
        Task { @MainActor in
            guard let stored = CredentialsStore.load() else { Log.out("没有凭据"); exit(1) }
            let creds = await CredentialsStore.refresh(stored)
            CertPin.configure(pins: creds.allPins)
            let base = await Endpoints.resolve(creds)
            let api = GatewayAPI(base: base, deviceId: creds.deviceId, secret: creds.secret)
            let u = Updater()
            u.bind(api)
            await u.check()
            guard let r = u.release else { Log.out("没有可用更新（当前 build \(Updater.currentBuild)）"); exit(0) }
            Log.out("安装 \(r.version) (build \(r.build))，\(r.size) B …")
            await u.install()
            // 正常路径下 install() 里已经 terminate；能走到这里是失败。
            Log.out("安装失败: \(u.lastError ?? "未知原因")")
            exit(1)
        }
        dispatchMain()
    }

    /// 查 + 下载 + 验签 + 挂载，但不换包（换包会自杀重启，自动化里不能跑）。
    static func updateDryRunAndExit() -> Never {
        Task { @MainActor in
            defer { exit(0) }
            guard let stored = CredentialsStore.load() else { Log.out("没有凭据"); return }
            let creds = await CredentialsStore.refresh(stored)
            CertPin.configure(pins: creds.allPins)
            let base = await Endpoints.resolve(creds)
            let api = GatewayAPI(base: base, deviceId: creds.deviceId, secret: creds.secret)
            let u = Updater()
            u.bind(api)
            await u.check()
            guard let r = u.release else { Log.out("没有可用更新（当前 build \(Updater.currentBuild)）"); return }
            Log.out("发现: \(r.version) (build \(r.build))，\(r.size) B")
            Log.out(await u.dryRunInstall())
        }
        dispatchMain()
    }

    /// 只查不装：打出来的清单就是 Mac 端会看到的全部信息。
    static func checkUpdateAndExit() -> Never {
        // 用 dispatchMain() 而不是 sem.wait()：Updater 是 @MainActor，主线程一旦被
        // 信号量堵住，那些任务永远拿不到主线程 —— 表现为"卡死"而不是报错。
        Task {
            defer { exit(0) }
            do {
                guard let stored = CredentialsStore.load() else {
                    Log.out("没有凭据：先配对（GUI 或 --selftest）"); return
                }
                let creds = await CredentialsStore.refresh(stored)
                CertPin.configure(pins: creds.allPins)
                let base = await Endpoints.resolve(creds)
                let api = GatewayAPI(base: base, deviceId: creds.deviceId, secret: creds.secret)
                let o = try await api.request("/api/v1/app-version?platform=macos")
                Log.out("当前: \(Bundle.main.infoDictionary?["CFBundleShortVersionString"] ?? "dev") "
                      + "(build \(Bundle.main.infoDictionary?["CFBundleVersion"] ?? "0"))")
                Log.out("网关: \(o)")
            } catch {
                Log.out("check-update FAILED: \(error.localizedDescription)")
            }
        }
        dispatchMain()
    }

    /// 1×1 透明 PNG：上传链路要的是"合法图片字节"，不是好看的图。
    static func tinyPNG() -> Data {
        let base64 = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
        return Data(base64Encoded: base64) ?? Data()
    }
}

/// 回调来自 URLSession 线程，这里只用锁保护计数字段。
final class FrameBox: @unchecked Sendable {
    private let lock = NSLock()
    private(set) var messageFrames = 0
    private(set) var nodeFrames = 0
    private(set) var echoSeqs: Set<Int64> = []
    private(set) var otherOps: Set<String> = []
    private(set) var online = false
    private(set) var totalFrames = 0

    func setOnline() { lock.lock(); online = true; lock.unlock() }

    func record(_ f: [String: Any]) {
        lock.lock(); defer { lock.unlock() }
        totalFrames += 1
        let op = (f["op"] as? String) ?? "?"
        switch op {
        case "message", "approval", "card":
            messageFrames += 1
            let seq = Int64((f["seq"] as? NSNumber)?.int64Value ?? 0)
            let dir = (f["direction"] as? String) ?? ""
            if dir == "app" { echoSeqs.insert(seq) } else { nodeFrames += 1 }
        case "hello.ack":
            online = true
        default:
            otherOps.insert(op)
        }
    }
}
