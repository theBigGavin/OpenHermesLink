import Foundation

/// 记住「用户把 dock 的决策面板折叠了没有」——按会话（node/profile）持久化，与 Android
/// `DecisionPanelPrefs.kt` 同一语义（A-419）。
///
/// 宽屏（pad/pane 够宽）现在**默认**把面板 dock 成第三栏；owner 把 0.7.97 读成「没有三栏结构」
/// 正是因为它以前一律默认收起、右缘把手又容易被忽略。要跨重进保留的只有用户自己的选择：
/// 在本会话折叠过一次之后，重进仍保持折叠，不再每次都弹开。
///
/// 键用 `(node, profile)`（与 `ScrollMemory` 同一把会话身份）；「面板被折叠了」不是秘密，用普通
/// `UserDefaults` 即可。
enum DecisionPanelPrefs {
    private static func key(_ node: String, _ profile: String) -> String {
        "decision.panel.folded.\(node)/\(profile)"
    }

    /// 用户在本会话显式折叠过 dock 的面板 → true。
    static func isCollapsed(node: String, profile: String) -> Bool {
        UserDefaults.standard.bool(forKey: key(node, profile))
    }

    static func setCollapsed(node: String, profile: String, collapsed: Bool) {
        UserDefaults.standard.set(collapsed, forKey: key(node, profile))
    }
}
