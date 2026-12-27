import AppKit
import WebKit

/// M-4 多会话浮窗的 m1 实测探针（只读 + 一个离屏 WKWebView，不发消息、不改配置）。
/// m1 没有屏幕录制权限，浮窗交互只能靠读数：上限 4、拒绝不丢、角标、扇形对称、收起/展开页面不丢。
@MainActor
enum MiniAppSessionsProbe {

    static func runAndExit() -> Never {
        pureModelReadings()
        renderPlanReadings()
        webViewPreservation()
        Log.out("sessions-probe ok")
        exit(0)
    }

    private static func app(_ slug: String, node: String = "n1") -> MiniApp {
        MiniApp(slug: slug, title: slug, url: "https://\(slug).example.com",
                node: node, icon: "", runtime: "web", publicUrl: "")
    }

    /// 纯逻辑状态机读数：打开 2 个 → 角标 2、扇形左右对称；点空白收扇；拖动位置保持；
    /// 开到第 5 个被拒绝且前 4 个仍在；`(node, slug)` 定位。
    @MainActor
    private static func pureModelReadings() {
        var m = MiniAppSessionModel()

        _ = m.enter(app("a"))
        _ = m.enter(app("b"))
        Log.out("open2: openCount=\(m.openCount) badge=\(m.ballBadge.map(String.init) ?? "nil") collapsed=\(m.collapsedCount) active=\(m.active?.key.id ?? "nil")")

        let centerX = 640.0, centerY = 480.0, radius = 76.0
        let fan = m.fanPositions(centerX: centerX, centerY: centerY, radius: radius)
        let symmetric = abs((fan[0].x + fan[1].x) - centerX * 2) < 0.0001
        Log.out("fan: n=\(fan.count) p0=(\(fmt(fan[0].x)),\(fmt(fan[0].y))) p1=(\(fmt(fan[1].x)),\(fmt(fan[1].y))) symmetric=\(symmetric) radius=\(radius)")

        m.toggleFan()
        let fanOpen = m.fanOpen
        m.closeFan()
        Log.out("fan: open=\(fanOpen) blank-tap-closes=\(m.fanOpen == false)")

        m.setFloat(MiniAppSessionKey(node: "n1", slug: "a"), x: 111, y: 222)
        m.collapse(MiniAppSessionKey(node: "n1", slug: "a"))
        _ = m.enter(app("a"))
        let pos = m.find(MiniAppSessionKey(node: "n1", slug: "a"))
        Log.out("drag: a=(\(fmt(pos?.floatX ?? -1)),\(fmt(pos?.floatY ?? -1))) kept=\(pos?.floatX == 111 && pos?.floatY == 222)")

        // 已开 a、b；再开 c、d 到上限；第 5 个 e 应被拒。
        _ = m.enter(app("c"))
        _ = m.enter(app("d"))
        let before = m.openCount
        let accepted = m.enter(app("e"))
        Log.out("cap: before=\(before) enter-e=\(accepted) after=\(m.openCount) keys=[\(m.sessions.map(\.key.id).joined(separator: ","))]")

        // (node, slug) 定位：同 slug 两节点是两个会话。
        var k = MiniAppSessionModel()
        _ = k.enter(app("shared", node: "m1"))
        _ = k.enter(app("shared", node: "m4"))
        let both = k.openCount
        k.close(MiniAppSessionKey(node: "m1", slug: "shared"))
        Log.out("identity: same-slug-two-nodes openCount=\(both) afterClose-n1=\(k.openCount) remaining=\(k.sessions.map(\.key.id).joined(separator: ","))")
    }

    /// 三态渲染读数：视图与探针共用 `renderPlan()`，所以这里断言的就是界面据以落笔的那份判断。
    /// 覆盖四件事：打开 → 整页；收起 → 浮窗；再开一个 → 后者整页、前者进小球可点；切回 → 整页且标题正确。
    /// 每态打三行 `render:`，让 `mode=full page=yes bar=yes title=<名>` /
    /// `mode=float ... float=yes` / `mode=full ... collapsed=1 ball=yes` 都能被机器判读。
    @MainActor
    private static func renderPlanReadings() {
        var m = MiniAppSessionModel()

        _ = m.enter(app("a"))
        dump("打开 A", m.renderPlan())

        m.shrinkToFloat()
        dump("收起为浮窗", m.renderPlan())

        _ = m.enter(app("b"))
        dump("再开 B（A 收进小球）", m.renderPlan())

        m.reveal(MiniAppSessionKey(node: "n1", slug: "a"))
        dump("点小球切回 A", m.renderPlan())

        m.setFullscreen(MiniAppSessionKey(node: "n1", slug: "a"), true)
        dump("A 请求全屏（顶栏收起）", m.renderPlan())
    }

    private static func dump(_ label: String, _ p: MiniAppRenderPlan) {
        Log.out("scenario: \(label)")
        Log.out("render: mode=\(p.mode) page=\(yn(p.page)) bar=\(yn(p.bar)) title=\(p.title)")
        Log.out("render: mode=\(p.mode) collapsed=\(p.collapsed) ball=\(yn(p.ball))")
        Log.out("render: mode=\(p.mode) float=\(yn(p.floatWindow))")
    }

    private static func yn(_ value: Bool) -> String { value ? "yes" : "no" }

    /// 收起/展开不重建 WebView → 页面文档状态不丢：加载一页后打一个只存在于当前文档的标记，
    /// 把视图摘下来（收起）再挂回去（展开），标记仍在；`location.reload()` 后标记应消失（对照）。
    @MainActor
    private static func webViewPreservation() {
        let app = NSApplication.shared
        app.setActivationPolicy(.accessory)

        let window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 480, height: 640),
                              styleMask: [.borderless], backing: .buffered, defer: false)
        window.alphaValue = 0.01
        window.level = .init(rawValue: -1)
        let web = MiniAppWeb.makeWebView(bridge: MiniAppWeb.Bridge(slug: "probe", node: "probe", api: nil))
        window.contentView = web
        window.orderFrontRegardless()
        web.loadHTMLString("<html><body>sessions probe</body></html>", baseURL: nil)
        waitReady(web)

        _ = evalString(web, "window.__mark = 'kept42'; window.__mark")
        let before = evalString(web, "String(window.__mark)")
        web.removeFromSuperview()          // 收起：只从视图树摘下，不销毁实例
        spin(0.3)
        window.contentView = web           // 展开：挂回同一个实例
        spin(0.3)
        let after = evalString(web, "String(window.__mark)")
        let preserved = (before == "kept42") && (after == "kept42")

        // 对照：真重载会丢掉只存在于当前文档的标记 —— 证明上面的读数确实能区分"保活"和"重载"。
        _ = evalString(web, "location.reload(); 'reloaded'")
        spin(0.8)
        waitReady(web)
        let afterReload = evalString(web, "String(window.__mark)")

        Log.out("webview: mark before=\(before) afterReattach=\(after) preserved=\(preserved) afterReload=\(afterReload)")
        window.orderOut(nil)
    }

    // MARK: 小工具（与 MiniAppProbe 同套：跑 RunLoop 等 JS 回包）

    private static func fmt(_ d: Double) -> String {
        String(format: "%.1f", d)
    }

    private static func spin(_ seconds: Double) {
        RunLoop.main.run(until: Date().addingTimeInterval(seconds))
    }

    private static func evalString(_ web: WKWebView, _ js: String) -> String {
        var out = "?"
        var done = false
        web.evaluateJavaScript(js) { value, error in
            out = (value as? String) ?? "err:\(error?.localizedDescription ?? "?")"
            done = true
        }
        let spinDeadline = Date().addingTimeInterval(5)
        while !done && Date() < spinDeadline { spin(0.05) }
        return out
    }

    private static func waitReady(_ web: WKWebView) {
        let deadline = Date().addingTimeInterval(10)
        while Date() < deadline {
            if evalString(web, "document.readyState") == "complete" { return }
            spin(0.1)
        }
    }
}
