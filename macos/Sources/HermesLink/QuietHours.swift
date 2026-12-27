import Foundation

/// 「这段时间别吵我」—— 跨午夜的窗口。
///
/// 与 Android 的 `shared/src/main/kotlin/cd/hermes/hermeslink/QuietHours.kt` 是同一套语义：
/// `from == to` 表示没有窗口（不是全天静音），`from > to` 表示跨午夜（22:30 → 07:00 是一段，
/// 不是两段）。这里只做分钟数上的算术，通知路径只负责读时钟与设置。
enum QuietHours {
    /// 一次判定。`valid` 与 `active` 分开：开关关掉、时间写错、真正在时段内是三种状态，
    /// 日志里要能分清（与 Kotlin 的 `Decision` 同形）。
    struct Decision: Equatable, Sendable {
        let valid: Bool
        let active: Bool
    }

    /// "HH:mm" → 当天第几分钟；解析不了返回 nil（永不抛错：设置里的笔误不能把通知永久静音）。
    static func minuteOfDay(_ hhmm: String) -> Int? {
        let parts = hhmm.trimmingCharacters(in: .whitespacesAndNewlines).split(separator: ":")
        guard parts.count == 2,
              let hour = Int(parts[0]),
              let minute = Int(parts[1]),
              (0...23).contains(hour),
              (0...59).contains(minute) else { return nil }
        return hour * 60 + minute
    }

    /// 当天第几分钟 → "HH:mm"；与 `minuteOfDay` 互逆，超出一天时按 24 小时取模。
    static func format(_ minute: Int) -> String {
        let m = ((minute % 1440) + 1440) % 1440
        return String(format: "%02d:%02d", m / 60, m % 60)
    }

    /// `nowMinute` 是否落在 `[fromMinute, toMinute)` 内。
    static func active(nowMinute: Int, fromMinute: Int, toMinute: Int,
                       enabled: Bool = true) -> Bool {
        guard enabled else { return false }
        let now = ((nowMinute % 1440) + 1440) % 1440
        let from = ((fromMinute % 1440) + 1440) % 1440
        let to = ((toMinute % 1440) + 1440) % 1440
        if from == to { return false }
        return from < to ? (now >= from && now < to) : (now >= from || now < to)
    }

    /// 解析保存的窗口再判定。这就是 Android `QuietHours.decide` 的 Swift 版本。
    static func decide(enabled: Bool, from: String, to: String, nowMinute: Int) -> Decision {
        guard let fromMinute = minuteOfDay(from), let toMinute = minuteOfDay(to) else {
            return Decision(valid: false, active: false)
        }
        return Decision(valid: true,
                        active: active(nowMinute: nowMinute, fromMinute: fromMinute,
                                       toMinute: toMinute, enabled: enabled))
    }

    /// 当前时刻的分钟数（只在这里读系统时钟，纯函数不碰它）。
    static func nowMinute(_ date: Date = Date(), calendar: Calendar = .current) -> Int {
        let parts = calendar.dateComponents([.hour, .minute], from: date)
        return (parts.hour ?? 0) * 60 + (parts.minute ?? 0)
    }
}

/// 一条消息是否该投递系统通知。
///
/// 与 Android `Notify.kt` 的顺序同义：会话静音优先；静音时段只拦普通消息，
/// 审批/卡片仍会到（它们会卡住节点，静音掉等于卡住所有工作）。
enum NotificationPolicy {
    static func allowsMessage(muted: Bool, quiet: QuietHours.Decision, kind: String) -> Bool {
        if kind == "approval" { return true }
        if muted { return false }
        return !quiet.active
    }
}
