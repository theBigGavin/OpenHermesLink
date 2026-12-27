import Foundation

// 会话详情页离线快照（mac）：与 Android ProfileSnapshot.kt 同字段同判据。断网显示「快照 · N 分钟前」，
// 绝不假装现状；字段集合固定，旧快照缺字段按缺省处理，不解析成半张空卡。
enum ProfileSnapshot {
    static let buckets = SessionDetailParser.buckets
    static func currentMs() -> Int64 { Int64(Date().timeIntervalSince1970 * 1000) }

    /// 页面显示字段 → JSON。providers 只存展示名与模型清单（Android 的 modelProviders 即 (label, models)）。
    static func payload(_ d: SessionDetailData, savedAtMs: Int64) -> [String: Any] {
        var counts: [String: Any] = [:]
        for b in buckets { counts[b] = d.count(b) }
        return [
            "node": d.node, "profile": d.profile, "online": d.online,
            "last_seen": d.lastSeen.map { $0 as Any } ?? NSNull(),
            "last_seq": d.lastSeq, "read_seq": d.readSeq,
            "model_fetched_at": d.modelFetchedAt.map { $0 as Any } ?? NSNull(),
            "providers": d.providers.map {
                ["label": $0.label.isEmpty ? $0.slug : $0.label, "models": $0.models] as [String: Any]
            },
            "attachments": counts,
            "ver_hermes": d.versions.hermes, "ver_plugin": d.versions.plugin,
            "ver_plugin_expected": d.versions.pluginExpected, "saved_at_ms": savedAtMs,
        ]
    }

    /// JSON → 页面字段。缺字段按缺省处理；整个对象读不出时才返回 nil。
    static func detail(from o: [String: Any], node: String, profile: String)
        -> (detail: SessionDetailData, savedAtMs: Int64)? {
        guard !o.isEmpty else { return nil }
        let providers: [ModelProvider] = ((o["providers"] as? [[String: Any]]) ?? []).compactMap { row in
            let models = ((row["models"] as? [Any]) ?? []).compactMap { $0 as? String }.filter { !$0.isEmpty }
            guard !models.isEmpty else { return nil }   // 与 Android 一致：没有模型清单的行整条丢弃
            return ModelProvider(slug: "", label: (row["label"] as? String) ?? "", models: models)
        }
        let raw = (o["attachments"] as? [String: Any]) ?? [:]
        var counts: [String: Int] = [:]
        for b in buckets { counts[b] = intValue(raw[b]) ?? 0 }
        let detail = SessionDetailData(
            node: (o["node"] as? String) ?? node, profile: (o["profile"] as? String) ?? profile,
            online: (o["online"] as? Bool) ?? false, lastSeen: nonEmpty(o["last_seen"] as? String),
            lastSeq: int64Value(o["last_seq"]) ?? 0, readSeq: int64Value(o["read_seq"]) ?? 0,
            handoffState: nil, providers: providers, modelFetchedAt: int64Value(o["model_fetched_at"]),
            versions: ComponentVersions(hermes: (o["ver_hermes"] as? String) ?? "",
                                        plugin: (o["ver_plugin"] as? String) ?? "",
                                        pluginExpected: (o["ver_plugin_expected"] as? String) ?? ""),
            attachmentCounts: counts)
        return (detail, int64Value(o["saved_at_ms"]) ?? 0)
    }

    static func defaultDirectory() -> URL {
        let base = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
            .appendingPathComponent("HermesLink/profile-snapshot", isDirectory: true)
        try? FileManager.default.createDirectory(at: base, withIntermediateDirectories: true)
        return base
    }

    /// 文件名与 Android 同一套：`node__profile.json`，非法字符换成 `_`。
    static func fileURL(node: String, profile: String, dir: URL) -> URL {
        let safe = "\(node)__\(profile)"
            .replacingOccurrences(of: "[^A-Za-z0-9_.-]", with: "_", options: .regularExpression)
        return dir.appendingPathComponent("\(safe).json")
    }

    @discardableResult
    static func save(_ d: SessionDetailData, dir: URL? = nil, savedAtMs: Int64 = currentMs()) -> Bool {
        let dir = dir ?? defaultDirectory()
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        let obj = payload(d, savedAtMs: savedAtMs)
        guard JSONSerialization.isValidJSONObject(obj),
              let data = try? JSONSerialization.data(withJSONObject: obj) else { return false }
        do { try data.write(to: fileURL(node: d.node, profile: d.profile, dir: dir)); return true }
        catch { Log.write("profile snapshot save failed \(d.node)/\(d.profile): \(error)"); return false }
    }

    static func load(node: String, profile: String, dir: URL? = nil)
        -> (detail: SessionDetailData, savedAtMs: Int64)? {
        let dir = dir ?? defaultDirectory()
        guard let data = try? Data(contentsOf: fileURL(node: node, profile: profile, dir: dir)),
              let o = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any] else { return nil }
        return detail(from: o, node: node, profile: profile)
    }

    /// "快照 · N 分钟前"（< 1 分钟 → 刚刚；≥ 60 分钟 → 小时）。必须让用户看出这不是现状。
    static func ageLabel(savedAtMs: Int64, nowMs: Int64 = currentMs()) -> String {
        guard savedAtMs > 0 else { return "快照" }
        let mins = max(0, (nowMs - savedAtMs) / 60_000)
        if mins < 1 { return "快照 · 刚刚" }
        return mins < 60 ? "快照 · \(mins) 分钟前" : "快照 · \(mins / 60) 小时前"
    }

    private static func nonEmpty(_ s: String?) -> String? { (s?.isEmpty == false) ? s : nil }
    private static func intValue(_ v: Any?) -> Int? {
        if let n = v as? NSNumber { return n.intValue }
        return v as? Int
    }
    private static func int64Value(_ v: Any?) -> Int64? {
        if let n = v as? NSNumber { return n.int64Value }
        if let i = v as? Int { return Int64(i) }
        return nil
    }
}
