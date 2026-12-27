import SwiftUI
import WebKit

/// macOS 小程序**多会话宿主**（我方设计选择（未获 owner 明示，见 #222）：与 Android 同形态 ——
/// 一个占屏会话 + 其余收成小球，不是多窗口平铺）。
///
/// 三层：`MiniAppSessionKey`（身份键，一律 `(node, slug)` 定位，不用 slug 单键）、
/// `MiniAppSessionModel`（纯逻辑状态机，不碰 WebKit，单测直接跑）、
/// `MiniAppSessionHost` + `MiniAppFloat` / `MiniAppFullPage`（界面层，宿主持每个会话的 `WKWebView`，
/// 收起/展开/整页↔浮窗只换容器、不重建，页面状态才不丢）。
///
/// 形态：`mode == .full` 画整页（`MiniAppFullPage`：顶栏 + 该会话自己的 `WKWebView`，
/// 页面请求全屏时顶栏收起）；`mode == .float` 画展开的浮窗（`floatWindow`）。
/// 两种形态都把小球的收起会话画在最上层，所以整页里也能切到别的会话。
///
/// 不变量（照抄 Android `MiniAppSession`，不自创）：任何时刻**最多一个会话不是收起的**
/// （= `activeKey` 占屏那个）；收起的合成**一只小球**（角标 >1 时显示）；点球扇形展开子球、
/// 点子球开窗并收扇、点空白收扇、长按出会话清单；**上限 4**，第 5 个拒绝且已有会话一个不丢。

/// 会话身份键：`(node, slug)`。与 `MiniAppLayout.key(of:)` 同写法（`node/slug`）。
struct MiniAppSessionKey: Hashable, Codable, Comparable {
    let node: String
    let slug: String

    init(node: String, slug: String) {
        self.node = node
        self.slug = slug
    }

    init(app: MiniApp) {
        self.init(node: app.node, slug: app.slug)
    }

    var id: String { "\(node)/\(slug)" }

    static func < (lhs: Self, rhs: Self) -> Bool { lhs.id < rhs.id }
}

/// 多会话浮窗的纯逻辑状态机（无 WebKit 依赖，单测可回归）。
struct MiniAppSessionModel: Equatable {
    /// 形态：Closed（无会话）/ Full（有会话占屏，走整页）/ Float（浮窗/小球）。
    enum Mode: Equatable { case closed, full, float }

    /// 同时活着的会话上限。与 Android `MiniAppSession.MAX_ENTRIES` 同值：每个会话一个
    /// WebView（远程桌面那类还在持续解码），无限堆会直接 OOM。
    static let maxEntries = 4

    struct Session: Equatable, Identifiable {
        var key: MiniAppSessionKey
        var title: String
        var icon: String
        /// 收成小球上的子球（不占画面）。任何时刻最多一个为 false。
        var collapsed: Bool
        /// 页面通过桥请求的全屏（`window.hermeslink.ui({ fullscreen })`）。
        /// **记在会话上**而不是视图的 `@State`：缩浮窗再还原会把容器重挂一遍，视图本地状态
        /// 会丢，而页面那个"全屏/取消全屏"按钮不会重发（它以为已经到位）—— mac 与 Android
        /// `MiniAppSession.Entry.fullscreen` 同一个理由。整页模式下 = 顶栏收起、内容铺满。
        var fullscreen: Bool
        /// 浮窗左上角（屏幕坐标）。-1 = 还没摆过，渲染时落到默认角。
        var floatX: Double
        var floatY: Double

        var id: String { key.id }

        /// 子球上的字形：图标本身是 1–2 个字符时直接用，否则退到标题首字。
        /// 返回空串时由视图改用 SF Symbol（不允许用字符当图标 —— mac 门禁 G4）。
        var glyph: String {
            let icon = self.icon.trimmingCharacters(in: .whitespacesAndNewlines)
            if !icon.isEmpty && !icon.hasPrefix("http") && icon.count <= 2 { return icon }
            return String(title.trimmingCharacters(in: .whitespacesAndNewlines).prefix(1))
        }
    }

    /// 所有活着的会话，按打开顺序（与 Android `entries` 同序）。
    private(set) var sessions: [Session] = []
    /// 当前占屏的会话。nil = 全都收在小球里（或没有会话）。
    private(set) var activeKey: MiniAppSessionKey?
    private(set) var mode: Mode = .closed
    /// 小球扇形展开态：点球开、点空白/点子球关。
    private(set) var fanOpen = false
    /// 小球位置（屏幕坐标）。-1 = 还没摆过。
    var ballX: Double = -1
    var ballY: Double = -1

    var openCount: Int { sessions.count }
    var collapsedCount: Int { sessions.filter(\.collapsed).count }
    var active: Session? { find(activeKey) }
    /// 小球角标：已开会话数，>1 才显示（只有一个会话时不需要数字）。
    var ballBadge: Int? { openCount > 1 ? openCount : nil }
    /// 有收起的会话才画小球。
    var ballVisible: Bool { collapsedCount > 0 }

    /// 当前该画什么。视图与探针**共用同一份判断** —— 探针的 `render:` 读数就是它，
    /// 不是另写一份"看起来一样"的推断（否则门禁测的是探针自己）。
    func renderPlan() -> MiniAppRenderPlan {
        let active = self.active
        let page = mode == .full && active != nil
        return MiniAppRenderPlan(
            mode: mode,
            page: page,
            bar: page && !(active?.fullscreen ?? false),
            floatWindow: mode == .float && active != nil,
            ball: ballVisible,
            collapsed: collapsedCount,
            title: active?.title ?? ""
        )
    }

    func find(_ key: MiniAppSessionKey?) -> Session? {
        guard let key else { return nil }
        return sessions.first { $0.key == key }
    }

    func index(of key: MiniAppSessionKey) -> Int? {
        sessions.firstIndex { $0.key == key }
    }

    /// 登记（必要时创建）一个会话并让它占屏。
    /// **到上限返回 false 且不改动任何已有会话**（拒绝新开，而不是丢弃旧的）。
    mutating func enter(_ app: MiniApp) -> Bool {
        let key = MiniAppSessionKey(app: app)
        if index(of: key) == nil && sessions.count >= Self.maxEntries {
            return false
        }
        if let i = index(of: key) {
            sessions[i].title = app.title
            sessions[i].icon = app.icon
        } else {
            sessions.append(Session(key: key, title: app.title, icon: app.icon,
                                    collapsed: false, fullscreen: false, floatX: -1, floatY: -1))
        }
        // 不变式：任何时刻最多一个会话不是收起的。
        sessions.indices.forEach { sessions[$0].collapsed = sessions[$0].key != key }
        activeKey = key
        fanOpen = false
        mode = .full
        return true
    }

    /// 收到浮窗（占屏的那个展开、其余收进小球）。
    mutating func shrinkToFloat(_ key: MiniAppSessionKey? = nil) {
        let target = key ?? activeKey
        guard let target, let i = index(of: target) else { return }
        sessions.indices.forEach { sessions[$0].collapsed = sessions[$0].key != sessions[i].key }
        activeKey = sessions[i].key
        fanOpen = false
        mode = .float
    }

    /// 把占屏的那个收进小球（小球列接管，没有展开的窗）。
    mutating func collapse(_ key: MiniAppSessionKey? = nil) {
        let target = key ?? activeKey
        guard let target, let i = index(of: target) else { return }
        sessions[i].collapsed = true
        if activeKey == target { activeKey = nil }
        fanOpen = false
        mode = .float
    }

    /// 点小球列/子球里的某一项：它变成占屏那个，原来占屏的自动收回。开窗即收扇。
    mutating func activate(_ key: MiniAppSessionKey) {
        guard let i = index(of: key) else { return }
        sessions.indices.forEach { sessions[$0].collapsed = sessions[$0].key != key }
        activeKey = sessions[i].key
        fanOpen = false
        mode = .float
    }

    /// 回到整页（该会话不再收起）。
    mutating func expandToFull(_ key: MiniAppSessionKey? = nil) {
        let target = key ?? activeKey
        guard let target, let i = index(of: target) else { return }
        // 不变式：任何时刻最多一个会话不是收起的（与 `enter` / `shrinkToFloat` 同款）。
        sessions.indices.forEach { sessions[$0].collapsed = sessions[$0].key != sessions[i].key }
        activeKey = sessions[i].key
        fanOpen = false
        mode = .full
    }

    /// 页面请求全屏/取消全屏。写在**会话**上，所以桥即使拿着上一次挂载的闭包，
    /// 写进去的也是同一个对象（缩浮窗再还原不会丢）。
    mutating func setFullscreen(_ key: MiniAppSessionKey, _ value: Bool) {
        guard let i = index(of: key) else { return }
        sessions[i].fullscreen = value
    }

    /// 点收起会话的可见入口（小球 / 扇形子球）：把它变成占屏那个，原占屏的自动收起。
    /// **保持当前形态**：整页模式下换成整页那个，浮窗模式下换展开的浮窗那个。
    /// 与 Android 的差别：mac 没有小程序路由，"整页"就是占屏那个，所以此处的切换
    /// 不应把整页降级成浮窗（否则点小球永远回不到整页）。
    mutating func reveal(_ key: MiniAppSessionKey) {
        if mode == .full { expandToFull(key) } else { activate(key) }
    }

    mutating func setFloat(_ key: MiniAppSessionKey, x: Double, y: Double) {
        guard let i = index(of: key) else { return }
        sessions[i].floatX = x
        sessions[i].floatY = y
    }

    /// 关掉一个会话（默认占屏那个）。其它会话不受影响。
    mutating func close(_ key: MiniAppSessionKey? = nil) {
        let target = key ?? activeKey
        guard let target, let i = index(of: target) else { return }
        let removed = sessions.remove(at: i)
        if activeKey == removed.key { activeKey = nil }
        fanOpen = false
        mode = sessions.isEmpty ? .closed : .float
    }

    /// 全部关掉（登出、节点切换这类"会话全废"的场景）。
    mutating func closeAll() {
        sessions.removeAll()
        activeKey = nil
        fanOpen = false
        mode = .closed
        ballX = -1
        ballY = -1
    }

    mutating func toggleFan() {
        guard !sessions.isEmpty else { fanOpen = false; return }
        fanOpen.toggle()
    }

    mutating func closeFan() { fanOpen = false }

    /// 以球心为中心、**上方扇形**展开子球的位置（屏幕坐标）。子球左右对称、角度等分；
    /// 两个会话张角 44°（与 Android `MiniAppPet` 同值），随数量变宽、上限 140°。
    func fanPositions(centerX: Double, centerY: Double, radius: Double = 76)
        -> [(session: Session, x: Double, y: Double)] {
        let n = sessions.count
        guard n > 0 else { return [] }
        let span = n <= 1 ? 0.0 : min(140.0, 44.0 + Double(n - 2) * 32.0)
        let start = -span / 2
        let step = n <= 1 ? 0.0 : span / Double(n - 1)
        return sessions.enumerated().map { index, session in
            let radians = (start + step * Double(index)) * .pi / 180
            return (session, centerX + radius * sin(radians), centerY - radius * cos(radians))
        }
    }
}

/// 当前该画什么（形态 + 整页/浮窗/小球/顶栏 + 标题）。**纯逻辑**，`renderPlan()` 产出，
/// 视图与 `--miniapp-sessions-probe` 都读它 —— 探针的 `render:` 读数与实际渲染走同一条判断。
struct MiniAppRenderPlan: Equatable {
    var mode: MiniAppSessionModel.Mode
    /// 画整页宿主（`mode == .full` 且有占屏会话）。
    var page: Bool
    /// 整页顶栏可见（整页且页面没请求全屏）。
    var bar: Bool
    /// 画展开的浮窗（`mode == .float` 且有占屏会话）。
    var floatWindow: Bool
    /// 画小球（有收起的会话）。
    var ball: Bool
    var collapsed: Int
    /// 占屏会话的标题（顶栏文字）。
    var title: String
}

/// 会话宿主：持模型 + 每个会话的 `WKWebView`。
///
/// 为什么 WebView 由宿主持有：收起/展开只是把它从视图树里摘下来再挂回去；重建实例就是
/// 重新加载页面，远程桌面这种长连接会话当场就断了。所以实例不属于任何一屏。
@MainActor
final class MiniAppSessionHost: ObservableObject {
    static let shared = MiniAppSessionHost()

    @Published private(set) var model = MiniAppSessionModel()
    /// 宿主自己产生的提示（上限拒绝、页面 toast），由浮窗层显示。
    @Published var toast: String?
    /// 每个会话的加载状态（失败可见，M-428/M-431）：浮窗/整页据此画「失败 + 重试」。
    @Published private(set) var loadStates: [MiniAppSessionKey: MiniAppLoadState] = [:]

    private var webViews: [MiniAppSessionKey: WKWebView] = [:]
    private var apps: [MiniAppSessionKey: MiniApp] = [:]
    private weak var api: GatewayAPI?

    private init() {}

    func configure(api: GatewayAPI?) { self.api = api }

    /// 打开一个会话；到上限返回 false（不丢弃已有会话），并把可见反馈写进 `toast`。
    @discardableResult
    func open(_ app: MiniApp) -> Bool {
        guard model.enter(app) else {
            toast = "最多同时打开 \(MiniAppSessionModel.maxEntries) 个小程序，先关掉一个再开"
            return false
        }
        let key = MiniAppSessionKey(app: app)
        apps[key] = app
        if webViews[key] == nil {
            let bridge = MiniAppWeb.Bridge(
                slug: app.slug, node: app.node, api: api, loadURL: app.webViewURL,
                onToast: { [weak self] text in self?.toast = text },
                onLoad: { [weak self] event in
                    guard let self else { return }
                    self.loadStates[key] = MiniAppLoadState(event)
                })
            let web = MiniAppWeb.makeWebView(bridge: bridge)
            // 页面请求全屏：旁路到会话状态（`MiniAppWeb.swift` 在租约边界外，不动它）。
            MiniAppUiBridge.attach(to: web) { [weak self] fullscreen in
                self?.model.setFullscreen(key, fullscreen)
            }
            // 只走直连腿：browserURL（CF 隧道域名）的证书不在 pin 集合里（M-431）。
            load(into: web, address: app.webViewURL, key: key)
            webViews[key] = web
        }
        return true
    }

    func webView(for key: MiniAppSessionKey) -> WKWebView? { webViews[key] }
    func app(for key: MiniAppSessionKey) -> MiniApp? { apps[key] }
    func loadState(for key: MiniAppSessionKey) -> MiniAppLoadState? { loadStates[key] }

    /// 失败面里的「重试」：重新加载同一会话的直连腿（不新建 WebView、不动其它会话）。
    func reload(_ key: MiniAppSessionKey) {
        guard let app = apps[key], let web = webViews[key] else { return }
        load(into: web, address: app.webViewURL, key: key)
    }

    /// 加载一个会话的地址：先记 `.loading`，解析不出来就当场转成**可见的失败**
    /// （带原因 + 重试），绝不让状态停在 `.loading` 后无声空白（M-428）。
    private func load(into web: WKWebView, address: String, key: MiniAppSessionKey) {
        loadStates[key] = .loading
        switch MiniAppAddress.resolve(address) {
        case .loadable(let url): web.load(URLRequest(url: url))
        case .unusable(let info): loadStates[key] = .failed(info)
        }
    }

    func close(_ key: MiniAppSessionKey) {
        webViews[key] = nil
        apps[key] = nil
        loadStates[key] = nil
        model.close(key)
    }

    func closeAll() {
        webViews.removeAll()
        apps.removeAll()
        loadStates.removeAll()
        model.closeAll()
    }

    func collapse(_ key: MiniAppSessionKey) { model.collapse(key) }
    func activate(_ key: MiniAppSessionKey) { model.activate(key) }
    /// 点小球/子球：保持当前形态切换占屏会话（整页模式下换整页那个）。
    func reveal(_ key: MiniAppSessionKey) { model.reveal(key) }
    func shrinkToFloat(_ key: MiniAppSessionKey) { model.shrinkToFloat(key) }
    func expand(_ key: MiniAppSessionKey) { model.expandToFull(key) }
    func setFullscreen(_ key: MiniAppSessionKey, _ value: Bool) { model.setFullscreen(key, value) }
    func setFloat(_ key: MiniAppSessionKey, x: Double, y: Double) { model.setFloat(key, x: x, y: y) }
    func setBall(x: Double, y: Double) { model.ballX = x; model.ballY = y }
    func toggleFan() { model.toggleFan() }
    func closeFan() { model.closeFan() }
}

/// 把一个已存在的 `WKWebView` 挂进 SwiftUI 视图树（不新建 —— 收起/展开复用同一个实例）。
struct MiniAppWebHost: NSViewRepresentable {
    let web: WKWebView

    func makeNSView(context: Context) -> WKWebView {
        // 收起时的旧父容器可能还挂着这个实例；一个 View 两个 parent 会抛异常。
        web.removeFromSuperview()
        return web
    }

    func updateNSView(_ nsView: WKWebView, context: Context) {}
}

/// 浮窗层：盖在整棵界面之上（导航栏之外），所以缩成浮窗后仍能去聊天回消息。
struct MiniAppFloat: View {
    @ObservedObject var host: MiniAppSessionHost
    @Environment(\.colorScheme) private var scheme
    @State private var dragStart: CGPoint?

    static let ballDiameter: CGFloat = 48
    static let subBallDiameter: CGFloat = 40
    static let windowMaxWidth: CGFloat = 420

    var body: some View {
        GeometryReader { geo in
            let plan = host.model.renderPlan()
            ZStack(alignment: .topLeading) {
                // 整页宿主在最底：小球/扇形/提示都盖在它上面，所以整页里也能切其它会话。
                if plan.page {
                    MiniAppFullPage(host: host)
                }
                if plan.floatWindow, let active = host.model.active {
                    floatWindow(active, in: geo.size)
                }
                if host.model.fanOpen {
                    // 点空白收扇：整层透明接收点击，排在最底（子球/窗/球都在它上面）。
                    Color.clear
                        .contentShape(Rectangle())
                        .onTapGesture { host.closeFan() }
                    ForEach(fanItems(in: geo.size), id: \.session.id) { item in
                        subBall(item.session, x: item.x, y: item.y)
                    }
                }
                if plan.ball {
                    ball(in: geo.size)
                }
                if let toast = host.toast {
                    Text(toast)
                        .font(.system(size: Ux.labelSp))
                        .padding(.horizontal, Ux.spaceSm)
                        .padding(.vertical, Ux.spaceXs)
                        .background(.thinMaterial)
                        .clipShape(Capsule())
                        .frame(maxWidth: .infinity, alignment: .center)
                        .padding(.top, Ux.spaceLg)
                }
            }
        }
        .allowsHitTesting(host.model.openCount > 0 || host.toast != nil)
    }

    private func fanItems(in size: CGSize) -> [(session: MiniAppSessionModel.Session, x: Double, y: Double)] {
        let center = fanCenter(in: size)
        return host.model.fanPositions(centerX: center.x, centerY: center.y)
    }

    /// 小球左上角：用户拖过就用记住的位置，否则默认右下角。
    private func ballOrigin(in size: CGSize) -> CGPoint {
        let d = Self.ballDiameter
        let x = host.model.ballX < 0 ? size.width - d - Ux.spaceMd : host.model.ballX
        let y = host.model.ballY < 0 ? size.height - d - Ux.spaceMd : host.model.ballY
        return CGPoint(x: x, y: y)
    }

    private func fanCenter(in size: CGSize) -> CGPoint {
        let origin = ballOrigin(in: size)
        return CGPoint(x: origin.x + Self.ballDiameter / 2, y: origin.y + Self.ballDiameter / 2)
    }

    /// 小球本体 + 角标数字。
    private func ball(in size: CGSize) -> some View {
        let d = Self.ballDiameter
        let origin = ballOrigin(in: size)
        return ZStack(alignment: .topTrailing) {
            Circle()
                .fill(Ux.primary(scheme))
                .overlay(
                    Image(systemName: "pawprint.fill")
                        .font(.system(size: Ux.titleSp))
                        .foregroundStyle(Ux.onPrimary(scheme))
                )
                .overlay(Circle().stroke(Ux.outlineVariant(scheme), lineWidth: Ux.hairline * 2))
                .frame(width: d, height: d)
            if let badge = host.model.ballBadge {
                Text("\(badge)")
                    .font(.system(size: Ux.labelSp, weight: .bold))
                    .foregroundStyle(Ux.onPrimary(scheme))
                    .padding(.horizontal, Ux.space2xs)
                    .padding(.vertical, 1)
                    .background(Capsule().fill(Ux.danger(scheme)))
                    .overlay(Capsule().stroke(Ux.surface(scheme), lineWidth: Ux.hairline * 2))
                    .offset(x: Ux.space2xs, y: -Ux.space2xs)
            }
        }
        .frame(width: d, height: d)
        .contentShape(Circle())
        .position(x: origin.x + d / 2, y: origin.y + d / 2)
        .onTapGesture {
            // 只有一个会话时直接打开（与 Android 同）；多个则扇形展开。
            if host.model.collapsedCount == 1,
               let only = host.model.sessions.first(where: { $0.collapsed }) {
                host.reveal(only.key)
            } else {
                host.toggleFan()
            }
        }
        .contextMenu { sessionMenu }   // 长按（mac 用右键菜单）出会话清单
        .gesture(
            DragGesture()
                .onChanged { value in
                    if dragStart == nil { dragStart = origin }
                    let start = dragStart ?? origin
                    host.setBall(x: start.x + value.translation.width,
                                 y: start.y + value.translation.height)
                }
                .onEnded { _ in dragStart = nil }
        )
    }

    /// 长按球的会话清单：逐个关闭 + 全部关闭。
    @ViewBuilder private var sessionMenu: some View {
        ForEach(host.model.sessions) { session in
            Button("关闭 \(session.title)") { host.close(session.key) }
        }
        if host.model.openCount > 1 {
            Divider()
            Button("全部关闭") { host.closeAll() }
        }
    }

    /// 扇形的子球：点它把该会话换上来（`reveal` 内收扇、保持当前形态）。
    private func subBall(_ session: MiniAppSessionModel.Session, x: Double, y: Double) -> some View {
        let d = Self.subBallDiameter
        return ZStack {
            Circle().fill(.regularMaterial)
            Circle().stroke(Ux.primary(scheme), lineWidth: Ux.hairline * 2)
            if session.glyph.isEmpty {
                Image(systemName: "app").font(.system(size: Ux.bodySp))
            } else {
                Text(session.glyph).font(.system(size: Ux.titleSp))
            }
        }
        .frame(width: d, height: d)
        .contentShape(Circle())
        .position(x: x, y: y)
        .onTapGesture { host.reveal(session.key) }
        .help(session.title)
    }

    /// 展开的浮窗：标题栏可拖动（位置记忆），三颗按钮 = 收起 / 回整页 / 关闭；画面区给页面。
    private func floatWindow(_ session: MiniAppSessionModel.Session, in size: CGSize) -> some View {
        let w = min(Self.windowMaxWidth, size.width * 0.5)
        let h = w * 0.62
        let x = session.floatX < 0 ? size.width - w - Ux.spaceLg : session.floatX
        let y = session.floatY < 0 ? Ux.rowMin + Ux.spaceSm : session.floatY
        return VStack(spacing: 0) {
            HStack(spacing: Ux.spaceXs) {
                Text(session.title)
                    .font(.system(size: Ux.labelSp, weight: .medium))
                    .lineLimit(1)
                Spacer()
                Button { host.shrinkToFloat(session.key) } label: { Image(systemName: "chevron.down") }
                    .buttonStyle(.plain).help("收回浮窗")
                Button { host.expand(session.key) } label: { Image(systemName: "arrow.up.left.and.arrow.down.right") }
                    .buttonStyle(.plain).help("回到整页")
                Button { host.close(session.key) } label: { Image(systemName: "xmark") }
                    .buttonStyle(.plain).help("关闭")
            }
            .padding(.horizontal, Ux.spaceXs)
            .padding(.vertical, Ux.space2xs)
            .contentShape(Rectangle())
            .gesture(
                DragGesture()
                    .onChanged { value in
                        if dragStart == nil { dragStart = CGPoint(x: x, y: y) }
                        let start = dragStart ?? CGPoint(x: x, y: y)
                        host.setFloat(session.key,
                                      x: start.x + value.translation.width,
                                      y: start.y + value.translation.height)
                    }
                    .onEnded { _ in dragStart = nil }
            )
            Divider()
            if let web = host.webView(for: session.key) {
                MiniAppWebHost(web: web)
                    .overlay { failureOverlay(session) }
            } else {
                Color.clear
            }
        }
        .frame(width: w, height: h)
        .background(.regularMaterial)
        .clipShape(RoundedRectangle(cornerRadius: Ux.radiusCard, style: .continuous))
        .shadow(radius: Ux.spaceXs)
        .position(x: x + w / 2, y: y + h / 2)
    }

    /// 会话加载失败时盖在画面上的可见面（失败 + 自诊 + 重试）。
    @ViewBuilder
    private func failureOverlay(_ session: MiniAppSessionModel.Session) -> some View {
        if case .failed(let info) = host.loadState(for: session.key) {
            MiniAppLoadFailure(info: info,
                               isDirectLeg: host.app(for: session.key)?.isDirectLeg ?? true) {
                host.reload(session.key)
            }
        }
    }
}
