import SwiftUI

/// 主窗口：侧栏（会话 / 小应用）+ 内容区（聊天 / 设置）。
/// 用 NavigationSplitView：这是 macOS 上"应该有"的样子，也是换 Swift 的意义之一。
struct ContentView: View {
    @EnvironmentObject private var state: AppState
    /// M-387：宽屏下决策面板是否展开成常驻第三栏。放在布局层（所有权在这里），
    /// 由标题栏按钮经 `ChatView` 的绑定开合；更窄时面板退回浮层，本状态不参与。
    @State private var decisionPanelOpen = false
    /// 当前驱动面板开合的会话（node/profile 身份）；换个会话要重新套 A-419 的默认。
    @State private var decisionContact: String? = nil

    var body: some View {
        // 唯一的宽度决策入口：窗口宽度 → layoutFor → 列表栏宽 / 正文上限。
        // GeometryReader 包住内容而不是在启动时读一次，所以拖窗口边缘会持续重算。
        GeometryReader { proxy in
            let plan = AdaptiveLayout.layoutFor(
                widthDp: Int(proxy.size.width.rounded(.down))
            )
            windowContent(plan: plan)
        }
        // 多会话浮窗：盖在整棵界面之上（导航栏之外），缩成浮窗后仍能去聊天回消息。
        .overlay { MiniAppFloat(host: MiniAppSessionHost.shared) }
        // PIN 锁：盖住整个窗口（含侧栏），解锁前任何操作都到不了下面。
        .overlay {
            if state.locked { PinLockView().environmentObject(state) }
        }
        // 调试 HUD：默认关；开着时主窗口右上角显示可复制的 raw 快照。
        .overlay(alignment: .topTrailing) {
            if state.debugHudEnabled && !state.locked {
                DebugHudPanel().environmentObject(state).padding(Ux.spaceSm)
            }
        }
        .onReceive(NotificationCenter.default.publisher(for: NSApplication.didResignActiveNotification)) { _ in
            state.noteResignActive()
        }
        .onReceive(NotificationCenter.default.publisher(for: NSApplication.didBecomeActiveNotification)) { _ in
            state.noteBecomeActive()
        }
        .onAppear { state.applyColdStartLock() }
        // 注意：**不要**在这里加 `.clipShape`。试过一次（想按窗口圆角裁内容），代价是整个
        // 标题栏变成一条不透明的浅色带盖在侧栏上方 —— 导航栏顶部与第一个图标都被它压住，
        // 看起来像"整个界面被挡住了"。窗口自己的圆角由系统裁，内容层保持不裁。
        .onChange(of: state.tab) { _, now in
            // 非对话页会拆掉会话列表，selection 被清空；回来时把上一次的会话放回去。
            if now == .chats { state.restoreChatSelection() }
        }
        .sheet(isPresented: $state.showSearch) { SearchSheet().environmentObject(state) }
        .toolbar {
            ToolbarItemGroup {
                Button { state.showSearch = true } label: { Image(systemName: "magnifyingglass") }
                    .help(L10n.t("搜索"))
                    .keyboardShortcut("f")
                // 这里原来还有一个「刷新」按钮（重拉会话列表）。删掉的原因：
                // 推送帧 + 断线重连已经会刷新，Android 侧一个刷新按钮都没有；
                // 需要手动重拉时走菜单「会话 → 刷新」。
            }
        }
    }
}

/// macOS 窗口自己的尺寸见 `MacMetrics.swift` 的 `WindowMetrics`：那边不参与视图文件扫描，
/// 但同样是显式命名常量，不是裸数字。
extension ContentView {
    /// 导航栏宽度 = Android `NavigationRail` 的 Material 默认 80dp。
    /// 构成仍是两个 token：图标触摸目标 `Ux.rowMin`(64) + 一个 `Ux.spaceMd`(16)。
    /// 之前用 `spaceLg`(24) 得到 88，比 Android 宽 8pt，同宽窗口下列表+正文各少 8pt（M-2e 实测）。
    static let railWidth: CGFloat = Ux.rowMin + Ux.spaceMd

    /// 最左栏：主菜单。
    private var navRail: some View {
        // 只放图标：宽度取设计 token `Ux.rowMin`（64，Kotlin `ROW_MIN`）—— 一个图标的触摸目标
        // 就是这个尺寸。文字进 tooltip / 辅助功能标签；以前 170pt 的"图标+文字"占掉一整列，
        // 而 Android 那边导航是抽屉、根本不占常驻宽度（owner: "不用这么宽，浪费屏幕"）。
        List(selection: Binding(get: { state.tab }, set: { state.tab = $0 ?? .chats })) {
            ForEach(AppState.MainTab.allCases) { item in
                let unread = item == .chats ? state.contacts.reduce(0) { $0 + Int($1.unread) } : 0
                ZStack(alignment: .topTrailing) {
                    Image(systemName: item.icon)
                        .font(.system(size: Ux.titleSp, weight: .regular))
                        .frame(maxWidth: .infinity, minHeight: Ux.rowCompact, alignment: .center)
                    // 0 不要挂徽标：`badge(0)` 在部分系统版本上会画出一个 "0"，看着像有未读。
                    if unread > 0 {
                        Text(unread > 99 ? "99+" : "\(unread)")
                            .font(.system(size: 9, weight: .medium))
                            .padding(.horizontal, Ux.space2xs).padding(.vertical, 1)
                            .background(Color.accentColor).foregroundStyle(.white)
                            .clipShape(Capsule())
                    }
                }
                .tag(item)
                .help(L10n.t(item.title))
                .accessibilityLabel(L10n.t(item.title))
            }
        }
        .listStyle(.sidebar)
        // 让出红绿灯：按钮组实测占 x=20..71，右边再留一个 spaceLg，图标才不贴着绿点。
        .navigationSplitViewColumnWidth(min: ContentView.railWidth, ideal: ContentView.railWidth,
                                        max: ContentView.railWidth)
    }

    /// 窗口内容。宽度已经算成 [LayoutPlan]，这里只决定"这个宽度长什么样"：
    /// compact 单栏（列表 / 聊天互斥），medium / expanded 两栏。
    @ViewBuilder
    private func windowContent(plan: LayoutPlan) -> some View {
        if state.tab == .chats {
            chatsLayout(plan: plan)
        } else {
            // 终端/小应用/设置没有"中间列表"，只保留 导航 + 内容 两栏：
            // 硬塞一个空的中栏只会让人以为那里本该有东西。
            NavigationSplitView {
                navRail
            } detail: {
                otherDetail
            }
        }
    }

    @ViewBuilder
    private func chatsLayout(plan: LayoutPlan) -> some View {
        if plan.twoPane {
            // 宽屏是三栏：主菜单 | 对话列表 | 聊天窗口。
            NavigationSplitView {
                navRail
            } content: {
                SidebarView()
                    // 列表栏宽来自 `layoutFor`：320–360dp，随窗口百分比变化。
                    .navigationSplitViewColumnWidth(
                        min: CGFloat(plan.listWidthDp),
                        ideal: CGFloat(plan.listWidthDp),
                        max: CGFloat(plan.listWidthDp)
                    )
            } detail: {
                chatPane(plan: plan)
            }
        } else {
            // <600dp：列表与聊天互斥。导航栏保留，内容区一次只显示一个。
            NavigationSplitView {
                navRail
            } detail: {
                if state.selectedContact == nil {
                    SidebarView()
                } else {
                    chatDetail(plan: plan)
                }
            }
        }
    }

    /// 聊天区（含决策面板第三栏，M-387）。宽屏且面板展开时：列表 | 聊天 | 面板 三栏并存，
    /// 各栏都可交互；否则就是单纯的聊天区（面板走浮层，见 `ChatView` 的 sheet）。
    @ViewBuilder
    private func chatPane(plan: LayoutPlan) -> some View {
        Group {
            if AdaptiveLayout.decisionColumnVisible(plan: plan, open: decisionPanelOpen),
               let c = state.selectedContact {
                HStack(spacing: 0) {
                    chatDetail(plan: plan)
                    Divider()
                    DecisionPanelView(profile: c.profile,
                                      cards: PendingCard.from(state.threads[c.id] ?? []),
                                      onClose: { decisionBinding(contact: c, plan: plan).wrappedValue = false })
                        .environmentObject(state)
                        .id(c.id)
                        .frame(width: AdaptiveLayout.panelWidth)
                }
            } else {
                chatDetail(plan: plan)
            }
        }
        // A-419：进会话时套「宽屏默认 dock 三栏」的默认；会话内用户折叠过的按记忆恢复。
        .onAppear { applyDecisionDefault(plan: plan) }
        .onChange(of: state.selectedContact?.id) { _, _ in applyDecisionDefault(plan: plan) }
    }

    /// A-419 的默认：pad 宽（≥600dp）且 pane 够宽（≥680dp）就默认把面板 dock 成第三栏，
    /// 除非用户在本会话折叠过（`DecisionPanelPrefs`）。每个会话只套一次 —— 会话内折叠后
    /// 不再被覆盖；离开会话（选中置空）清标记，重进时再按记忆套一次。
    private func applyDecisionDefault(plan: LayoutPlan) {
        guard let c = state.selectedContact else { decisionContact = nil; return }
        guard decisionContact != c.id else { return }
        decisionContact = c.id
        decisionPanelOpen = plan.showsDecisionColumn
            && !DecisionPanelPrefs.isCollapsed(node: c.node, profile: c.profile)
    }

    /// 面板开合的可写绑定：只有真的 dock 得下（`showsDecisionColumn`）时才把用户的折叠
    /// 记进 `DecisionPanelPrefs`（浮层形态的收起是临时的，不该被记住 —— 与 Android 同口径）。
    private func decisionBinding(contact: Contact, plan: LayoutPlan) -> Binding<Bool> {
        Binding(
            get: { decisionPanelOpen },
            set: { open in
                decisionPanelOpen = open
                if plan.showsDecisionColumn {
                    DecisionPanelPrefs.setCollapsed(node: contact.node, profile: contact.profile, collapsed: !open)
                }
            }
        )
    }

    private func chatDetail(plan: LayoutPlan) -> some View {
        GeometryReader { geo in
            // 右栏有多宽，聊天区就多宽（M-2f：取消 840 上限，不再居中收缩）。
            // 注入环境的列宽就是这一栏的实际宽度，气泡 / 审批卡 / 输入条都从它推导。
            let column = AdaptiveLayout.contentWidth(paneWidth: geo.size.width, plan: plan)
            let onBack: (() -> Void)? = plan.twoPane ? nil : { state.selected = nil }
            Group {
                if let c = state.selectedContact {
                    // 用会话 id 当身份：否则切换会话时 SwiftUI 复用同一个 ChatView，
                    // @State（滚动位置、折叠、选择）会跨会话串味。
                    ChatView(contact: c, onBack: onBack, decisionColumn: plan.showsDecisionColumn,
                             decisionPanelOpen: decisionBinding(contact: c, plan: plan))
                        .id(c.id)
                } else {
                    EmptyState(
                        title: L10n.t("选一个会话"),
                        reason: L10n.t("从左侧列表选一个会话开始聊天。")
                    )
                }
            }
            .environment(\.contentColumnWidth, column)
            .frame(maxWidth: .infinity, maxHeight: .infinity)
        }
    }

    private var otherDetail: some View {
        Group {
            switch state.tab {
            case .settings: SettingsView()
            case .terminal: TerminalView_().environmentObject(state)
            case .miniapps: MiniAppsView()
            // `windowContent` 已把对话页交给 `chatsLayout`；这里只兜住穷举。
            case .chats: EmptyView()
            }
        }
    }
}

struct SidebarView: View {
    @EnvironmentObject private var state: AppState
    @State private var pendingHide: Contact?

    var body: some View {
        VStack(spacing: 0) {
            Divider()
            HStack(spacing: Ux.spaceXs) {
                StateChip(text: statusText, tone: statusTone)
                Spacer()
            }
            .padding(.horizontal, Ux.spaceSm).padding(.vertical, Ux.spaceXs)

            ScrollView(.horizontal, showsIndicators: false) {
                HStack(spacing: Ux.space2xs + 2) {
                    FilterChip("All", selected: state.nodeFilter == nil) { state.nodeFilter = nil }
                    ForEach(state.nodes, id: \.self) { n in
                        FilterChip(n, selected: state.nodeFilter == n) { state.nodeFilter = n }
                    }
                }
                .padding(.horizontal, Ux.spaceXs + 2).padding(.bottom, Ux.space2xs + 2)
            }

            if state.filteredContacts.isEmpty {
                if state.nodeFilter == nil {
                    EmptyState(
                        title: L10n.t("还没有会话"),
                        reason: L10n.t("节点连上并上报 profile 后，会话会出现在这里。")
                    )
                    .frame(maxHeight: .infinity)
                } else {
                    EmptyState(
                        title: L10n.t("这个节点还没有会话"),
                        reason: L10n.t("切回「全部」可以看到其他节点的会话。"),
                        actionTitle: L10n.t("查看全部"),
                        action: { state.nodeFilter = nil }
                    )
                    .frame(maxHeight: .infinity)
                }
            } else {
                List(selection: Binding(get: { state.selected }, set: { if let v = $0 { select(v) } })) {
                    ForEach(state.filteredContacts) { c in
                        ContactRow(contact: c,
                                   pinned: state.prefs.isPinned(c.id), muted: state.prefs.isMuted(c.id))
                            // 去掉 List 自带的 sidebar 行内边距：它会把 64 的行撑成 72
                            // （真机 AXRow 320x72 的来源）。横向留白由 ContactRow 自己按
                            // Ux.spaceMd 画，与 Android 的 `padding(horizontal = Ux.spaceMd)` 同源。
                            .listRowInsets(EdgeInsets())
                            .tag(c.id)
                            .contextMenu {
                                Button(state.prefs.isPinned(c.id) ? "取消置顶" : "置顶") { state.togglePin(c) }
                                Button(state.prefs.isMuted(c.id) ? "取消免打扰" : "免打扰") { state.toggleMute(c) }
                                Button(L10n.t("标记已读")) { Task { await state.markRead(c) } }
                                    .disabled(c.unread == 0)
                                Divider()
                                // 破坏性操作放最后、并且需要二次确认：曾经有个"解绑"紧邻刷新，
                                // 一键即丢凭据，被误点过两次（owner, 2026-10-26）。
                                Button(L10n.t("从列表移除…"), role: .destructive) { pendingHide = c }
                            }
                    }
                }
                .listStyle(.sidebar)
                // 列表栏要有自己的底色：`.sidebar` 样式本身是**透明材质**，整栏会透出桌面壁纸
                // （实测 m1 上是淡蓝紫，和导航栏同色），看上去就是"对话列表没有背景"。
                // 三栏分工：导航栏保留原生侧栏材质，列表栏用不透明的 controlBackground，
                // 聊天区仍是 windowBackground —— 与 Android 的 surface 层次同语义。
                .scrollContentBackground(.hidden)
            }
        }
        .background(Color(nsColor: .controlBackgroundColor))
        .confirmationDialog("从列表移除「\(pendingHide?.profile ?? "")」？",
                            isPresented: Binding(get: { pendingHide != nil },
                                                 set: { if !$0 { pendingHide = nil } })) {
            Button(L10n.t("移除"), role: .destructive) {
                if let c = pendingHide { state.hide(c) }
                pendingHide = nil
            }
            Button(L10n.t("取消"), role: .cancel) { pendingHide = nil }
        } message: {
            Text(L10n.t("只从这台 Mac 的列表里隐藏，消息仍保留在服务器上，其他设备不受影响。"))
        }
    }

    private var statusText: String {
        switch state.status {
        case .online: return L10n.t("在线")
        case .offline: return L10n.t("离线")
        case .connecting: return L10n.t("连接中…")
        case .revoked: return L10n.t("已解绑")
        }
    }

    private var statusTone: ChipTone {
        switch state.status {
        case .online: return .live
        case .revoked: return .danger
        case .connecting: return .attention
        case .offline: return .neutral
        }
    }

    private func select(_ id: String) {
        guard let c = state.contacts.first(where: { $0.id == id }) else { return }
        Task { await state.open(c) }
    }
}

/// 节点筛选胶囊（selected 两态）。与 `StateChip` 区别：这里表达的是"当前筛选"，
/// 不是产品状态，所以保留自己的两态配色，名字也改掉以免混淆。
struct FilterChip: View {
    let label: String
    let selected: Bool
    let action: () -> Void
    init(_ label: String, selected: Bool, action: @escaping () -> Void) {
        self.label = label; self.selected = selected; self.action = action
    }
    var body: some View {
        Button(action: action) {
            Text(label)
                .font(.caption)
                .padding(.horizontal, Ux.spaceXs + 1).padding(.vertical, Ux.space2xs - 1)
                .background(selected ? Color.accentColor.opacity(0.22) : Color.secondary.opacity(0.12))
                .clipShape(Capsule())
        }
        .buttonStyle(.plain)
    }
}

/// 会话行的版式预算。**固定** 64pt，不是 minHeight：`List(.sidebar)` 的行内边距会把
/// `minHeight(64)` 撑成 72（真机 AXRow 就是 320x72）。行本身按 Android
/// `ContactsScreen.kt:458 ContactRow` 的三段排版（title / abstract / time）排，字号取
/// `MaterialTheme.typography` 的同名层级（titleMedium / bodyMedium / labelSmall），
/// 垂直内边距取 `Ux.spaceXs`，让 title(22) + 2 + abstract(22) 装进 64。
enum ContactRowMetrics {
    static let height = Ux.rowMin
    static let horizontalPadding = Ux.spaceMd
    static let verticalPadding = Ux.spaceXs
    static let lineSpacing = Ux.space2xs / 2
    static let titleSize = Ux.titleSp
    static let labelSize = Ux.labelSp
    static let previewSize = Ux.bodySp
    static let unreadSize = Ux.labelSp - 3
    static let iconSize = Ux.spaceXs
    static let dotSize = Ux.spaceMd - 2
    static let dotTop = Ux.space2xs - 1
}

struct ContactRow: View {
    let contact: Contact
    var pinned = false
    var muted = false

    /// 四态圆点（M-382）：样式判定在 `ContactDotStyle`（纯逻辑，可单测），颜色在这里取。
    private var dot: ContactDotStyle { ContactDotStyle(contact.nodeState) }
    private var dotColor: Color { dot.accent ? Color.accentColor : Color.secondary.opacity(0.35) }

    var body: some View {
        HStack(alignment: .top, spacing: Ux.spaceXs) {
            // 状态用图形不用文字；外圈 18% 的环让 8pt 的点在小尺寸下也看得清（Android 同一处理）。
            // 四态：online 实心彩 / stale 空心描边彩（有环无芯）/ offline 实心灰 / unknown 空心灰。
            // M-442：收藏夹没有节点，永远不"在线"—— 灰点会被读成掉线。用一个书签图标替代状态灯。
            if contact.favorites {
                Image(systemName: "bookmark.fill")
                    .font(.system(size: Ux.spaceXs + 1))
                    .foregroundStyle(Color.accentColor)
                    .frame(width: ContactRowMetrics.dotSize, height: ContactRowMetrics.dotSize)
                    .padding(.top, ContactRowMetrics.dotTop)
            } else {
                ZStack {
                    Circle().fill(dot.halo ? Color.accentColor.opacity(0.18) : .clear)
                        .frame(width: ContactRowMetrics.dotSize, height: ContactRowMetrics.dotSize)
                    if dot.solid {
                        Circle().fill(dotColor)
                            .frame(width: Ux.spaceXs - 1, height: Ux.spaceXs - 1)
                    } else {
                        Circle().strokeBorder(dotColor, lineWidth: Ux.hairline * 2)
                            .frame(width: Ux.spaceXs - 1, height: Ux.spaceXs - 1)
                    }
                }
                .padding(.top, ContactRowMetrics.dotTop)
            }
            VStack(alignment: .leading, spacing: ContactRowMetrics.lineSpacing) {
                HStack(spacing: Ux.spaceXs - 2) {
                    // 收藏夹用 owner 可辨的名字（如「收藏夹」）；普通会话退回 profile（M-442）。
                    Text(contact.displayTitle)
                        .font(.system(size: ContactRowMetrics.titleSize,
                                      weight: contact.unread > 0 ? .semibold : .regular))
                        .lineLimit(1)
                    // 节点名必须露出来：五台节点都有 default，只写 profile 会出现五条一样的行。
                    // 收藏夹的 node 是合成 id（`_favorites`），印出来只是噪音 —— 书签图标已经说明它是本地的。
                    if !contact.favorites {
                        Text(contact.node)
                            .font(.system(size: ContactRowMetrics.labelSize))
                            .foregroundStyle(.secondary).lineLimit(1)
                    }
                    if muted {
                        Image(systemName: "bell.slash.fill")
                            .font(.system(size: ContactRowMetrics.iconSize))
                            .foregroundStyle(.secondary)
                    }
                    if pinned {
                        Image(systemName: "pin.fill")
                            .font(.system(size: ContactRowMetrics.iconSize))
                            .foregroundStyle(.orange)
                    }
                    Spacer(minLength: Ux.space2xs)
                    // 时间在右上角，回答"这条有多旧"，不占额外一行（与 Android 的 relativeTime 一致）。
                    if let stamp = ListTime.relative(contact.lastMessageAt) {
                        Text(stamp)
                            .font(.system(size: ContactRowMetrics.labelSize))
                            .foregroundStyle(.secondary)
                    }
                }
                HStack(spacing: Ux.spaceXs - 2) {
                    Text(preview)
                        .font(.system(size: ContactRowMetrics.previewSize))
                        .foregroundStyle(contact.unread > 0 ? .primary : .secondary)
                        .lineLimit(1)
                        .frame(maxWidth: .infinity, alignment: .leading)
                    if contact.pending > 0 {
                        // 与 Android `ContactsScreen.kt:603` 同一个含义：待决策是正常运营，
                        // 用 Attention（橙），不是失败色。
                        StateChip(text: contact.pending > 99 ? "99+" : "\(contact.pending)",
                                  tone: .attention)
                    }
                    if contact.unread > 0 {
                        Text(contact.unread > 99 ? "99+" : "\(contact.unread)")
                            .font(.system(size: ContactRowMetrics.unreadSize, weight: .medium))
                            .padding(.horizontal, Ux.space2xs + 1).padding(.vertical, 1)
                            .background(Color.accentColor).foregroundStyle(.white)
                            .clipShape(Capsule())
                    }
                }
            }
        }
        .padding(.horizontal, ContactRowMetrics.horizontalPadding)
        .padding(.vertical, ContactRowMetrics.verticalPadding)
        .frame(height: ContactRowMetrics.height)
    }

    /// 预览的三种状态与 Android 一致：已删除 / 还没有消息 / 正常预览（Markdown 压平）。
    /// "正在输入"不在这里 —— Android 把它放在聊天顶栏副标题（`AppTopBar(subtitle:)`），
    /// 会话列表里一条草稿状态被当成消息预览，读起来像对方真的发了一句话。
    private var preview: String {
        if contact.lastDeleted { return "这条消息已删除" }
        if contact.preview.isEmpty { return "还没有消息" }
        return MarkdownParser.plain(contact.preview)
    }
}

/// 列表右上角的时间：今天 HH:mm、昨天「昨天」、更早 MM-dd（Android 的 `relativeTime`）。
enum ListTime {
    // 这些 formatter 必须是静态的：列表每行每次重绘都会调它，
    // 每次 new 一个 ISO8601DateFormatter/DateFormatter 要走 ICU（几百微秒），
    // 几十行就是肉眼可见的卡顿（同 ChatView 那次 2 秒/帧的老问题）。
    private static let hhmm: DateFormatter = {
        let f = DateFormatter(); f.dateFormat = "HH:mm"; return f
    }()
    private static let monthDay: DateFormatter = {
        let f = DateFormatter(); f.dateFormat = "MM-dd"; return f
    }()

    static func relative(_ raw: String?) -> String? {
        guard let date = WireDate.parse(raw) else { return nil }
        let cal = Calendar.current
        if cal.isDateInToday(date) { return hhmm.string(from: date) }
        if cal.isDateInYesterday(date) { return "昨天" }
        return monthDay.string(from: date)
    }
}

/// 侧栏顶部的主菜单。抽成独立视图是为了能被离屏渲染核对（侧栏本身依赖 AppState）。
struct SidebarNav: View {
    let current: AppState.MainTab
    let unread: Int
    var onPick: (AppState.MainTab) -> Void

    var body: some View {
        VStack(spacing: Ux.hairline) {
            ForEach(AppState.MainTab.allCases) { item in
                Button { onPick(item) } label: {
                    HStack(spacing: Ux.spaceXs) {
                        Image(systemName: item.icon).frame(width: Ux.titleSp + 2)
                        Text(L10n.t(item.title))
                            .font(.system(size: 12, weight: current == item ? .semibold : .regular))
                        Spacer()
                        if item == .chats, unread > 0 {
                            Text(unread > 99 ? "99+" : "\(unread)")
                                .font(.system(size: 9, weight: .medium))
                                .padding(.horizontal, Ux.space2xs + 1).padding(.vertical, 1)
                                .background(Color.accentColor).foregroundStyle(.white)
                                .clipShape(Capsule())
                        }
                    }
                    .padding(.horizontal, Ux.spaceXs + 2).padding(.vertical, Ux.space2xs + 1)
                    .background(current == item ? Color.accentColor.opacity(0.16) : .clear)
                    .clipShape(RoundedRectangle(cornerRadius: Ux.radiusField + 2))
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .padding(.horizontal, Ux.spaceXs - 2)
            }
        }
        .padding(.vertical, Ux.spaceXs - 2)
    }
}
