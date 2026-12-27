import XCTest
@testable import HermesLink

/// M-4 多会话浮窗纯逻辑回归（上限/拒绝不丢/状态机/`(node,slug)` 定位/扇形对称），不依赖真 WebView。
final class MiniAppFloatTests: XCTestCase {

    private func app(_ slug: String, node: String = "n1", title: String? = nil) -> MiniApp {
        MiniApp(slug: slug, title: title ?? slug, url: "https://\(slug).example.com",
                node: node, icon: "", runtime: "web", publicUrl: "")
    }

    private func key(_ slug: String, _ node: String = "n1") -> MiniAppSessionKey {
        MiniAppSessionKey(node: node, slug: slug)
    }

    func testCapIsFourAndRejectingFifthKeepsExistingFour() {
        var m = MiniAppSessionModel()
        XCTAssertEqual(MiniAppSessionModel.maxEntries, 4)

        XCTAssertTrue(m.enter(app("a")))
        XCTAssertTrue(m.enter(app("b")))
        XCTAssertTrue(m.enter(app("c")))
        XCTAssertTrue(m.enter(app("d")))
        XCTAssertEqual(m.openCount, 4)
        let activeBefore = m.activeKey

        // 第 5 个被拒绝；前 4 个一个都不丢，占屏会话也不变。
        XCTAssertFalse(m.enter(app("e")))
        XCTAssertEqual(m.openCount, 4)
        XCTAssertEqual(m.sessions.map(\.key.id), ["n1/a", "n1/b", "n1/c", "n1/d"])
        XCTAssertEqual(m.activeKey, activeBefore)
        XCTAssertNil(m.find(key("e")))
    }

    func testReEnteringExistingSessionIsAllowedAtCap() {
        var m = MiniAppSessionModel()
        for slug in ["a", "b", "c", "d"] { XCTAssertTrue(m.enter(app(slug))) }
        // 已在会话表里的（不是新开）不受上限限制：重复打开应成功。
        XCTAssertTrue(m.enter(app("a")))
        XCTAssertEqual(m.openCount, 4)
        XCTAssertEqual(m.activeKey, key("a"))
    }

    // MARK: 展开 / 收起 / 切换状态机

    func testEnterKeepsAtMostOneExpandedAndActivePointsAtIt() {
        var m = MiniAppSessionModel()
        XCTAssertEqual(m.mode, .closed)

        XCTAssertTrue(m.enter(app("a")))
        XCTAssertEqual(m.mode, .full)
        XCTAssertEqual(m.activeKey, key("a"))
        XCTAssertEqual(m.collapsedCount, 0)

        XCTAssertTrue(m.enter(app("b")))
        XCTAssertEqual(m.activeKey, key("b"))
        XCTAssertTrue(m.find(key("a"))!.collapsed)
        XCTAssertFalse(m.find(key("b"))!.collapsed)
        XCTAssertEqual(m.collapsedCount, 1)

        // 收起占屏那个 → 没有展开的窗，全在球里。
        m.collapse(key("b"))
        XCTAssertNil(m.activeKey)
        XCTAssertEqual(m.collapsedCount, 2)
        XCTAssertEqual(m.mode, .float)

        // 点小球里的 a：a 占屏、b 继续收起。
        m.activate(key("a"))
        XCTAssertEqual(m.activeKey, key("a"))
        XCTAssertFalse(m.find(key("a"))!.collapsed)
        XCTAssertTrue(m.find(key("b"))!.collapsed)

        // 回到整页：不收起。
        m.expandToFull(key("a"))
        XCTAssertEqual(m.mode, .full)
        XCTAssertFalse(m.find(key("a"))!.collapsed)
    }

    func testCloseOnlyRemovesTargetAndRecomputesMode() {
        var m = MiniAppSessionModel()
        _ = m.enter(app("a"))
        _ = m.enter(app("b"))
        m.close(key("a"))
        XCTAssertNil(m.find(key("a")))
        XCTAssertNotNil(m.find(key("b")))
        XCTAssertEqual(m.openCount, 1)
        XCTAssertEqual(m.mode, .float)

        m.close(key("b"))
        XCTAssertEqual(m.openCount, 0)
        XCTAssertEqual(m.mode, .closed)
        XCTAssertNil(m.activeKey)
    }

    func testCloseAllClearsEverything() {
        var m = MiniAppSessionModel()
        _ = m.enter(app("a"))
        _ = m.enter(app("b"))
        m.closeAll()
        XCTAssertEqual(m.openCount, 0)
        XCTAssertEqual(m.mode, .closed)
        XCTAssertNil(m.activeKey)
        XCTAssertEqual(m.ballX, -1)
    }

    // MARK: 三态渲染（renderPlan：视图与探针共用）

    func testEnterRendersFullPageWithBarAndTitle() {
        var m = MiniAppSessionModel()
        XCTAssertTrue(m.enter(app("a", title: "甲")))
        let p = m.renderPlan()
        XCTAssertEqual(p.mode, .full)
        XCTAssertTrue(p.page, "打开 = 整页容器存在")
        XCTAssertTrue(p.bar, "整页且未请求全屏 → 顶栏可见")
        XCTAssertFalse(p.floatWindow, "不能同时又画浮窗（同一个 WebView 两个容器）")
        XCTAssertEqual(p.title, "甲")
        XCTAssertFalse(p.ball, "只有一个会话、没收起 → 不画小球")
    }

    func testShrinkToFloatRendersFloatWindowAndNoPage() {
        var m = MiniAppSessionModel()
        _ = m.enter(app("a"))
        m.shrinkToFloat()
        let p = m.renderPlan()
        XCTAssertEqual(p.mode, .float)
        XCTAssertFalse(p.page)
        XCTAssertTrue(p.floatWindow)
        XCTAssertFalse(p.ball)
    }

    func testExpandReturnsToFullPage() {
        var m = MiniAppSessionModel()
        _ = m.enter(app("a"))
        m.shrinkToFloat()
        XCTAssertTrue(m.renderPlan().floatWindow)
        // 「回到整页」按钮：真把状态切回 full，渲染随之变整页（今天它只改状态、界面不动）。
        m.expandToFull(key("a"))
        let p = m.renderPlan()
        XCTAssertEqual(p.mode, .full)
        XCTAssertTrue(p.page)
        XCTAssertTrue(p.bar)
        XCTAssertFalse(p.floatWindow)
    }

    func testSecondSessionRendersFullPageAndCollapsesFirstIntoBall() {
        var m = MiniAppSessionModel()
        _ = m.enter(app("a"))
        _ = m.enter(app("b", title: "乙"))
        let p = m.renderPlan()
        XCTAssertEqual(m.activeKey, key("b"))
        XCTAssertEqual(p.mode, .full)
        XCTAssertTrue(p.page)
        XCTAssertEqual(p.title, "乙")
        XCTAssertEqual(p.collapsed, 1)
        XCTAssertTrue(p.ball, "非 active 会话要有可见入口（小球）")
    }

    func testRevealCollapsedSessionInFullModeStaysFullPage() {
        var m = MiniAppSessionModel()
        _ = m.enter(app("a", title: "甲"))
        _ = m.enter(app("b"))
        // 整页模式下点小球切回 A：仍是整页，标题变回 A（不许降级成浮窗）。
        m.reveal(key("a"))
        let p = m.renderPlan()
        XCTAssertEqual(p.mode, .full)
        XCTAssertTrue(p.page)
        XCTAssertEqual(p.title, "甲")
        XCTAssertEqual(m.activeKey, key("a"))
        XCTAssertEqual(p.collapsed, 1)
        XCTAssertTrue(p.ball)
    }

    func testRevealCollapsedSessionInFloatModeOpensFloatWindow() {
        var m = MiniAppSessionModel()
        _ = m.enter(app("a"))
        _ = m.enter(app("b"))
        m.shrinkToFloat(key("b"))
        m.reveal(key("a"))
        let p = m.renderPlan()
        XCTAssertEqual(p.mode, .float)
        XCTAssertTrue(p.floatWindow)
        XCTAssertEqual(p.title, "a")
    }

    func testFullscreenHidesBarButKeepsPage() {
        var m = MiniAppSessionModel()
        _ = m.enter(app("a"))
        m.setFullscreen(key("a"), true)
        let full = m.renderPlan()
        XCTAssertTrue(full.page)
        XCTAssertFalse(full.bar, "全屏 = 顶栏收起、内容铺满")
        // 取消全屏：顶栏回来。
        m.setFullscreen(key("a"), false)
        XCTAssertTrue(m.renderPlan().bar)
    }

    func testFullscreenStateSurvivesShrinkAndExpand() {
        var m = MiniAppSessionModel()
        _ = m.enter(app("a"))
        m.setFullscreen(key("a"), true)
        // 缩浮窗再还原：状态记在会话上，旧闭包写的那份不会丢。
        m.shrinkToFloat(key("a"))
        m.expandToFull(key("a"))
        XCTAssertTrue(m.find(key("a"))!.fullscreen)
        XCTAssertFalse(m.renderPlan().bar)
    }

    // MARK: (node, slug) 定位

    func testSessionsAreKeyedByNodeAndSlugNotSlugAlone() {
        var m = MiniAppSessionModel()
        // 同一个 slug 在两个节点上：必须是两个独立会话。
        XCTAssertTrue(m.enter(app("shared", node: "m1")))
        XCTAssertTrue(m.enter(app("shared", node: "m4")))
        XCTAssertEqual(m.openCount, 2)
        XCTAssertNotEqual(m.sessions[0].key, m.sessions[1].key)

        // 关掉 m1 那份，m4 那份还在。
        m.close(MiniAppSessionKey(node: "m1", slug: "shared"))
        XCTAssertEqual(m.openCount, 1)
        XCTAssertNotNil(m.find(MiniAppSessionKey(node: "m4", slug: "shared")))
        XCTAssertNil(m.find(MiniAppSessionKey(node: "m1", slug: "shared")))
    }

    func testSessionKeyMatchesLayoutKeyFormat() {
        XCTAssertEqual(MiniAppSessionKey(app: app("x", node: "n1")).id,
                       MiniAppLayout.key(of: app("x", node: "n1")))
    }

    // MARK: 小球 / 扇形

    func testBadgeShowsOpenCountOnlyAboveOne() {
        var m = MiniAppSessionModel()
        _ = m.enter(app("a"))
        m.collapse(key("a"))
        XCTAssertNil(m.ballBadge)                  // 一个会话不挂数字
        _ = m.enter(app("b"))
        XCTAssertEqual(m.ballBadge, 2)             // 打开 2 个 → 角标 2
        XCTAssertTrue(m.ballVisible)
    }

    func testFanPositionsAreSymmetricAndEquidistant() {
        var m = MiniAppSessionModel()
        _ = m.enter(app("a"))
        _ = m.enter(app("b"))
        let centerX = 200.0, centerY = 300.0, radius = 76.0
        let points = m.fanPositions(centerX: centerX, centerY: centerY, radius: radius)
        XCTAssertEqual(points.count, 2)
        // 左右对称：两个子球的 x 关于球心对称。
        XCTAssertEqual(points[0].x + points[1].x, centerX * 2, accuracy: 0.0001)
        // 等半径：都在同一个圆上，且在球心上方。
        for p in points {
            let dx = p.x - centerX, dy = p.y - centerY
            XCTAssertEqual((dx * dx + dy * dy).squareRoot(), radius, accuracy: 0.0001)
            XCTAssertLessThan(p.y, centerY)
        }
    }

    func testSingleSessionFanHasNoHorizontalSpread() {
        var m = MiniAppSessionModel()
        _ = m.enter(app("a"))
        let points = m.fanPositions(centerX: 100, centerY: 100, radius: 76)
        XCTAssertEqual(points.count, 1)
        XCTAssertEqual(points[0].x, 100, accuracy: 0.0001)
    }

    func testFloatPositionPersistsAcrossCollapseAndReenter() {
        var m = MiniAppSessionModel()
        _ = m.enter(app("a"))
        m.setFloat(key("a"), x: 111, y: 222)
        m.collapse(key("a"))
        _ = m.enter(app("a"))
        XCTAssertEqual(m.find(key("a"))!.floatX, 111)
        XCTAssertEqual(m.find(key("a"))!.floatY, 222)
    }

    // MARK: 宿主层（@MainActor）

    // MARK: 加载状态（失败可见，M-428/M-431）

    func testLoadStateDerivesFromNavEvents() {
        let info = MiniAppLoadFailureInfo(kind: .certificate, host: "gw.d.example.com",
                                          url: "https://gw.d.example.com:50191/", detail: "证书被拒",
                                          status: nil)
        XCTAssertEqual(MiniAppLoadState(.started), .loading)
        XCTAssertEqual(MiniAppLoadState(.finished), .loaded)
        XCTAssertEqual(MiniAppLoadState(.failed(info)), .failed(info))
    }

    @MainActor
    func testHostOpenRejectsFifthAndReportsVisibleToast() {
        let host = MiniAppSessionHost.shared
        host.closeAll()
        for slug in ["a", "b", "c", "d"] { XCTAssertTrue(host.open(app(slug))) }
        XCTAssertFalse(host.open(app("e")))
        XCTAssertEqual(host.model.openCount, 4)
        XCTAssertNotNil(host.toast)
        host.closeAll()
    }
}
