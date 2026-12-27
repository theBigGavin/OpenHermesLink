import Foundation

/// 智能交接的**客户端一侧**：状态镜像 + 横幅文案。
///
/// 执行权在网关（`_run_handoff`）：点一下「立即交接」只是授权，之后 stop → 写文档 →
/// `/new` → `/model` → 读文档 全由网关做，每一步广播 `handoff.progress`。客户端因此只做三件事：
///   1. 认领（`POST /api/v1/handoff/start` 的 CAS，只有一台设备会赢）；
///   2. 跟着帧显示进度；
///   3. 把开关与按节点模型写回网关（`/api/v1/handoff-config`）。
///
/// 这套语义与 Android 的 `Link.handoffState/Step` 完全一致（0.6.1 之后 Android 也删掉了本地驱动：
/// 进程被杀会留下一个没人推进的认领）。所以这里**没有**驱动序列的代码，只有镜像。
enum HandoffStep: String, Equatable {
    case writing, rotating, resuming

    /// 网关的 step 码 → 客户端阶段。未识别的（含 stopping）都算 writing：
    /// 那几步对用户是同一件事「还在准备文档」。
    init?(wire: String) {
        switch wire {
        case "writing", "stopping": self = .writing
        case "rotating": self = .rotating
        case "resuming", "done", "aborted": self = .resuming
        default: return nil
        }
    }

    /// 文案由客户端决定（网关只发 step 码），否则中文会漏进英文界面。
    var note: String {
        switch self {
        case .writing: return L10n.t("正在让 agent 写交接文档…")
        case .rotating: return L10n.t("交接文档已就绪，正在开新会话…")
        case .resuming: return L10n.t("新会话已开，正在让它读交接文档…")
        }
    }
}

/// 一个会话的交接状态（键是 `node/profile`：五台节点都有叫 default 的会话）。
struct HandoffMirror: Equatable {
    /// `pending` | `running` | `resolved`；缺席 = 没有交接。
    private(set) var states: [String: String] = [:]
    private(set) var steps: [String: HandoffStep] = [:]
    private(set) var notes: [String: String] = [:]

    static func key(_ node: String, _ profile: String) -> String {
        profile.isEmpty ? node : (node.isEmpty ? profile : "\(node)/\(profile)")
    }

    func state(_ key: String) -> String? { states[key] }
    func step(_ key: String) -> HandoffStep? { steps[key] }
    func note(_ key: String) -> String? { notes[key] }
    func banner(_ key: String) -> HandoffBanner? {
        HandoffBanner.make(step: steps[key], note: notes[key], state: states[key])
    }

    // MARK: - 帧

    /// 回放一帧 `handoff.*`。返回这条会话是否真的变了（AppState 据此触发重绘）。
    /// 只有 4 个按会话的 op 走这里；`handoff.config` 是全局设置，由 AppState 处理。
    @discardableResult
    mutating func apply(frame f: [String: Any]) -> Bool {
        let op = (f["op"] as? String) ?? ""
        let node = (f["node"] as? String) ?? ""
        let profile = (f["profile"] as? String) ?? ""
        guard !profile.isEmpty else { return false }
        let key = Self.key(node, profile)
        let before = snapshot(key)
        switch op {
        case "handoff.alert":
            // 网关看到压缩被阻塞的警告：这只是提示，不自动发任何消息。
            states[key] = "pending"
        case "handoff.running":
            // 另一台设备认领成功了（CAS）。本机若正在跑自己的步骤就不要被覆盖。
            if steps[key] == nil { states[key] = "running" }
        case "handoff.progress":
            let raw = (f["step"] as? String) ?? ""
            let step = HandoffStep(wire: raw)
            let wireNote = (f["note"] as? String) ?? ""
            notes[key] = step?.note ?? wireNote
            if let step { steps[key] = step } else if !wireNote.isEmpty { steps[key] = .writing }
            if raw == "done" || raw == "aborted" {
                states[key] = "resolved"
                // 完成/中止后不留 step：「交接进行中…」曾在服务端已完成时还挂在屏幕上。
                if raw == "done" { steps[key] = nil }
            }
        case "handoff.resolved":
            states[key] = "resolved"
            notes[key] = nil
            steps[key] = nil
        default:
            return false
        }
        return snapshot(key) != before
    }

    /// 已认领（本机点了按钮）。先写本地再等往返：网关会把 `handoff.running` 也广播给本机，
    /// 若此时 step 还是 nil，横幅会翻成「已在其他端处理」——那是 2026-10-27 owner 报过的现象。
    mutating func claim(_ key: String) {
        steps[key] = .writing
        notes[key] = HandoffStep.writing.note
        states[key] = "running"
    }

    /// 认领失败（别的设备在租约内）：不是错误，横幅转为「已在其他端处理」。
    mutating func claimLost(_ key: String) {
        steps[key] = nil
        notes[key] = nil
        states[key] = "running"
    }

    /// 忽略/结束：本地先清，服务端 resolve 让**所有**设备的横幅一起消失。
    mutating func dismiss(_ key: String) {
        states[key] = "resolved"
        notes[key] = nil
        steps[key] = nil
    }

    /// 联系人载荷里的 `handoff_state` 是权威值（它处理租约过期：死掉的认领会读成 pending）。
    mutating func applyContacts(_ rows: [(key: String, state: String?)]) {
        for row in rows {
            let s = row.state ?? ""
            if s == "resolved" {
                states[row.key] = nil
                steps[row.key] = nil
                notes[row.key] = nil
            } else if !s.isEmpty {
                states[row.key] = s
            } else if steps[row.key] == nil {
                // 没有交接、本机也没有在跑：清掉旧值，否则冷启动后旧横幅会复活。
                states[row.key] = nil
                notes[row.key] = nil
            }
        }
    }

    private func snapshot(_ key: String) -> String {
        "\(states[key] ?? "-")|\(steps[key]?.rawValue ?? "-")|\(notes[key] ?? "-")"
    }
}

/// 横幅该显示什么、能给哪些按钮。纯函数：`--selftest --handoff` 与单测直接断言它。
struct HandoffBanner: Equatable {
    var text: String
    var detail: String?
    var canStart: Bool
    var canTakeover: Bool
    var canDismiss: Bool

    static func make(step: HandoffStep?, note: String?, state: String?) -> HandoffBanner? {
        let remoteRunning = step == nil && state == "running"
        let visible = step != nil || note != nil || state == "pending" || state == "running"
        guard visible else { return nil }
        let text: String
        if step != nil {
            text = note ?? L10n.t("交接进行中…")
        } else if remoteRunning {
            text = L10n.t("交接已在其他端处理")
        } else if let note {
            text = note
        } else {
            text = L10n.t("上下文已超过压缩阈值且压缩被阻塞。建议交接——这条提示不会自动发送任何消息。")
        }
        let showDetail = step == nil && note == nil && !remoteRunning
        return HandoffBanner(
            text: text,
            detail: showDetail ? L10n.t("交接会先写文档，再开新会话并接着做。") : nil,
            canStart: step == nil && state == "pending",
            canTakeover: step == nil && remoteRunning,
            canDismiss: step == nil && !remoteRunning)
    }
}
