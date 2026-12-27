import Foundation
import Combine

/// 发件箱状态机（mac 侧）。与 Android `OutboxManager` 的可见状态一一对应：
/// `queued` = LOCAL_PENDING（还在撤回窗口里）、`sending` = SENDING、
/// `sent` = SENT、`failed` = FAILED/FAILED_RETRYABLE、`removed` = 用户丢弃。
///
/// 本批只做**可见与操作**：队列活在内存里，进程重启即清空。落盘是下一批，
/// 不要在这里偷偷写文件 —— 那会把「重启不丢」的验收条件提前变成半成品。
enum OutboxState: String, CaseIterable, Sendable {
    case queued
    case sending
    case sent
    case failed
    case removed

    var isPending: Bool {
        self == .queued || self == .sending || self == .failed
    }
}

/// 纯转移表。测试直接打这张表，不需要 socket、数据库或主线程。
enum OutboxTransition {
    static func dispatch(_ state: OutboxState) -> OutboxState? {
        (state == .queued || state == .failed) ? .sending : nil
    }

    static func succeed(_ state: OutboxState) -> OutboxState? {
        state == .sending ? .sent : nil
    }

    static func fail(_ state: OutboxState) -> OutboxState? {
        state == .sending ? .failed : nil
    }

    static func retry(_ state: OutboxState) -> OutboxState? {
        state == .failed ? .sending : nil
    }

    static func discard(_ state: OutboxState) -> OutboxState? {
        (state == .queued || state == .failed) ? .removed : nil
    }

    static func allows(from: OutboxState, to: OutboxState) -> Bool {
        if from == to { return true }
        switch (from, to) {
        case (.queued, .sending), (.failed, .sending),
             (.sending, .sent), (.sending, .failed):
            return true
        case (.queued, .removed), (.failed, .removed):
            return true
        default:
            return false
        }
    }
}

/// 发件箱里的一行。带上重发所需的全部内容，因为失败后聊天里的乐观行已经被回滚。
struct OutboxItem: Identifiable, Equatable {
    let id: String
    let node: String
    let profile: String
    let text: String
    var state: OutboxState
    let createdAt: Date
    var lastAttemptAt: Date?
    var attempts: Int
    var lastError: String?
    var attachments: [Attachment]
    var replyTo: Msg?

    init(id: String, node: String, profile: String, text: String,
         state: OutboxState = .queued, createdAt: Date = Date(),
         lastAttemptAt: Date? = nil, attempts: Int = 0, lastError: String? = nil,
         attachments: [Attachment] = [], replyTo: Msg? = nil) {
        self.id = id
        self.node = node
        self.profile = profile
        self.text = text
        self.state = state
        self.createdAt = createdAt
        self.lastAttemptAt = lastAttemptAt
        self.attempts = attempts
        self.lastError = lastError
        self.attachments = attachments
        self.replyTo = replyTo
    }
}

/// 进程内的发件箱视图。只由 `AppState`（主线程）改，页面通过 `@ObservedObject` 读。
@MainActor
final class OutboxCenter: ObservableObject {
    @Published private(set) var items: [OutboxItem] = []

    func item(_ id: String) -> OutboxItem? {
        items.first { $0.id == id }
    }

    func enqueue(_ item: OutboxItem) {
        items.removeAll { $0.id == item.id }
        items.append(item)
        items.sort { $0.createdAt > $1.createdAt }
    }

    @discardableResult
    func transition(_ id: String, to next: OutboxState) -> Bool {
        guard let index = items.firstIndex(where: { $0.id == id }),
              OutboxTransition.allows(from: items[index].state, to: next) else { return false }
        let wasSending = items[index].state == .sending
        items[index].state = next
        if next == .sending, !wasSending {
            items[index].attempts += 1
            items[index].lastAttemptAt = Date()
        }
        return true
    }

    @discardableResult
    func markSending(_ id: String) -> Bool {
        transition(id, to: .sending)
    }

    @discardableResult
    func markFailed(_ id: String, error: String) -> Bool {
        guard transition(id, to: .failed),
              let index = items.firstIndex(where: { $0.id == id }) else { return false }
        items[index].lastError = error
        items[index].lastAttemptAt = Date()
        return true
    }

    func remove(_ id: String) {
        items.removeAll { $0.id == id }
    }
}
