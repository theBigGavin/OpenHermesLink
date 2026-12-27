import Foundation

/// 静音时段的读写。设置值跟着 `ConversationPrefs` 落盘，和置顶/免打扰同一份文件。
extension AppState {
    var quietEnabled: Bool { prefs.quietEnabled }
    var quietFrom: String { prefs.quietFrom }
    var quietTo: String { prefs.quietTo }

    func setQuietEnabled(_ enabled: Bool) {
        prefs.quietEnabled = enabled
        persistPrefs()
    }

    func setQuietFrom(_ value: String) {
        prefs.quietFrom = value
        persistPrefs()
    }

    func setQuietTo(_ value: String) {
        prefs.quietTo = value
        persistPrefs()
    }

    /// 静音时段与 Android `Notify.kt` 同一套判定：普通消息在窗口内不投递，
    /// 审批仍到（它会卡住节点）；会话级免打扰优先级更高。
    func notifyIfAllowed(key: String, node: String, profile: String, msg: Msg) {
        let quiet = QuietHours.decide(enabled: prefs.quietEnabled,
                                      from: prefs.quietFrom,
                                      to: prefs.quietTo,
                                      nowMinute: QuietHours.nowMinute())
        guard NotificationPolicy.allowsMessage(muted: prefs.isMuted(key),
                                               quiet: quiet, kind: msg.kind) else { return }
        Notifier.notifyIncoming(kind: msg.kind, node: node, profile: profile,
                                body: msg.text, meta: msg.meta)
    }

    private func persistPrefs() {
        ConversationPrefsStore.save(prefs)
        prefs = prefs
    }
}
