import Foundation

/// 每个会话"上次看到哪"的记忆 —— 与 Android 的 `ScrollMemory.kt` 同一套语义。
///
/// Android 存的是 **seq + 是否贴尾**（`chat-scroll` 里 `<node>/<profile>.seq` 与 `.tail`），
/// 不是列表下标、也不是消息 id。这个选择在 mac 上同样成立，而且更关键：
///   * 下标会随新增/删除漂移；
///   * 消息 id 里带着 msgId，而**乐观行（seq<=0）的 id 在服务端回显后会变** ——
///     存了它下次必然找不到，看起来还是"记不住位置"。
/// 只存 seq：它是全局全序、稳定。
enum ScrollMemory {
    struct Anchor: Equatable {
        var seq: Int64
        var atTail: Bool
    }

    private static func key(_ node: String, _ profile: String) -> String {
        "scroll.anchor.\(node)/\(profile)"
    }

    static func save(node: String, profile: String, seq: Int64, atTail: Bool) {
        guard !node.isEmpty, seq > 0 else { return }   // 乐观行没有服务端 seq，记它没有意义
        UserDefaults.standard.set(["seq": seq, "tail": atTail], forKey: key(node, profile))
    }

    static func load(node: String, profile: String) -> Anchor? {
        guard let raw = UserDefaults.standard.dictionary(forKey: key(node, profile)) else { return nil }
        let seq = (raw["seq"] as? NSNumber)?.int64Value ?? 0
        guard seq > 0 else { return nil }
        return Anchor(seq: seq, atTail: (raw["tail"] as? Bool) ?? false)
    }

    /// 会话被删除后清掉，避免键无限增长。
    static func clear(node: String, profile: String) {
        UserDefaults.standard.removeObject(forKey: key(node, profile))
    }
}
