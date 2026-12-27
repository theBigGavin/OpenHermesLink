import Foundation

/// 把 `Msg` 与 SQLite 存储层接起来：读按会话取页、写按行 upsert。
///
/// 替换的是原来那个整包 JSON（`ThreadCache`）：那次"会话一多就慢"的根因是全量重编码 +
/// 全量解码 + 没有索引。这里保留 `ThreadCache` 仅用于**一次性迁移**（导入后改名）。
enum HistoryStore {


    /// 懒打开：拿不到库不影响 App 启动（降级成"没有缓存"，只是首屏慢）。
    private static let lazyStore: MessageStore? = {
        let base = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
            .appendingPathComponent("HermesLink", isDirectory: true)
        try? FileManager.default.createDirectory(at: base, withIntermediateDirectories: true)
        let path = base.appendingPathComponent("messages.sqlite").path
        do {
            let s = try MessageStore(path: path)
            Log.write("history: sqlite ready at \(path)")
            return s
        } catch {
            Log.write("history: sqlite unavailable (\(error)) — 退化为无缓存")
            return nil
        }
    }()

    /// 默认库。测试不靠改这个（全局可变状态在并行用例里会互相污染），而是把临时库当参数传进来。
    static var defaultStore: MessageStore? { lazyStore }

    static var path: String {
        let base = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
        return base.appendingPathComponent("HermesLink/messages.sqlite").path
    }

    static let readKeyPrefix = "read:"

    // MARK: - 读

    /// 启动加载：每个会话取最近一页。**不再解码整包**。
    static func loadAll(keep: Int = MessageStore.keepPerConversation,
                        store storage: MessageStore? = nil)
        -> (cursor: Int64, threads: [String: [Msg]], reads: [String: Int64]) {
        guard let store = storage ?? defaultStore else { return (0, [:], [:]) }
        migrateIfNeeded(store)
        var threads: [String: [Msg]] = [:]
        var reads: [String: Int64] = [:]
        do {
            for conv in try store.conversations() {
                let rows = try store.page(node: conv.node, profile: conv.profile, limit: keep)
                let key = "\(conv.node)/\(conv.profile)"
                threads[key] = rows.map { msg(from: $0) }
                let r = (try? store.kv(readKeyPrefix + key)) ?? 0
                if r > 0 { reads[key] = r }
            }
            let cursor = (try? store.kv("cursor")) ?? 0
            Log.write("history: loaded \(threads.count) conversations, cursor=\(cursor)")
            return (cursor, threads, reads)
        } catch {
            Log.write("history: load failed \(error)")
            return (0, [:], [:])
        }
    }

    // MARK: - 写

    /// 落盘：每个会话整页 upsert（同 seq 覆盖可变字段）+ 裁剪。一次事务，不重写整库。
    static func persist(cursor: Int64, threads: [String: [Msg]], reads: [String: Int64],
                        store storage: MessageStore? = nil) {
        guard let store = storage ?? defaultStore else { return }
        var rowsTotal = 0
        for (key, msgs) in threads {
            let parts = key.split(separator: "/", maxSplits: 1).map(String.init)
            guard parts.count == 2 else { continue }
            let rows = msgs.map { row(from: $0, node: parts[0], profile: parts[1]) }
            do {
                try store.upsert(rows)
                try store.trim(node: parts[0], profile: parts[1])
                rowsTotal += rows.count
            } catch {
                Log.write("history: upsert failed \(key): \(error)")
            }
        }
        for (key, value) in reads { try? store.setKV(readKeyPrefix + key, value) }
        try? store.setKV("cursor", cursor)
        Log.write("history: persisted \(threads.count) conversations / \(rowsTotal) rows, cursor=\(cursor)")
    }

    // MARK: - 迁移（一次性）

    private static func migrateIfNeeded(_ store: MessageStore) {
        guard ((try? store.kv("migrated")) ?? 0) == 0 else { return }
        let (cursor, threads, reads) = ThreadCache.load()
        if !threads.isEmpty {
            for (key, msgs) in threads {
                let parts = key.split(separator: "/", maxSplits: 1).map(String.init)
                guard parts.count == 2 else { continue }
                try? store.upsert(msgs.map { row(from: $0, node: parts[0], profile: parts[1]) })
            }
            for (key, value) in reads { try? store.setKV(readKeyPrefix + key, value) }
            try? store.setKV("cursor", cursor)
        }
        try? store.setKV("migrated", 1)
        Log.write("history: migrated from threads.json (\(threads.count) conversations)")
    }

    // MARK: - 映射

    static func key(node: String, profile: String) -> String { "\(node)/\(profile)" }

    static func row(from m: Msg, node: String, profile: String) -> MessageStore.Row {
        var r = MessageStore.Row()
        r.node = node; r.profile = profile; r.seq = m.seq
        r.msgId = m.msgId.isEmpty ? nil : m.msgId
        r.at = m.at
        r.direction = m.direction; r.text = m.text; r.kind = m.kind
        r.mediaUrl = m.mediaUrl; r.replyTo = m.replyTo
        r.attachmentsJson = m.attachments.isEmpty
            ? nil
            : (try? JSONEncoder().encode(m.attachments)).flatMap { String(data: $0, encoding: .utf8) }
        r.metaJson = m.metaJson
        r.createdAtMs = Int64(((m.atDate ?? Date(timeIntervalSince1970: 0)).timeIntervalSince1970) * 1000)
        r.deleted = m.deleted
        r.resolvedChoice = m.resolvedChoice
        return r
    }

    static func msg(from r: MessageStore.Row) -> Msg {
        let attachments: [Attachment] = r.attachmentsJson
            .flatMap { $0.data(using: .utf8) }
            .flatMap { try? JSONDecoder().decode([Attachment].self, from: $0) } ?? []
        let date: Date? = r.createdAtMs > 0
            ? Date(timeIntervalSince1970: Double(r.createdAtMs) / 1000)
            : nil
        return Msg(
            seq: r.seq, msgId: r.msgId ?? "", direction: r.direction,
            text: r.text, kind: r.kind, at: r.at, node: r.node, profile: r.profile,
            mediaUrl: r.mediaUrl, replyTo: r.replyTo, attachments: attachments,
            resolvedChoice: r.resolvedChoice, deleted: r.deleted, metaJson: r.metaJson,
            atDate: date,
        )
    }
}
