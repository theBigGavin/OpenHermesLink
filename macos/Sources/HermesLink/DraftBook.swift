import Foundation

/// 切窗时草稿的搬运规则：把当前窗的草稿存回它那把椅子，再取出新窗自己那份。
///
/// 旧实现里 `AppState` 只有**一个** `@Published var draft: String`（AppState.swift:116），
/// 所有会话共用同一份字符串；而 `ChatView` 把**每个**会话的输入框都绑到同一个 `$state.draft`
/// （ChatView.swift:282）。切窗只改 `selected`、不动 `draft`，于是上一窗没发出去的半句
/// 原样留在输入框里，被带进新窗（owner 报的 #175）。
///
/// 规则抽成不依赖 `AppState` 的纯函数：`AppState.selected` 的 `didSet` 是它的取值壳，
/// 单测见 Tests/DraftBookTest.swift（与 `WithdrawPolicy` / `AppState.withdraw` 同一做法）。
enum DraftBook {
    /// - Parameters:
    ///   - old: 刚离开的会话 key（nil = 之前没选中会话）。
    ///   - new: 要切到的会话 key（nil = 回到无选中）。
    ///   - currentDraft: 当前输入框里的草稿（属于 `old`）。
    ///   - drafts: 之前各窗存下的草稿表。
    /// - Returns: 把当前草稿存回旧窗后的草稿表，以及新窗该显示的草稿。
    static func switching(from old: String?, to new: String?,
                          currentDraft: String,
                          drafts: [String: String]) -> (drafts: [String: String], draft: String) {
        // 不变式：`drafts` 永远记着当前窗的最新草稿。所以即使 old == new
        // （含 old == new == nil），也要把当前草稿记回表再从表里取，别走早退。
        var table = drafts
        if let old { table[old] = currentDraft }
        return (table, new.flatMap { table[$0] } ?? "")
    }

    /// 把一段文本放回它**自己的**会话窗（发送失败还原 / 撤回 / 重发时用）。
    ///
    /// 旧写法一律 `draft = text`：发送是异步的，用户在网络往返（或宽限窗倒计时）期间切了窗，
    /// 这段文字就落进**新窗**的输入框 —— 看起来像"上一窗的草稿粘到这一窗"（owner 报的 #364）。
    /// 规则：目标窗 = 当前窗就直接写 `draft`；否则只写 `drafts[目标]`，当前窗一字不动。
    ///
    /// - Parameters:
    ///   - text: 要放回的文本（失败/撤回/重发的原文）。
    ///   - key: 这段文本所属的会话 key（`node/profile`）。
    ///   - selected: 当前选中的会话 key（决定写 `draft` 还是只写表）。
    ///   - currentDraft: 当前输入框里的草稿。
    ///   - drafts: 各窗已存下的草稿表。
    /// - Returns: 记回当前窗草稿、并放进目标窗之后的草稿表与新输入框草稿。
    static func restoring(_ text: String, to key: String,
                          selected: String?, currentDraft: String,
                          drafts: [String: String]) -> (drafts: [String: String], draft: String) {
        var table = drafts
        // 先把当前窗的最新草稿记回表，保持不变式（与 switching 同一做法）。
        if let selected { table[selected] = currentDraft }
        table[key] = text
        return (table, key == selected ? text : currentDraft)
    }
}
