import SwiftUI

/// 同一套自适应规则（M-2d）。唯一真源是 `shared/src/main/kotlin/cd/hermes/hermeslink/Layout.kt`，
/// Android 的 `AdaptiveLayoutTest.kt` 是断言表；这里逐字移植，不另设计。
///
/// | mode     | width       | layout                                              |
/// |----------|-------------|-----------------------------------------------------|
/// | compact  | < 600dp     | 单栏：列表与聊天互斥                                  |
/// | medium   | 600–839dp   | 列表 320–360dp + 聊天                                |
/// | expanded | ≥ 840dp     | 列表 320–360dp + 聊天铺满右栏（无宽度上限，M-2f）      |
enum LayoutMode: String, CaseIterable, Sendable {
    case compact
    case medium
    case expanded
}

/// 一个宽度得到的布局。compact 时 [listWidthDp] 为 0（没有第二栏）。
/// 聊天栏没有正文宽度上限：它永远铺满自己那一栏（M-2f）。
struct LayoutPlan: Equatable, Sendable {
    let mode: LayoutMode
    let listWidthDp: Int

    /// M-387：聊天栏（pane）宽度 = 窗口 − 导航栏 − 列表栏。与 Android 两栏宿主里的
    /// `contentColumnDp()` 同义 —— 决策面板能不能 dock 成第三栏由**它**决定，不是窗口宽。
    let paneWidthDp: Int

    /// 列表与聊天同时可见（不是"列表是一条路由"）。
    var twoPane: Bool { mode != .compact }

    /// M-387 / A-419：pad 宽（≥600dp，即两栏）**且** pane 够宽（≥680dp = 320 面板 + 360 最小
    /// 聊天列）才把决策面板做成常驻**第三栏**（列表 | 聊天 | 面板 同屏并存）；更窄时面板走浮层。
    /// 与 Android `decisionPanelDocks(paneWidthDp)` 同一口径（`DecisionPanelMath.kt`）。
    var showsDecisionColumn: Bool {
        mode != .compact && AdaptiveLayout.decisionPanelDocks(paneWidthDp: paneWidthDp)
    }
}

/// `Layout.kt` 的常量与纯函数。尺寸只用这些命名常量，不在视图里另写数字。
enum AdaptiveLayout {
    static let mediumMinDp = 600
    static let expandedMinDp = 840
    static let listMinDp = 320
    static let listMaxDp = 360

    /// 导航栏宽度 = Android `NavigationRail` 默认 80dp（= `Ux.rowMin`(64) + `Ux.spaceMd`(16)，
    /// 与 `ContentView.railWidth` 同值）。两栏宿主的 pane 要从窗口里扣掉它，dock 判据才与
    /// Android 的 `paneWidthDp = screen − rail − list` 同口径。
    static let railWidthDp = Int(Ux.rowMin + Ux.spaceMd)

    /// Android `BUBBLE_WIDTH_FRACTION` / `BUBBLE_GUTTER_DP`。
    static let bubbleWidthFraction: CGFloat = 0.82
    static let bubbleGutterDp: CGFloat = 24

    /// Android `APPROVAL_WIDTH_FRACTION`：审批卡比气泡略宽，因为要放按钮。
    static let approvalWidthFraction: CGFloat = 0.86

    /// `layoutFor(widthDp)`：600 / 840 是产品边界，不是设备事实。
    static func layoutFor(widthDp: Int) -> LayoutPlan {
        let mode: LayoutMode
        switch widthDp {
        case ..<mediumMinDp: mode = .compact
        case ..<expandedMinDp: mode = .medium
        default: mode = .expanded
        }
        let list = mode == .compact ? 0 : listWidthFor(widthDp: widthDp)
        // compact（<600dp）没有列表栏，聊天就是整屏 —— 与 Android `contentColumnDp()` 的
        // "不在 pane 里时 = 屏宽" 同义。
        let pane = mode == .compact ? widthDp : widthDp - railWidthDp - list
        return LayoutPlan(mode: mode, listWidthDp: list, paneWidthDp: pane)
    }

    /// 列表栏：窗口的 38%，夹在 320–360dp。纯百分比在 1200dp 上会给出 456dp 的列表，
    /// 固定 360 又会在 600dp 上把聊天挤到 240dp。
    static func listWidthFor(widthDp: Int) -> Int {
        min(max(widthDp * 38 / 100, listMinDp), listMaxDp)
    }

    /// 聊天栏可用宽度：就是栏宽本身。不再有 840dp 上限——右栏多宽，聊天区就多宽（M-2f）。
    static func contentWidthDp(paneWidthDp: Int, plan: LayoutPlan) -> Int {
        paneWidthDp
    }

    static func contentWidth(paneWidth: CGFloat, plan: LayoutPlan) -> CGFloat {
        paneWidth
    }

    /// 气泡上限 = 列宽 × 0.82 − 24（与 Android `bubbleMaxWidthDp` 同一条）。
    static func bubbleMaxWidth(columnWidth: CGFloat) -> CGFloat {
        max(180, columnWidth * bubbleWidthFraction - bubbleGutterDp)
    }

    /// 审批卡上限 = 列宽 × 0.86（与 Android `approvalMaxWidth` 同一条）。
    static func approvalMaxWidth(columnWidth: CGFloat) -> CGFloat {
        columnWidth * approvalWidthFraction
    }

    // ---- 决策面板（M-387，与 Android `DecisionPanelMath.kt` 同一口径）----

    /// 面板栏宽（Android `DECISION_PANEL_PAD_WIDTH_DP` = 320dp）= `Ux.rowMin` × 5。
    static let panelWidthDp = 320
    static var panelWidth: CGFloat { CGFloat(panelWidthDp) }
    /// 手机形态下面板占屏宽的比例（Android `DECISION_PANEL_PHONE_FRACTION`）。
    static let decisionPanelPhoneFraction: Double = 0.88

    /// 决策面板宽度（Android `decisionPanelWidthDp(screenWidthDp:isExpanded:)`）：
    /// 收起 = 0；pad/桌面（≥600dp）= 固定 320dp；手机 = 88% 屏宽（留 12% 遮罩可点走）。
    static func decisionPanelWidthDp(screenWidthDp: Int, isExpanded: Bool) -> Int {
        guard isExpanded else { return 0 }
        if screenWidthDp >= mediumMinDp { return panelWidthDp }
        return Int(Double(screenWidthDp) * decisionPanelPhoneFraction)
    }

    /// pad/desktop 的最低宽度（Android `DECISION_PANEL_PAD_MIN_DP`）：≥ 这个宽度才算 pad。
    static let decisionPanelPadMinDp = 600
    /// dock 后必须留给聊天的**最小列宽**（Android `DECISION_PANEL_DOCK_MIN_CHAT_DP`）。
    /// 低于它（pane < 320 + 360 = 680dp）面板改为**覆盖**聊天，而不是把聊天挤成 0。
    static let decisionPanelDockMinChatDp = 360

    /// 面板能否以第三栏 **dock** 在聊天旁边（Android `decisionPanelDocks(paneWidthDp)`，A-385）：
    /// pane ≥ 面板 320 + 最小聊天列 360 = 680dp。用**pane 宽**而非窗口宽 —— 与 Android 一致。
    static func decisionPanelDocks(paneWidthDp: Int) -> Bool {
        paneWidthDp >= panelWidthDp + decisionPanelDockMinChatDp
    }

    /// 进会话时面板的**默认**开合（Android `decisionPanelStartsDocked`，A-419）：pad 宽（≥600dp）
    /// 且 pane ≥ 680dp 且用户没在本会话折叠过 → 默认 dock 成第三栏。用户折叠过的按记忆恢复。
    /// 参数与 Android 同名同义（pane 宽 / 屏宽 / 是否被用户折叠）。
    static func decisionPanelStartsDocked(paneWidthDp: Int, screenWidthDp: Int,
                                          userCollapsed: Bool) -> Bool {
        screenWidthDp >= decisionPanelPadMinDp && decisionPanelDocks(paneWidthDp: paneWidthDp) && !userCollapsed
    }

    /// 窗口宽度的便捷重载：先算出两栏宿主的 pane，再套上面那条规则。
    static func decisionPanelStartsDocked(windowDp: Int, userCollapsed: Bool) -> Bool {
        let plan = layoutFor(widthDp: windowDp)
        return decisionPanelStartsDocked(paneWidthDp: plan.paneWidthDp, screenWidthDp: windowDp,
                                         userCollapsed: userCollapsed)
    }

    /// M-387 / A-419：面板此刻是否以常驻**第三栏**呈现 —— dock 条件成立**且**已展开。
    /// 不成立时面板走浮层（覆盖形式），`ContentView` 据此决定要不要切走聊天宽度。
    static func decisionColumnVisible(plan: LayoutPlan, open: Bool) -> Bool {
        open && plan.showsDecisionColumn
    }

    /// M-387 三栏各自的宽度预算：会话列表 / 聊天 / 决策面板（导航栏固定，不进本函数）。
    /// 面板收起时 panelDp = 0、聊天铺满；判据断言「三栏同时可见时都 > 0」。
    struct ThreePaneWidths: Equatable {
        let listDp: Int
        let chatDp: Int
        let panelDp: Int
        var allPositive: Bool { listDp > 0 && chatDp > 0 && panelDp > 0 }
    }

    static func threePaneWidths(windowDp: Int, open: Bool, railWidthDp: Int) -> ThreePaneWidths {
        let plan = layoutFor(widthDp: windowDp)
        let list = plan.listWidthDp
        let panel = decisionColumnVisible(plan: plan, open: open) ? panelWidthDp : 0
        return ThreePaneWidths(listDp: list, chatDp: max(0, windowDp - railWidthDp - list - panel), panelDp: panel)
    }
}

/// `LocalContentWidthDp` 的 mac 侧对应物：布局层把"这一栏有多宽"注入环境，
/// 气泡 / 审批卡 / 输入条都从这里取，不再各自量窗口或写死上限。
private struct ContentColumnWidthKey: EnvironmentKey {
    static let defaultValue: CGFloat? = nil
}

extension EnvironmentValues {
    /// nil = 不在分栏里（等价于 Android 的 `LocalContentWidthDp = null`）。
    var contentColumnWidth: CGFloat? {
        get { self[ContentColumnWidthKey.self] }
        set { self[ContentColumnWidthKey.self] = newValue }
    }
}

extension AdaptiveLayout {
    /// 离屏渲染 / 独立预览没有注入列宽时的兜底宽度。它只是"没有测量值"的替身，
    /// **不是**上限：真实界面由布局层注入所在栏的实际宽度，不会走到这里。
    static let previewColumnWidth: CGFloat = 840

    static func columnWidth(_ injected: CGFloat?) -> CGFloat {
        injected ?? previewColumnWidth
    }
}
