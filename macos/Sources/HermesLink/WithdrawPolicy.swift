import Foundation

/// 撤回窗口的纯判定。与 `AppState.withdraw` 的 guard 同一条规则：只有 msgId 还在
/// `withdrawable` 集合里（宽限窗内、还没被派发）才算可撤回。
enum WithdrawPolicy {
    /// 宽限窗内 = msgId 还在可撤回集合里。
    static func shouldWithdraw(msgId: String, withdrawable: Set<String>) -> Bool {
        withdrawable.contains(msgId)
    }

    /// 撤回成功后回填的草稿：当前草稿为空才用原文覆盖，否则保留用户正在打的那半句。
    /// （与 `AppState.withdraw` 里的 `if draft.isEmpty` 一致。）
    static func draftAfterWithdraw(msgText: String, currentDraft: String) -> String {
        currentDraft.isEmpty ? msgText : currentDraft
    }

    /// 剩余秒数（向上取整，永不小于 0）。`deadline` 为 nil 表示不在窗口内。
    static func remainingSeconds(deadline: Date?, now: Date) -> Int? {
        guard let deadline else { return nil }
        return max(0, Int(deadline.timeIntervalSince(now).rounded(.up)))
    }
}
