import Foundation

/// 通知动作的**纯逻辑层**：category / action identifier、会话目标解析、分派计划、权限判定。
///
/// 为什么单列一层、而且不 import UserNotifications：`UNUserNotificationCenter` 在没有
/// `.app` bundle 的进程里（`swift test` / `swift run`）一碰就抛
/// NSInternalInconsistencyException（见 `Notifier.available`），把判定与分派一起塞进那层，
/// 就等于测试只能"读代码相信"。这里全是值类型，`NotificationActionTests` 直接断言参数。
///
/// 与 Android 的对应关系（基准端）：
///   * `Notify.REPLY_KEY` / `EXTRA_NODE` / `EXTRA_PROFILE` → 回复动作的 userInfo
///   * `Notify.EXTRA_SESSION_KEY` / `EXTRA_CHOICE`         → 批准/拒绝动作的 userInfo
///   * `Notify.lowestPrivilegeChoice`                      → `ApprovalNotice.approveChoice`
/// userInfo 里的 `session_key` 就是网关 `meta.session_key`（`app.py` 的 approval 分支），
/// 与 `/api/v1/approval {session_key, choice}` 同一个键，不新造协议。

/// 通知里携带的键。`key` 是历史键（"node/profile"），点通知回会话用它；其余是本 story 新增。
enum NotificationUserInfoKey {
    static let chatKey = "key"
    static let node = "node"
    static let profile = "profile"
    /// 网关 `meta.session_key`：审批卡的唯一身份，也是 `/api/v1/approval` 的入参。
    static let sessionKey = "session_key"
    /// 批准按钮要提交的 choice（最低权限那个，post 时就定下来，避免用户点开再选）。
    static let approveChoice = "approve_choice"
    static let denyChoice = "deny_choice"
}

/// category 与 action 的 identifier。
///
/// 名字里带 `hermeslink.` 前缀：系统会把 category 存进通知中心，重装/升级后旧 identifier
/// 仍可能被读到。加上命名空间才能保证"这是我们的、可整体替换"。
enum NotificationActionID {
    static let categoryMessage = "hermeslink.message"
    static let categoryApproval = "hermeslink.approval"
    /// 非只读审批：只放拒绝（category 的 action 列表按类别固定，没法逐条隐藏）。
    static let categoryApprovalDeny = "hermeslink.approval.deny"
    static let reply = "hermeslink.reply"
    static let approve = "hermeslink.approve"
    static let deny = "hermeslink.deny"
}

/// 一个会话的身份：`(node, profile)`，与 `Link`/网关同一套键。
struct ChatTarget: Equatable {
    var node: String
    var profile: String

    /// 与 `AppState` 里 `node.isEmpty ? profile : "\(node)/\(profile)"` 同一条规则。
    var key: String { node.isEmpty ? profile : "\(node)/\(profile)" }

    /// 从 `"node/profile"` 反解。node 里不含 `/`（节点名是 m1/m4/devbox/node-3 这种），
    /// 所以第一个 `/` 就是分隔符；没有 `/` 时整串当 profile —— 与 key 的构造互逆。
    static func parse(key: String) -> ChatTarget? {
        let k = key.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !k.isEmpty else { return nil }
        guard let slash = k.firstIndex(of: "/") else { return ChatTarget(node: "", profile: k) }
        let node = String(k[..<slash])
        let profile = String(k[k.index(after: slash)...])
        guard !profile.isEmpty else { return nil }
        return ChatTarget(node: node, profile: profile)
    }
}

/// 审批卡能不能在通知里直接批 —— 判据与 Android 的 `Notify.approval` 一致，**边界在服务端**：
/// `meta.readonly` 由网关的 `is_read_only` 分类（默认拒绝），客户端不自己判断命令是否安全，
/// 否则旧版本客户端就成了安全边界的持有者。
enum ApprovalNotice {
    /// 批准按钮：只读命令 + 有 session_key + 有一个可提交的选项 + 还没被答过。
    static func mayApprove(meta: [String: Any]?) -> Bool {
        guard let meta, !isResolved(meta) else { return false }
        guard (meta["readonly"] as? Bool) == true else { return false }
        guard let key = meta["session_key"] as? String, !key.isEmpty else { return false }
        return approveChoice(meta) != nil
    }

    /// 拒绝按钮：任何时候都能拒绝（fail-closed，误触只会让 agent 少干一件事）。
    /// 取消/已答过的卡不再带按钮，避免点了撞 409。
    static func mayDeny(meta: [String: Any]?) -> Bool {
        guard let meta, !isResolved(meta) else { return false }
        guard let key = meta["session_key"] as? String, !key.isEmpty else { return false }
        return true
    }

    /// 卡片已经答过（任一设备）：`resolved_choice` 是审批，`resolved_value` 是交互卡。
    static func isResolved(_ meta: [String: Any]?) -> Bool {
        for key in ["resolved_choice", "resolved_value"] {
            if let v = meta?[key] as? String, !v.isEmpty { return true }
        }
        return false
    }

    /// 最低权限的可提交选项，移植自 Android `Notify.lowestPrivilegeChoice`：
    /// 优先「仅本次 / once」，跳过 danger/deny/destructive，剩下的第一个当兜底；
    /// 一个合适的都没有返回 nil（那就不给批准按钮）。
    static func approveChoice(_ meta: [String: Any]?) -> String? {
        guard let actions = meta?["actions"] as? [[String: Any]], !actions.isEmpty else { return nil }
        var fallback: String?
        for a in actions {
            let choice = (a["choice"] as? String) ?? ""
            if choice.isEmpty { continue }
            let style = ((a["style"] as? String) ?? "").lowercased()
            if style.contains("danger") || style.contains("deny") || style.contains("destructive") {
                continue
            }
            let label = (a["label"] as? String) ?? ""
            let text = (label + " " + choice).lowercased()
            if text.contains("once") || text.contains("一次") { return choice }
            if fallback == nil { fallback = choice }
        }
        return fallback
    }

    /// 拒绝要提交的 choice：卡上明确给了 deny 选项就用它，否则用网关的固定字面量 `deny`
    /// （`/api/v1/approval` 只接受 once/session/always/deny）。
    static func denyChoice(_ meta: [String: Any]?) -> String {
        let allowed: Set<String> = ["once", "session", "always", "deny"]
        let actions = (meta?["actions"] as? [[String: Any]]) ?? []
        for a in actions {
            let choice = ((a["choice"] as? String) ?? "").lowercased()
            if choice == "deny" { return choice }
        }
        for a in actions {
            let style = ((a["style"] as? String) ?? "").lowercased()
            let choice = ((a["choice"] as? String) ?? "").lowercased()
            if (style.contains("danger") || style.contains("deny") || style.contains("destructive")),
               allowed.contains(choice) {
                return choice
            }
        }
        return "deny"
    }

    /// 审批通知的 userInfo。**session_key 与 choice 都在这里定**，用户点按钮时不再解析卡片，
    /// 也不需要把整张卡再读一遍 local store（Android 是把它们挂在 PendingIntent extras 上）。
    static func userInfo(target: ChatTarget, meta: [String: Any]?) -> [String: Any] {
        var info: [String: Any] = [
            NotificationUserInfoKey.chatKey: target.key,
            NotificationUserInfoKey.node: target.node,
            NotificationUserInfoKey.profile: target.profile,
        ]
        if let key = meta?["session_key"] as? String, !key.isEmpty {
            info[NotificationUserInfoKey.sessionKey] = key
        }
        if let approve = approveChoice(meta) { info[NotificationUserInfoKey.approveChoice] = approve }
        info[NotificationUserInfoKey.denyChoice] = denyChoice(meta)
        return info
    }
}

/// 动作分派的结果。`ignored` 带上原因：动作点了没反应时，"为什么没反应"必须能从日志读出来。
enum NotificationActionPlan: Equatable {
    case open(ChatTarget)
    case reply(ChatTarget, text: String)
    case resolve(ChatTarget, sessionKey: String, choice: String)
    case ignored(String)

    /// 系统给的两个特殊 identifier（点横幅本体 / 划掉横幅）。
    static let systemDefault = "com.apple.UNNotificationDefaultActionIdentifier"
    static let systemDismiss = "com.apple.UNNotificationDismissActionIdentifier"

    /// 纯函数：response → 要做什么。`replyText` 就是 `UNTextInputNotificationResponse.userText`。
    static func make(action: String, userInfo: [AnyHashable: Any], replyText: String?) -> NotificationActionPlan {
        let target = target(from: userInfo)
        if action == systemDismiss { return .ignored("dismissed") }
        if action == systemDefault {
            guard let target else { return .ignored("no chat key") }
            return .open(target)
        }
        guard let target else { return .ignored("no chat key") }
        switch action {
        case NotificationActionID.reply:
            let text = (replyText ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
            guard !text.isEmpty else { return .ignored("empty reply") }
            return .reply(target, text: text)
        case NotificationActionID.approve, NotificationActionID.deny:
            guard let sessionKey = userInfo[NotificationUserInfoKey.sessionKey] as? String,
                  !sessionKey.isEmpty else { return .ignored("no session key") }
            let isApprove = action == NotificationActionID.approve
            let raw = isApprove
                ? (userInfo[NotificationUserInfoKey.approveChoice] as? String)
                : (userInfo[NotificationUserInfoKey.denyChoice] as? String)
            // 缺 choice 时退回最低权限的那个（Android 的边界：绝不"总是允许"）。
            let choice = (raw?.isEmpty == false ? raw! : (isApprove ? "once" : "deny"))
            return .resolve(target, sessionKey: sessionKey, choice: choice)
        default:
            return .ignored("unknown action \(action)")
        }
    }

    private static func target(from userInfo: [AnyHashable: Any]) -> ChatTarget? {
        if let node = userInfo[NotificationUserInfoKey.node] as? String,
           let profile = userInfo[NotificationUserInfoKey.profile] as? String,
           !profile.isEmpty {
            return ChatTarget(node: node, profile: profile)
        }
        return (userInfo[NotificationUserInfoKey.chatKey] as? String).flatMap(ChatTarget.parse(key:))
    }
}

/// 动作落地要调的三件事。抽成协议的唯一理由：`NotificationActionTests` 用假实现断言
/// "reply 的文本进了发送路径"、"approve/deny 的 choice 进了 resolveCard"，而不发任何真实通知。
///
/// 整体标 @MainActor（实现方是 `AppState`）：通知回调本来就要回主 actor 才能碰 UI 与状态，
/// 不标的话 `Non-Sendable` 的实现在 await 处跨 actor，Swift 6 会直接拒编译。
@MainActor
protocol NotificationActing: AnyObject {
    /// 打开会话（点横幅本体）。
    func notificationOpen(_ target: ChatTarget) async
    /// 把通知里的回复交给**现有发送路径**。返回是否已经上路（false = 保留通知，可进 App 再回）。
    func notificationReply(_ target: ChatTarget, text: String) async -> Bool
    /// 把批准/拒绝交给**现有 resolveCard 路径**。返回是否已处理。
    func notificationResolve(_ target: ChatTarget, sessionKey: String, choice: String) async -> Bool
}

/// 分派器：`AppDelegate.didReceive` 只做「response → plan → perform」三步，判定全在纯函数里。
@MainActor
final class NotificationActionRouter {
    private let acting: any NotificationActing

    init(_ acting: any NotificationActing) {
        self.acting = acting
    }

    /// 返回 true 表示这次点击已经处理完（调用方据此清掉那条通知）。
    @discardableResult
    func perform(_ plan: NotificationActionPlan) async -> Bool {
        switch plan {
        case .open(let target):
            await acting.notificationOpen(target)
            return true
        case .reply(let target, let text):
            return await acting.notificationReply(target, text: text)
        case .resolve(let target, let sessionKey, let choice):
            return await acting.notificationResolve(target, sessionKey: sessionKey, choice: choice)
        case .ignored(let why):
            // 点了没反应时，日志里必须有这一行 —— 否则"通知没反应"永远查不出来。
            Log.write("notify action ignored: \(why)")
            return false
        }
    }
}
