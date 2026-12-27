import Foundation
import AppKit

/// 会话列表层的读写：过滤/排序、置顶/免打扰/隐藏、选择恢复、Dock 未读角标。
///
/// 搬家说明（M-434 体量棘轮）：这块原来整段在 `AppState.swift` 里，随本轮 mac 单
/// （M-423 runtime 链路 + M-428/M-431 小程序）叠加，主文件越过 591 行上限。抽到平级分片，
/// 让主类回到基线内。成员签名与行为一字未改 —— 只依赖 `AppState` 的 internal 成员
///（contacts / prefs / nodeFilter / tab / selected / lastSelected）。
extension AppState {
    /// 所有会话未读之和 —— Dock 角标显示它。
    var totalUnread: Int { contacts.reduce(0) { $0 + Int(max(0, $1.unread)) } }

    /// 回到对话页：优先恢复上一次的会话；它已经不在了就选第一个。
    /// 不这么做时，从设置切回对话会看到"选一个会话"的空页（selected 被列表销毁事件清空）。
    func restoreChatSelection() {
        guard tab == .chats else { return }
        if let selected, contacts.contains(where: { $0.id == selected }) { return }
        selected = lastSelected.flatMap { id in contacts.contains { $0.id == id } ? id : nil }
            ?? contacts.first?.id
        if let selected { Log.write("tab: restored chat selection \(selected)") }
    }

    func updateDockBadge() {
        // CLI 模式（--perf / --selftest）没有 NSApplication：NSApp 是 nil，
        // 直接碰 dockTile 会 fatalError（实测 --perf 就这么崩过）。
        guard let app = NSApp else { return }
        app.dockTile.badgeLabel = totalUnread > 0 ? String(totalUnread) : nil
    }

    var filteredContacts: [Contact] {
        var rows = contacts.filter { !prefs.isHidden($0.id) }
        if let nodeFilter { rows = rows.filter { $0.node == nodeFilter } }
        // M-442：收藏夹是本地会话（没有节点），恒排最前，凌驾于用户置顶之上 —— 它不是"若干会话
        // 之一"，而是一个固定去处。不写 pin，所以每台设备顺序一致、也不会被误埋。
        // 排序抽成纯函数 `ConversationOrder.arrange`（与 Android orderConversations 同语义），可单测。
        return ConversationOrder.arrange(rows, pinned: prefs.pinned)
    }

    // MARK: - 会话操作

    func togglePin(_ c: Contact) {
        if prefs.pinned.contains(c.id) { prefs.pinned.remove(c.id) } else { prefs.pinned.insert(c.id) }
        ConversationPrefsStore.save(prefs); prefs = prefs
    }

    func toggleMute(_ c: Contact) {
        if prefs.muted.contains(c.id) { prefs.muted.remove(c.id) } else { prefs.muted.insert(c.id) }
        ConversationPrefsStore.save(prefs); prefs = prefs
    }

    /// 从列表移除：只是不再显示。消息留在服务器上，另一台设备不受影响。
    func hide(_ c: Contact) {
        prefs.hidden.insert(c.id)
        ConversationPrefsStore.save(prefs); prefs = prefs
        if selected == c.id { selected = nil }
    }
}
