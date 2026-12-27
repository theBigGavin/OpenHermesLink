import Foundation

/// 会话列表的本地偏好：置顶、免打扰、从列表移除。
///
/// 为什么放在客户端而不是网关：这三件事是"这台设备怎么看"，不是会话内容。
/// 网关已有的 read_state 只解决"读到哪"（跨设备一致），置顶/免打扰属于设备偏好，
/// 和 Android 端一致（它也是本地 `pinned` 集合），这样两端不会互相覆盖。
struct ConversationPrefs: Codable {
    var pinned: Set<String> = []
    var muted: Set<String> = []
    /// "删除会话"= 从列表里移除。消息仍在服务器上（否则另一台设备也会跟着消失）。
    var hidden: Set<String> = []
    /// 发送宽限：点发送后等这么多秒才真正发出，期间可以撤回。
    /// 与 Android 的 `sendGraceSeconds` 同一个语义，默认 10 秒（Android 的 DEFAULT_SEND_GRACE_MS）。
    var sendGraceSeconds: Int = 10
    /// 静音时段。与 Android `SecureStore.quiet*` 同一套默认值：22:00 → 07:00，默认关闭。
    var quietEnabled: Bool = false
    var quietFrom: String = "22:00"
    var quietTo: String = "07:00"

    private enum CodingKeys: String, CodingKey {
        case pinned, muted, hidden, sendGraceSeconds, quietEnabled, quietFrom, quietTo
    }

    init() {}

    /// 手写解码：旧版 `conversation-prefs.json` 没有静音字段，合成解码器会因缺键整份失败
    /// （表现是升级后置顶/免打扰全丢）。缺的键一律取默认值。
    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        pinned = try c.decodeIfPresent(Set<String>.self, forKey: .pinned) ?? []
        muted = try c.decodeIfPresent(Set<String>.self, forKey: .muted) ?? []
        hidden = try c.decodeIfPresent(Set<String>.self, forKey: .hidden) ?? []
        sendGraceSeconds = try c.decodeIfPresent(Int.self, forKey: .sendGraceSeconds) ?? 10
        quietEnabled = try c.decodeIfPresent(Bool.self, forKey: .quietEnabled) ?? false
        quietFrom = try c.decodeIfPresent(String.self, forKey: .quietFrom) ?? "22:00"
        quietTo = try c.decodeIfPresent(String.self, forKey: .quietTo) ?? "07:00"
    }

    func isPinned(_ key: String) -> Bool { pinned.contains(key) }
    func isMuted(_ key: String) -> Bool { muted.contains(key) }
    func isHidden(_ key: String) -> Bool { hidden.contains(key) }
}

enum ConversationPrefsStore {
    private static var file: URL {
        let base = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
        return base.appendingPathComponent("HermesLink", isDirectory: true).appendingPathComponent("conversation-prefs.json")
    }

    static func load() -> ConversationPrefs {
        guard let data = try? Data(contentsOf: file),
              let p = try? JSONDecoder().decode(ConversationPrefs.self, from: data) else {
            return ConversationPrefs()
        }
        return p
    }

    static func save(_ prefs: ConversationPrefs) {
        guard let data = try? JSONEncoder().encode(prefs) else { return }
        try? FileManager.default.createDirectory(at: file.deletingLastPathComponent(), withIntermediateDirectories: true)
        try? data.write(to: file, options: .atomic)
    }
}
