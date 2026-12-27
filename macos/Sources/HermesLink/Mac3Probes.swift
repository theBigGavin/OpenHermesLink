import Foundation

// M-3 真链路探针（m1 上留可复跑读数）：离线快照 / 诊断上报 / 调试 HUD。只读；唯一写是 POST 一条自采事件。
enum Mac3Probes {

    static func run(_ mode: String, _ args: [String]) -> Never {
        Task { @MainActor in
            guard let key = args.first(where: { !$0.hasPrefix("--") }),
                  let k = split(key) else { fail("用法 --\(mode)-probe <node/profile>") }
            guard let stored = CredentialsStore.load() else { fail("没有凭据") }
            let creds = await CredentialsStore.refresh(stored)
            CertPin.configure(pins: creds.allPins)
            let base = await Endpoints.resolve(creds)
            let api = GatewayAPI(base: base, deviceId: creds.deviceId, secret: creds.secret)
            switch mode {
            case "snapshot": await snapshot(k, creds, api, offlineOnly: args.contains("--offline-only"))
            case "diagnostics": await diagnostics(k, base, api)
            case "hud": await hud(k, base, api)
            default: fail("未知探针 \(mode)")
            }
            exit(0)
        }
        dispatchMain()
    }

    private static func fail(_ why: String) -> Never { Log.out("m3-probe FAILED: \(why)"); exit(1) }

    private static func split(_ key: String) -> (node: String, profile: String)? {
        let p = key.split(separator: "/", maxSplits: 1).map(String.init)
        return p.count == 2 ? (p[0], p[1]) : nil
    }

    /// 在线读详情落快照 → 端点指到不可达再读 → 应显示「快照 · N 分钟前」。
    @MainActor private static func snapshot(_ k: (node: String, profile: String), _ creds: Credentials,
                                 _ api: GatewayAPI, offlineOnly: Bool) async {
        let model = SessionDetailModel(node: k.node, profile: k.profile)
        if offlineOnly {
            Log.out("online: skipped (--offline-only)")
        } else {
            await model.load(api: api)
            if model.missing { fail("网关不认识 \(k.node)/\(k.profile)") }
            if let e = model.error { fail("在线读取失败：\(e)") }
            guard let d = model.detail else { fail("没有读数") }
            Log.out("online: \(d.profile) node=\(d.node) online=\(d.online) last_seen=\(d.lastSeen ?? "-") last_seq=\(d.lastSeq) read_seq=\(d.readSeq) fetched=\(d.modelFetchedAt.map(String.init) ?? "-")")
            Log.out("online: counts image=\(d.count("image")) video=\(d.count("video")) document=\(d.count("document")) archive=\(d.count("archive")) providers=\(d.providers.count) hermes=\(d.versions.hermes) plugin=\(d.versions.plugin)")
        }
        let dead = GatewayAPI(base: "https://127.0.0.1:1", deviceId: creds.deviceId,
                              secret: creds.secret, timeout: 3)
        await model.load(api: dead)
        guard model.detail == nil, let snap = model.snapshot else { fail("离线时没有读到快照") }
        let sd = snap.detail
        Log.out("offline: error=\(model.error ?? "-") label=\(ProfileSnapshot.ageLabel(savedAtMs: snap.savedAtMs))")
        Log.out("offline: snapshot node=\(sd.node) online=\(sd.online) last_seq=\(sd.lastSeq) read_seq=\(sd.readSeq) counts image=\(sd.count("image")) video=\(sd.count("video")) document=\(sd.count("document")) archive=\(sd.count("archive"))")
        Log.out("snapshot-probe ok")
    }

    /// 发一条 `chat.load`，再发一条缺 kind 的对照（网关按契约回 200 + dropped）。
    @MainActor private static func diagnostics(_ k: (node: String, profile: String), _ base: String, _ api: GatewayAPI) async {
        Log.out("endpoint: \(base) node=\(k.node) profile=\(k.profile)")
        let (total, unchanged) = RenderProbe.totals()
        let good = DiagnosticsReport.chatLoadBody(
            node: k.node, profile: k.profile, appVersion: Updater.currentVersion,
            appBuild: Updater.currentBuild, firstPaintMs: 0, rows: 0, cachedRows: 0,
            renderTotal: total, renderUnchanged: unchanged)
        var missing = good; missing["kind"] = ""
        for (label, body) in [("chat.load", good), ("missing-kind", missing)] {
            do {
                let json = String(data: try JSONSerialization.data(withJSONObject: body), encoding: .utf8) ?? "{}"
                let (code, text) = try await api.bridgeRequest(path: "/api/v1/diagnostics/report",
                                                               method: "POST", body: json)
                Log.out("\(label) -> status=\(code) body=\(text.prefix(200)) keys=[\(body.keys.sorted().joined(separator: ","))]")
            } catch { fail(error.localizedDescription) }
        }
        Log.out("diagnostics-probe ok")
    }

    /// 读一次会话拿真实行数/最新 seq，打印 HUD 的 raw 快照。
    @MainActor private static func hud(_ k: (node: String, profile: String), _ base: String, _ api: GatewayAPI) async {
        var rows = 0
        var lastSeq: Int64?
        if let page = try? await api.messages(node: k.node, profile: k.profile, limit: 200), !page.isEmpty {
            rows = page.count; lastSeq = page.map(\.seq).max()
        }
        let (rt, ru) = RenderProbe.totals()
        let snapLabel = ProfileSnapshot.load(node: k.node, profile: k.profile)
            .map { ProfileSnapshot.ageLabel(savedAtMs: $0.savedAtMs) } ?? ""
        let input = DebugHudInput(
            appVersion: Updater.currentVersion, appBuild: Updater.currentBuild, endpoint: base,
            linkStatus: "linked", node: k.node, profile: k.profile, rows: rows, unread: 0, queue: 0,
            lastSeq: lastSeq, lastReadAtMs: ProfileSnapshot.currentMs(),
            renderTotal: rt, renderUnchanged: ru, snapshotLabel: snapLabel)
        Log.out(DebugHud.snapshot(input, nowMs: ProfileSnapshot.currentMs()))
        Log.out("hud-probe ok")
    }
}
