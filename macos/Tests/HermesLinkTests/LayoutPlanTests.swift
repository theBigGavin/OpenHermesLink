import XCTest
@testable import HermesLink

/// `shared/.../Layout.kt` 的断言表，逐条照抄成 Swift 版（M-2d）。
/// 同一组宽度、同一边界、同一结论：两端对"窗口多宽时列表多宽、正文多宽"必须只有一个答案。
final class LayoutPlanTests: XCTestCase {

    func testAPhoneStaysSingleColumnAndPaysNoListWidth() {
        for w in [320, 360, 411, 480, 599] {
            let plan = AdaptiveLayout.layoutFor(widthDp: w)
            XCTAssertEqual(plan.mode, .compact, "width \(w)")
            XCTAssertFalse(plan.twoPane, "width \(w) must not reserve a list column")
            XCTAssertEqual(plan.listWidthDp, 0, "width \(w)")
        }
    }

    /// 聊天栏 = 窗口 − 左侧导航（80，M-2e）− 会话列表（320–360）。没有第三条宽度规则。
    private func chatPaneWidth(windowDp: Int) -> Int {
        let plan = AdaptiveLayout.layoutFor(widthDp: windowDp)
        return windowDp - Int(ContentView.railWidth) - plan.listWidthDp
    }

    func testTheFirstTwoPaneWidthIsExactly600dp() {
        XCTAssertEqual(AdaptiveLayout.layoutFor(widthDp: 599).mode, .compact)
        XCTAssertEqual(AdaptiveLayout.layoutFor(widthDp: 600).mode, .medium)
        XCTAssertTrue(AdaptiveLayout.layoutFor(widthDp: 600).twoPane)
        XCTAssertEqual(AdaptiveLayout.layoutFor(widthDp: 839).mode, .medium)
        XCTAssertEqual(AdaptiveLayout.layoutFor(widthDp: 840).mode, .expanded)
    }

    func testTheListColumnStaysInside320To360dpAtEveryTwoPaneWidth() {
        for w in stride(from: 600, through: 2000, by: 7) {
            let plan = AdaptiveLayout.layoutFor(widthDp: w)
            XCTAssertTrue(
                (AdaptiveLayout.listMinDp...AdaptiveLayout.listMaxDp).contains(plan.listWidthDp),
                "width \(w) gave a \(plan.listWidthDp)dp list"
            )
        }
    }

    func testTheListColumnIsAClampedShareOfTheWindow() {
        // 38% of 600 would be 228 — too narrow for a profile name, so it floors at 320.
        XCTAssertEqual(AdaptiveLayout.layoutFor(widthDp: 600).listWidthDp, AdaptiveLayout.listMinDp)
        // 38% of 1200 would be 456 — that starves the chat for no reason, so it caps at 360.
        XCTAssertEqual(AdaptiveLayout.layoutFor(widthDp: 1200).listWidthDp, AdaptiveLayout.listMaxDp)
        // In between it really is a percentage.
        XCTAssertEqual(AdaptiveLayout.layoutFor(widthDp: 900).listWidthDp, 342)
    }

    func testA600dpWindowStillLeavesAUsableChatNextToTheList() {
        let plan = AdaptiveLayout.layoutFor(widthDp: 600)
        let chat = AdaptiveLayout.contentWidthDp(paneWidthDp: 600 - plan.listWidthDp, plan: plan)
        XCTAssertGreaterThanOrEqual(chat, 280, "chat pane was \(chat)dp")
    }

    /// M-2f：聊天区没有 840dp 上限。栏宽 = 窗口 − 80 导航 − 列表。
    /// 旧实现把 1600/2400 都截成 840；现在它们必须原样铺满右栏。
    func testExpandedChatUsesTheWholePaneWithoutACap() {
        // 1200 − 80 − 360 = 760；1600 − 80 − 360 = 1160；2400 − 80 − 360 = 1960。
        for (window, expected) in [(1200, 760), (1600, 1160), (2400, 1960)] {
            let plan = AdaptiveLayout.layoutFor(widthDp: window)
            XCTAssertEqual(plan.mode, .expanded, "window \(window)")
            XCTAssertEqual(chatPaneWidth(windowDp: window), expected)
            XCTAssertEqual(AdaptiveLayout.contentWidthDp(paneWidthDp: expected, plan: plan), expected,
                           "window \(window) clamped the \(expected)dp chat pane")
            XCTAssertEqual(AdaptiveLayout.contentWidth(paneWidth: CGFloat(expected), plan: plan),
                           CGFloat(expected), "window \(window) clamped the \(expected)pt chat pane")
        }
    }

    /// 判据窗口：1440 − 80 − 360 = 1000pt（真机聊天滚动区应与它差 ≤2pt）。
    func test1440WindowGivesTheFull1000ptChatPane() {
        let plan = AdaptiveLayout.layoutFor(widthDp: 1440)
        let pane = chatPaneWidth(windowDp: 1440)
        XCTAssertEqual(pane, 1000)
        XCTAssertEqual(AdaptiveLayout.contentWidthDp(paneWidthDp: pane, plan: plan), pane)
    }

    /// 任何两栏宽度下 contentWidth 都是恒等：没有上限、没有 clamp。
    func testContentWidthNeverClampsAtAnyWidth() {
        for w in stride(from: 600, through: 4000, by: 13) {
            let plan = AdaptiveLayout.layoutFor(widthDp: w)
            let pane = w - Int(ContentView.railWidth) - plan.listWidthDp
            XCTAssertGreaterThan(pane, 0, "window \(w)")
            XCTAssertEqual(AdaptiveLayout.contentWidthDp(paneWidthDp: pane, plan: plan), pane,
                           "window \(w) clamped a \(pane)dp chat pane")
            XCTAssertEqual(AdaptiveLayout.contentWidth(paneWidth: CGFloat(pane), plan: plan),
                           CGFloat(pane), "window \(w) clamped a \(pane)pt chat pane")
        }
    }

    func testABubbleIs82PercentOfTheChatPaneNeverOfTheTablet() {
        let plan = AdaptiveLayout.layoutFor(widthDp: 1200)
        let column = chatPaneWidth(windowDp: 1200)
        XCTAssertEqual(column, 760)
        let bubble = AdaptiveLayout.bubbleMaxWidth(columnWidth: CGFloat(column))
        XCTAssertEqual(bubble,
                       CGFloat(column) * AdaptiveLayout.bubbleWidthFraction
                           - AdaptiveLayout.bubbleGutterDp,
                       accuracy: 0.001)
        XCTAssertEqual(AdaptiveLayout.bubbleWidthFraction, 0.82, accuracy: 0.0001)
        // 气泡仍按栏宽推导，而不是整窗宽度。
        XCTAssertLessThan(bubble, AdaptiveLayout.bubbleMaxWidth(columnWidth: 1200) - 100)
        XCTAssertLessThanOrEqual(bubble, CGFloat(column) * AdaptiveLayout.bubbleWidthFraction)
    }

    func testApprovalCardIs86PercentOfTheColumn() {
        XCTAssertEqual(AdaptiveLayout.approvalWidthFraction, 0.86, accuracy: 0.0001)
        XCTAssertEqual(AdaptiveLayout.approvalMaxWidth(columnWidth: 840),
                       840 * 0.86,
                       accuracy: 0.001)
        XCTAssertEqual(AdaptiveLayout.approvalMaxWidth(columnWidth: 400),
                       400 * 0.86,
                       accuracy: 0.001)
    }

    func testWidthForAListNeverExceedsTheWindowItIsDrawnIn() {
        for w in stride(from: 600, through: 1200, by: 11) {
            XCTAssertLessThan(AdaptiveLayout.listWidthFor(widthDp: w), w, "width \(w)")
        }
    }

    /// M-2e：导航栏必须与 Android 的 Material `NavigationRail` 默认宽度同为 80dp。
    /// 88 → 80 不是审美调整：同宽窗口下多出的 8pt 直接从列表+正文里扣。
    func testRailIsTheAndroidMaterialDefaultEighty() {
        XCTAssertEqual(ContentView.railWidth, 80, accuracy: 0.001)
        XCTAssertEqual(ContentView.railWidth, Ux.rowMin + Ux.spaceMd, accuracy: 0.001)
        XCTAssertEqual(Ux.rowMin, 64)
        XCTAssertEqual(Ux.spaceMd, 16)
    }

    // MARK: - M-387：宽屏三栏（列表 | 聊天 | 决策面板），与 Android 同契约（A-385/A-419）

    /// Android `decisionPanelDocks(paneWidthDp)`（`DecisionPanelMath.kt`）：pane ≥ 320 + 360 = 680。
    func testDecisionPanelDocksMatchesAndroid() {
        XCTAssertFalse(AdaptiveLayout.decisionPanelDocks(paneWidthDp: 320))
        XCTAssertFalse(AdaptiveLayout.decisionPanelDocks(paneWidthDp: 679))
        XCTAssertTrue(AdaptiveLayout.decisionPanelDocks(paneWidthDp: 680))
        XCTAssertTrue(AdaptiveLayout.decisionPanelDocks(paneWidthDp: 840))
        XCTAssertEqual(AdaptiveLayout.panelWidthDp + AdaptiveLayout.decisionPanelDockMinChatDp, 680)
    }

    /// M-387/A-419：dock 成第三栏的条件是「pad 宽（≥600dp）**且** pane ≥ 680dp」，与 Android
    /// `decisionPanelDocks` 同一口径。窗口 1120dp 时 list 已封顶 360、pane = 1120−80−360 = 680，
    /// 正是阈值；1119dp 差 1dp 就退回浮层。
    func testDecisionColumnNeedsAWideEnoughPane() {
        XCTAssertFalse(AdaptiveLayout.layoutFor(widthDp: 599).showsDecisionColumn, "compact（<600dp）")
        XCTAssertFalse(AdaptiveLayout.layoutFor(widthDp: 600).showsDecisionColumn, "600dp：pane 只 200")
        XCTAssertFalse(AdaptiveLayout.layoutFor(widthDp: 840).showsDecisionColumn, "840dp：pane 只 440")
        XCTAssertFalse(AdaptiveLayout.layoutFor(widthDp: 1119).showsDecisionColumn, "pane 679 < 680")
        XCTAssertTrue(AdaptiveLayout.layoutFor(widthDp: 1120).showsDecisionColumn, "pane 680 达标")
        XCTAssertTrue(AdaptiveLayout.layoutFor(widthDp: 1440).showsDecisionColumn)
        // 阈值那一档的 pane 必须恰好是 680。
        XCTAssertEqual(AdaptiveLayout.layoutFor(widthDp: 1120).paneWidthDp, 680)
    }

    /// A-419：进会话时面板的默认是「能 dock 就 dock」——与 Android `decisionPanelStartsDocked`
    /// 同名同义（pane / screen / userCollapsed 三个参数）。
    func testDecisionPanelStartsDockedMirrorsAndroid() {
        // 1280 screen = 80 rail + 360 list + 840 pane（Android 判据里的样例）。
        XCTAssertTrue(AdaptiveLayout.decisionPanelStartsDocked(paneWidthDp: 840, screenWidthDp: 1280,
                                                              userCollapsed: false))
        // 800 screen → pane 400 < 680：不 dock。
        XCTAssertFalse(AdaptiveLayout.decisionPanelStartsDocked(paneWidthDp: 400, screenWidthDp: 800,
                                                               userCollapsed: false))
        // 竖屏手机（392dp）：compact，不 dock。
        XCTAssertFalse(AdaptiveLayout.decisionPanelStartsDocked(paneWidthDp: 392, screenWidthDp: 392,
                                                               userCollapsed: false))
        // 阈值两侧。
        XCTAssertTrue(AdaptiveLayout.decisionPanelStartsDocked(paneWidthDp: 680, screenWidthDp: 771,
                                                              userCollapsed: false))
        XCTAssertFalse(AdaptiveLayout.decisionPanelStartsDocked(paneWidthDp: 679, screenWidthDp: 771,
                                                               userCollapsed: false))
        // 用户折叠过 → 默认不再 dock。
        XCTAssertFalse(AdaptiveLayout.decisionPanelStartsDocked(paneWidthDp: 840, screenWidthDp: 1280,
                                                               userCollapsed: true))
    }

    /// 便捷重载（窗口宽 → 内部先算 pane）与三参数版同结论，钉住它不会漂。
    func testDecisionPanelStartsDockedByWindow() {
        XCTAssertTrue(AdaptiveLayout.decisionPanelStartsDocked(windowDp: 1280, userCollapsed: false))
        XCTAssertTrue(AdaptiveLayout.decisionPanelStartsDocked(windowDp: 1120, userCollapsed: false))
        XCTAssertFalse(AdaptiveLayout.decisionPanelStartsDocked(windowDp: 1119, userCollapsed: false))
        XCTAssertFalse(AdaptiveLayout.decisionPanelStartsDocked(windowDp: 800, userCollapsed: false))
        XCTAssertFalse(AdaptiveLayout.decisionPanelStartsDocked(windowDp: 480, userCollapsed: false))
        XCTAssertFalse(AdaptiveLayout.decisionPanelStartsDocked(windowDp: 1280, userCollapsed: true))
    }

    /// 面板栏宽与 Android `DECISION_PANEL_PAD_WIDTH_DP`（320dp）同值，= Ux.rowMin × 5。
    func testDecisionPanelWidthMatchesAndroid() {
        XCTAssertEqual(AdaptiveLayout.panelWidthDp, 320)
        XCTAssertEqual(AdaptiveLayout.panelWidth, 320, accuracy: 0.001)
        XCTAssertEqual(AdaptiveLayout.panelWidth, Ux.rowMin * 5, accuracy: 0.001)
    }

    /// Android `decisionPanelWidthDp` 三态：收起 0 / pad 320 / 手机 88%。
    func testDecisionPanelWidthThreeStates() {
        XCTAssertEqual(AdaptiveLayout.decisionPanelWidthDp(screenWidthDp: 411, isExpanded: false), 0)
        XCTAssertEqual(AdaptiveLayout.decisionPanelWidthDp(screenWidthDp: 411, isExpanded: true),
                       Int(411.0 * 0.88))
        XCTAssertEqual(AdaptiveLayout.decisionPanelWidthDp(screenWidthDp: 600, isExpanded: true), 320)
        XCTAssertEqual(AdaptiveLayout.decisionPanelWidthDp(screenWidthDp: 1440, isExpanded: true), 320)
    }

    /// Android 侧在同一宽度下的三栏读数（照 `Layout.kt` + `DecisionPanelMath.kt` 重述一遍，
    /// 只在测试里当**期望值**用，不是第二份实现）。
    private func androidWidths(windowDp: Int) -> (list: Int, chat: Int, panel: Int) {
        if windowDp < 600 { return (0, windowDp, 0) }
        let list = min(max(windowDp * 38 / 100, 320), 360)
        let pane = windowDp - 80 - list
        let docked = pane >= 320 + 360
        let panel = docked ? 320 : 0
        return (list, pane - panel, panel)
    }

    /// M-387 判据：宽屏三栏**同时可见**，且三栏宽度各自 > 0（列表 | 聊天 | 面板）。
    func testThreeColumnsShareWidthAndAreAllPositive() {
        for w in [1120, 1200, 1280, 1440, 2000] {
            let t = AdaptiveLayout.threePaneWidths(windowDp: w, open: true,
                                                   railWidthDp: AdaptiveLayout.railWidthDp)
            XCTAssertTrue(t.allPositive,
                          "window \(w): list=\(t.listDp) chat=\(t.chatDp) panel=\(t.panelDp)")
            XCTAssertEqual(t.panelDp, AdaptiveLayout.panelWidthDp, "window \(w) 面板栏宽应固定 320")
            XCTAssertEqual(t.chatDp, w - AdaptiveLayout.railWidthDp - t.listDp - t.panelDp)
        }
    }

    /// 「同宽并排读数（逐项差 ≤2）」：同一窗口宽度下，mac 的三栏宽必须与 Android 逐项对齐。
    /// 逐档打印并排读数，任一项差 > 2dp/pt 即红。
    func testThreePaneWidthsMatchAndroidAtTheSameWidth() {
        let tolerance = 2
        print("PARITY  (mac ↔ Android, same window width; each column diff must be ≤\(tolerance))")
        print("PARITY  width  android[list,chat,panel]  mac[list,chat,panel]  delta  ok")
        for w in [600, 800, 1000, 1119, 1120, 1200, 1280, 1440, 2000] {
            let a = androidWidths(windowDp: w)
            let m = AdaptiveLayout.threePaneWidths(windowDp: w, open: true,
                                                   railWidthDp: AdaptiveLayout.railWidthDp)
            let dList = abs(a.list - m.listDp)
            let dChat = abs(a.chat - m.chatDp)
            let dPanel = abs(a.panel - m.panelDp)
            let ok = dList <= tolerance && dChat <= tolerance && dPanel <= tolerance
            print("PARITY  \(w)  [\(a.list),\(a.chat),\(a.panel)]  [\(m.listDp),\(m.chatDp),\(m.panelDp)]"
                  + "  [\(dList),\(dChat),\(dPanel)]  \(ok ? "OK" : "DIFF")")
            XCTAssertEqual(m.listDp, a.list, accuracy: tolerance, "window \(w) list 栏宽差 > \(tolerance)")
            XCTAssertEqual(m.chatDp, a.chat, accuracy: tolerance, "window \(w) chat 栏宽差 > \(tolerance)")
            XCTAssertEqual(m.panelDp, a.panel, accuracy: tolerance, "window \(w) panel 栏宽差 > \(tolerance)")
            XCTAssertTrue(ok, "window \(w) 三栏逐项差超 \(tolerance)")
        }
    }

    /// M-387 判据：面板**可开可收** —— 宽屏开=占宽、关=不占宽且聊天铺满；窄屏一律不收成第三栏。
    func testDecisionPanelColumnOpensAndCloses() {
        let wide = AdaptiveLayout.layoutFor(widthDp: 1200)
        XCTAssertTrue(AdaptiveLayout.decisionColumnVisible(plan: wide, open: true))
        XCTAssertFalse(AdaptiveLayout.decisionColumnVisible(plan: wide, open: false))
        let open = AdaptiveLayout.threePaneWidths(windowDp: 1200, open: true,
                                                  railWidthDp: AdaptiveLayout.railWidthDp)
        let closed = AdaptiveLayout.threePaneWidths(windowDp: 1200, open: false,
                                                    railWidthDp: AdaptiveLayout.railWidthDp)
        XCTAssertGreaterThan(open.panelDp, 0, "展开时面板占宽")
        XCTAssertEqual(closed.panelDp, 0, "收起时面板不占宽")
        XCTAssertEqual(closed.chatDp, 1200 - AdaptiveLayout.railWidthDp - closed.listDp, "收起时聊天铺满")
        XCTAssertGreaterThan(closed.chatDp, open.chatDp, "收起后聊天更宽")
        XCTAssertFalse(AdaptiveLayout.decisionColumnVisible(plan: AdaptiveLayout.layoutFor(widthDp: 600), open: true),
                       "600dp 不收成第三栏（走浮层）")
    }
}
