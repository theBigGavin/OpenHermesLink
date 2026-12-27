import Foundation

/// 凭据存储：`~/Library/Application Support/HermesLink/credentials.json`，权限 0600。
///
/// 为什么先用文件而不是 Keychain：Keychain 在无 GUI 会话（ssh 进去跑 selftest、CI）里
/// 经常拿不到授权对话框，会把"自动化验证"卡死。文件 + 0600 + 只在本机，是可接受的起点；
/// Keychain 作为后续增强（`kSecAttrAccessibleAfterFirstUnlock`）。
enum CredentialsStore {
    static var directory: URL {
        let base = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
        return base.appendingPathComponent("HermesLink", isDirectory: true)
    }

    static var file: URL { directory.appendingPathComponent("credentials.json") }

    static func newClientID() -> String { UUID().uuidString }

    static func load() -> Credentials? {
        guard let data = try? Data(contentsOf: file) else { return nil }
        return try? JSONDecoder().decode(Credentials.self, from: data)
    }

    static func save(_ c: Credentials) throws {
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        let data = try JSONEncoder().encode(c)
        try data.write(to: file, options: .atomic)
        try? FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: file.path)
    }

    static func clear() {
        try? FileManager.default.removeItem(at: file)
    }

    /// 用网关当前的说法覆盖本机的端点/指纹快照，变了才写盘。
    ///
    /// 必须做：客户端手里的指纹是**配对时**的快照，而指纹只在"证书换了"时才变。
    /// 实测踩过一次 —— 网关下发的指纹指向另一张证书（cert.pem vs nginx 实际服务的
    /// d-wild.pem），症状是"直连报证书无效"而隧道一切正常，非常难从表面看出来。
    /// 走隧道问（公信 CA，不依赖指纹），因为指纹错的时候直连本来就不可用。
    static func refresh(_ creds: Credentials) async -> Credentials {
        var updated = creds
        guard let api = try? GatewayAPI(base: creds.server, deviceId: creds.deviceId,
                                       secret: creds.secret, timeout: 12),
              let e = try? await api.endpoints() else { return creds }
        if !e.certPins.isEmpty {
            updated.certPins = e.certPins
            if let first = e.certPins.first { updated.certPin = first }
        }
        if !e.direct.isEmpty { updated.direct = e.direct }
        if updated.certPins != creds.certPins || updated.direct != creds.direct {
            try? save(updated)
            Log.write("creds refreshed: pins \(creds.allPins.count) → \(updated.allPins.count), direct=\(updated.direct.count)")
        }
        return updated
    }
}

/// 端点选择：先探直连（~20ms），不通再退回隧道（~1s 起）。
///
/// 与手机端同一套语义：直连地址由网关发布（`/api/v1/endpoints`），本机保存的是快照，
/// 每次启动重新取一次，避免"配对时还没有局域网地址"的客户端永远只会走隧道。
enum Endpoints {
    /// 并行探测所有候选，选**当前最快**的；全都不通才退回隧道。
    ///
    /// 串行探测的问题（实测日志）：一个不可达候选要等满超时，127.0.0.1 单次 7.3s、
    /// 隧道 gateway.example.com 单次 21.7s，而直连只要 200ms —— 启动时就这样白等 30 秒，
    /// 期间所有请求都排在一个不知道能不能用的地址后面。
    static func resolve(_ creds: Credentials, prefer: String? = nil) async -> String {
        var candidates: [String] = []
        if let prefer, !prefer.isEmpty { candidates.append(prefer) }
        candidates.append(contentsOf: creds.direct)
        candidates.append(creds.server)

        var seen = Set<String>()
        var list: [String] = []
        for raw in candidates {
            var base = raw.trimmingCharacters(in: .whitespaces)
            while base.hasSuffix("/") { base.removeLast() }
            guard !base.isEmpty, seen.insert(base).inserted else { continue }
            list.append(base)
        }
        CertPin.configure(pins: creds.allPins)

        let probed: [(base: String, ms: Int?)] = await withTaskGroup(of: (String, Int?).self) { group in
            for base in list {
                group.addTask {
                    let t0 = Date()
                    // 3 秒足够：健康检查是回环/直连，慢到这个量级就已经没有使用价值了。
                    let ok = (try? await GatewayAPI(base: base, timeout: 3).healthz()) == true
                    return (base, ok ? Int(Date().timeIntervalSince(t0) * 1000) : nil)
                }
            }
            var out: [(String, Int?)] = []
            for await r in group { out.append(r) }
            return out
        }
        for p in probed.sorted(by: { $0.base < $1.base }) {
            Log.write("endpoint: \(p.base) \(p.ms.map { "\($0)ms" } ?? "unreachable")")
        }

        let order = Dictionary(uniqueKeysWithValues: list.enumerated().map { ($1, $0) })
        let reachable = probed.compactMap { p in p.ms.map { (p.base, $0) } }
        let ranked = reachable.sorted { a, b in
            let aPreferred = a.0 == prefer, bPreferred = b.0 == prefer
            if aPreferred != bPreferred { return aPreferred }
            if a.1 != b.1 { return a.1 < b.1 }
            return (order[a.0] ?? 0) < (order[b.0] ?? 0)
        }
        return ranked.first?.0 ?? creds.server
    }
}


