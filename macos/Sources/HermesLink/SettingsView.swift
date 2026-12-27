import SwiftUI
import AppKit

/// 小应用：与手机端同一份清单。网页类用系统默认浏览器打开**原域名**（直连域名是自签证书，
/// 浏览器不认）；小程序现在统一是网页版（WebView + hermeslink.js），桌面端与手机端加载同一份页面。
struct MiniAppsView: View {
    @EnvironmentObject private var state: AppState
    @ObservedObject private var sessions = MiniAppSessionHost.shared
    @State private var showSessions = false
    @State private var layout = MiniAppLayout()
    @State private var editMode = false
    @State private var wiggleEnabled = true

    private let store = MiniAppLayoutStore()

    private var accountKey: String { state.selected ?? "desktop/default" }
    private var visibleApps: [MiniApp] { layout.merge(manifest: state.miniApps) }
    private var hiddenApps: [MiniApp] { layout.hiddenApps(manifest: state.miniApps) }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: Ux.spaceSm) {
                HStack {
                    Text(L10n.t("小应用")).font(.title2).bold()
                    Text("\(state.miniApps.count) 个小程序")
                        .font(.caption).foregroundStyle(.secondary)
                    Spacer()
                    // 已开的会话要能看见、能管：没有这个入口，收起的会话就只剩屏幕角落那只球。
                    if sessions.model.openCount > 0 {
                        Button("已开 \(sessions.model.openCount)") { showSessions = true }
                    }
                    Button(L10n.t("刷新")) { Task { await state.refreshMiniApps() } }
                }
                desktopCard
                if visibleApps.isEmpty && !editMode {
                    EmptyState(
                        title: L10n.t("还没有小应用"),
                        reason: L10n.t("节点注册小应用后会出现在这里，也可以手动添加。"),
                        actionTitle: L10n.t("编辑"),
                        action: { editMode = true }
                    )
                } else {
                    MiniAppEditGrid(
                        apps: visibleApps,
                        hiddenApps: hiddenApps,
                        editMode: $editMode,
                        wiggleEnabled: $wiggleEnabled,
                        onOpen: { open($0) },
                        onDelete: { app in
                            updateLayout { $0.hide(key: MiniAppLayout.key(of: app)) }
                        },
                        onReorder: { from, to in
                            var next = layout
                            next.reorder(visible: visibleApps, fromKey: from, toKey: to)
                            persist(next)
                        },
                        onAdd: { title, url in
                            var next = layout
                            _ = next.addCustom(title: title, url: url)
                            persist(next)
                        },
                        onRestore: { key in
                            var next = layout
                            _ = next.restore(key: key)
                            persist(next)
                        },
                        onRestoreAll: {
                            var next = layout
                            _ = next.restoreAll()
                            persist(next)
                        }
                    )
                }
            }
            .padding(Ux.spaceLg)
        }
        .onAppear {
            layout = store.load(account: accountKey)
            MiniAppSessionHost.shared.configure(api: state.gateway)
        }
        .onChange(of: accountKey) { _, now in
            editMode = false
            layout = store.load(account: now)
        }
        // 已打开的小程序：逐个关闭 / 批量关闭（与 Android MiniAppsScreen 的会话面板同语义）。
        .sheet(isPresented: $showSessions) { sessionPanel }
    }
}

extension MiniAppsView {
    private var desktopCard: some View {
        VStack(alignment: .leading, spacing: Ux.space2xs) {
            HStack(spacing: Ux.spaceXs) {
                if let url = Bundle.main.url(forResource: "vnc", withExtension: "png"),
                   let img = NSImage(contentsOf: url) {
                    Image(nsImage: img).resizable()
                        .frame(width: Ux.spaceXl, height: Ux.spaceXl)
                        .clipShape(RoundedRectangle(cornerRadius: Ux.radiusField, style: .continuous))
                }
                Text("远程桌面 · m1")
                    .font(.system(size: Ux.titleSp, weight: .semibold))
                    .lineLimit(1)
            }
            Text(L10n.t("点开换取 5 分钟门票后连接"))
                .font(.system(size: Ux.labelSp))
                .foregroundStyle(.secondary)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(Ux.spaceSm)
        .background(Color(nsColor: .controlBackgroundColor))
        .clipShape(RoundedRectangle(cornerRadius: Ux.radiusCard, style: .continuous))
        .contentShape(Rectangle())
        .onTapGesture { Task { await openDesktop() } }
    }

    /// 会话面板：已开的每一个会话一行（可单个关闭）+ 批量关闭。
    private var sessionPanel: some View {
        VStack(alignment: .leading, spacing: Ux.spaceSm) {
            Text("已打开的小程序").font(.headline)
            if sessions.model.sessions.isEmpty {
                Text(L10n.t("还没有打开的小程序")).foregroundStyle(.secondary)
            } else {
                ForEach(sessions.model.sessions) { session in
                    HStack {
                        Text(session.title).lineLimit(1)
                        Spacer()
                        Button(L10n.t("关闭")) { sessions.close(session.key) }
                            .buttonStyle(.plain)
                            .foregroundStyle(.tint)
                    }
                }
            }
            Divider()
            HStack {
                Button("全部关闭") { sessions.closeAll() }
                    .disabled(sessions.model.openCount == 0)
                Spacer()
                Button(L10n.t("完成")) { showSessions = false }
                    .keyboardShortcut(.defaultAction)
            }
        }
        .padding(Ux.spaceLg)
        .frame(minWidth: 380, minHeight: 220)
    }

    /// 打开一个小程序会话（浮窗形态）。到上限时宿主给可见反馈，已有会话不动。
    private func open(_ app: MiniApp) {
        MiniAppSessionHost.shared.configure(api: state.gateway)
        _ = MiniAppSessionHost.shared.open(app)
    }

    private func updateLayout(_ change: (inout MiniAppLayout) -> Void) {
        var next = layout
        change(&next)
        persist(next)
    }

    private func persist(_ next: MiniAppLayout) {
        layout = next
        store.save(next, account: accountKey)
    }

    /// 换票 → 用同一个浮窗宿主打开。失败就把原因说出来（不静默）。
    private func openDesktop() async {
        guard let api = state.gateway else { MiniAppSessionHost.shared.toast = L10n.t("未连接"); return }
        do {
            // 先探针择优（口径与 Android `VncDirectRoute` 一致），连不上就把同源链路的票原样交给
            // 页面兜底 —— 不在 mac 侧另写一套选择逻辑，也不静默卡住。
            let allocation = try await api.vncAllocation()
            VncDirectRoute.remember(allocation)
            // 先算本机网络事实（有没有公网 IPv6），再择优：没有 v6 就不去探一个注定失败的地址，
            // 并把事实（dev6/dev4）交给页面显示。口径与 Android `MiniApps.vncEntry` 一致。
            let decision = await VncDirectRoute.decide(allocation, device: probeDeviceNet())
            switch decision.link {
            case .direct(let entry):
                Log.write("vnc route: direct device=\(entry.device)")
            case .gateway:
                Log.write("vnc route: gateway")
            }
            open(MiniApp(slug: "vnc", title: "远程桌面 · m1", url: decision.url,
                         node: "", icon: "display", runtime: "web", publicUrl: decision.url))
        } catch {
            MiniAppSessionHost.shared.toast = L10n.t("远程桌面不可用：") + error.localizedDescription
        }
    }
}

struct MiniAppCard: View {
    let app: MiniApp
    var onOpen: () -> Void = {}

    var body: some View {
        VStack(alignment: .leading, spacing: Ux.spaceXs - 2) {
            HStack {
                Text(app.title).font(.headline).lineLimit(1)
                Spacer()
            }
            Text(app.browserURL.replacingOccurrences(of: "https://", with: ""))
                .font(.caption).foregroundStyle(.secondary).lineLimit(1)
            Text(app.node).font(.caption2).foregroundStyle(.tertiary)
            HStack(spacing: Ux.spaceXs + 2) {
                Button(L10n.t("打开")) { onOpen() }
                    .buttonStyle(.plain).foregroundStyle(.tint).font(.caption)
                Button(L10n.t("在浏览器打开")) {
                    if let url = URL(string: app.browserURL) { NSWorkspace.shared.open(url) }
                }
                .buttonStyle(.link)
                .font(.caption)
            }
        }
        .padding(Ux.spaceSm)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Color.secondary.opacity(0.08))
        .clipShape(RoundedRectangle(cornerRadius: Ux.radiusField + 2))
    }
}

/// 设置：页集合与顺序以 Android 为准（`SettingsScreen.kt` 目录里的 `Triple` 列表）。
///
/// 版式用 `SettingsLayout` 里的 token（48pt 行高、16pt 卡片内边距、12pt 圆角），与 Android
/// 的 `SettingsSection` 同一套数值；`Form(.grouped)` 那种 28pt 行高 + 20pt 段间距会让同一
/// 个产品在两端看起来是两家公司的。`tools/check_settings_parity.py` 守着页集合与顺序。
struct SettingsView: View {
    @EnvironmentObject private var state: AppState
    @EnvironmentObject private var appearance: Appearance
    @State private var directText = ""
    @State private var directPinText = ""
    @State private var uploadedLogURL: String?
    @State private var exportedLogURL: String?
    @State private var notificationsAllowed: Bool?
    @State private var perfRunning = false
    @State private var perfReport: String = ""
    /// 智能交接：添加/编辑「节点 → 模型」的小表单（与 Android 的 HandoffNodeModelDialog 同语义）。
    @State private var handoffSheet = false
    @State private var handoffNode = ""
    @State private var handoffModel = ""
    @State private var handoffCatalogue: [(label: String, models: [String])] = []
    @State private var handoffError: String?
    /// 关于页的「开源许可」弹层。
    @State private var showLicenses = false

    /// 二级页：与 Android 的设置首页一致（同页、同序）—— 首页只放「标题 + 当前值 + 箭头」，
    /// 细节点进去看；一页铺到底时，同一份内容在手机上是一级目录、在 Mac 上是一长条。
    /// 改这里必须同步 `tools/check_settings_parity.py` 的另一端（Android 是基准）。
    private enum Page: String, CaseIterable {
        case connection, background, appearance, quiet, handoff, security, devices, storage, outbox, maintenance, about
        var title: String {
            switch self {
            case .connection: return "连接"
            case .background: return "后台接收"
            case .appearance: return "外观"
            case .quiet: return "通知"
            case .handoff: return "智能交接"
            case .security: return "安全"
            case .devices: return "已连接设备"
            case .storage: return "存储与清理"
            case .outbox: return "发送队列"
            case .maintenance: return "维护"
            case .about: return "关于"
            }
        }
    }

    /// 设置首页页列表（离屏渲染器与门禁用）。唯一来源是 `Page.allCases`。
    /// `Page` 保持 `private` 是因为 `tools/check_settings_parity.py` 靠
    /// `private enum Page` 定位这份列表；外部只读这个投影，不另抄一份。
    static var allPages: [(key: String, title: String)] {
        Page.allCases.map { (key: $0.rawValue, title: $0.title) }
    }

    @State private var page: Page?

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: SettingsMetrics.sectionGap) {
                if let page {
                    SettingsPageHeader(title: page.title) { self.page = nil }
                    detail(for: page)
                } else {
                    index
                }
            }
            .padding(SettingsMetrics.cardPadding)
            .frame(maxWidth: SettingsMetrics.readingMaxWidth)
            .frame(maxWidth: .infinity)
        }
        .task {
            await state.loadDevices()
            await state.refreshHandoffConfig()
        }
    }

    private var index: some View {
        VStack(alignment: .leading, spacing: SettingsMetrics.sectionGap) {
            SettingsGroup(title: "设置") {
                SettingsNavRow(title: Page.connection.title, value: hostOf(state.creds?.server ?? ""), showsDivider: true) { page = .connection }
                SettingsNavRow(title: Page.background.title, showsDivider: true) { page = .background }
                SettingsNavRow(title: Page.appearance.title, showsDivider: true) { page = .appearance }
                SettingsNavRow(title: Page.quiet.title, showsDivider: true) { page = .quiet }
                SettingsNavRow(title: Page.handoff.title, showsDivider: true) { page = .handoff }
                SettingsNavRow(title: Page.security.title, showsDivider: true) { page = .security }
                SettingsNavRow(title: Page.devices.title, showsDivider: true) { page = .devices }
                SettingsNavRow(title: Page.storage.title, showsDivider: true) { page = .storage }
                SettingsNavRow(title: Page.outbox.title, showsDivider: true) { page = .outbox }
                SettingsNavRow(title: Page.maintenance.title, showsDivider: true) { page = .maintenance }
                SettingsNavRow(title: Page.about.title, value: Updater.currentVersion) { page = .about }
            }
        }
    }

    /// Android 的连接值只给主机名（完整地址会把一行撑爆）。
    private func hostOf(_ url: String) -> String {
        let host = url.components(separatedBy: "://").dropFirst().joined(separator: "://")
            .components(separatedBy: "/").first ?? ""
        return host.isEmpty ? L10n.t("未配置") : host
    }

    @ViewBuilder
    private func detail(for page: Page) -> some View {
        switch page {
        case .connection: connection
        case .background: background
        case .appearance: appearancePage
        case .quiet: quiet
        case .handoff: handoffPage
        case .security: pinSection
        case .devices: devices
        case .storage: storage
        case .outbox: outbox
        case .maintenance: maintenance
        case .about: about
        }
    }

    // MARK: 连接

    private var connection: some View {
        SettingsGroup(title: "连接") {
            SettingsValueRow(title: "网关", value: state.creds?.server ?? "—", showsDivider: true)
            SettingsValueRow(title: "实际端点", value: state.activeBase.isEmpty ? "未连接" : state.activeBase, showsDivider: true)
            SettingsValueRow(title: "状态", value: state.status.rawValue, showsDivider: true)
            // 直连候选是**可编辑**的：自动探测只在网关发布过的地址里挑，
            // 而实际网络（公司网、只在某个内网可达）常常需要手填一个。
            VStack(alignment: .leading, spacing: SettingsMetrics.rowGap) {
                Text(L10n.t("直连地址"))
                    .font(.system(size: 13))
                TextField("每行一个，如 https://203.0.113.10:50191",
                          text: $directText, axis: .vertical)
                    .textFieldStyle(.plain)
                    .font(.system(size: 12, design: .monospaced))
                    .lineLimit(2...4)
                    .padding(Ux.spaceXs)
                    .background(Color.secondary.opacity(0.08))
                    .clipShape(RoundedRectangle(cornerRadius: Ux.radiusField))
                    .onAppear { directText = (state.creds?.direct ?? []).joined(separator: "\n") }
                HStack(spacing: SettingsMetrics.rowGap) {
                    Button(L10n.t("保存并重连")) { state.setDirectEndpoints(directText) }
                        .buttonStyle(.plain).foregroundStyle(.tint).font(.system(size: 12))
                    Button(L10n.t("重新探测")) { Task { await state.reconnect() } }
                        .buttonStyle(.plain).foregroundStyle(.tint).font(.system(size: 12))
                    Spacer()
                }
                // 直连 PIN 是 connection 页的字段（Android 同一位置），不是独立页。
                Text(L10n.t("证书指纹（sha256, base64）"))
                    .font(.system(size: 13))
                TextField("", text: $directPinText)
                    .textFieldStyle(.plain)
                    .font(.system(size: 12, design: .monospaced))
                    .padding(Ux.spaceXs)
                    .background(Color.secondary.opacity(0.08))
                    .clipShape(RoundedRectangle(cornerRadius: Ux.radiusField))
                    .onAppear { directPinText = state.creds?.certPin ?? "" }
                HStack(spacing: SettingsMetrics.rowGap) {
                    Button(L10n.t("保存指纹")) {
                        state.setDirectPin(directPinText)
                        directPinText = state.creds?.certPin ?? ""
                    }
                    .buttonStyle(.plain).foregroundStyle(.tint).font(.system(size: 12))
                    Spacer()
                }
                if let pins = state.creds?.allPins, !pins.isEmpty {
                    Text("指纹：" + pins.map { String($0.prefix(16)) + "…" }.joined(separator: "  "))
                        .font(.system(size: 11, design: .monospaced))
                        .foregroundStyle(.secondary)
                        .textSelection(.enabled)
                }
            }
            .frame(minHeight: SettingsMetrics.rowHeight)
        }
    }

    // MARK: 后台接收

    /// Android 的「后台接收」：通知是否允许 + 发送缓冲（撤回窗口）。
    /// mac 没有 Android 的电池优化/前台服务，通知只在 App 运行时投递 —— 平台差异写在这里，
    /// 不假装两边一样。
    private var background: some View {
        VStack(alignment: .leading, spacing: SettingsMetrics.sectionGap) {
            SettingsGroup(title: "") {
                SettingsRow(
                    title: notificationsAllowed == true ? "通知已允许" : "通知被禁用——回复只会出现在 App 里",
                    subtitle: "macOS 通知只在 App 运行时投递。"
                ) {
                    HStack(spacing: SettingsMetrics.rowGap) {
                        Button(L10n.t("通知设置")) {
                            if let url = URL(string: "x-apple.systempreferences:com.apple.preference.notifications") {
                                NSWorkspace.shared.open(url)
                            }
                        }
                        .buttonStyle(.plain).foregroundStyle(.tint).font(.system(size: 12))
                    }
                }
                .task {
                    notificationsAllowed = await Notifier.notificationsAllowed()
                }
                Divider().opacity(0.5)
                // 发送缓冲：Android 是开关 + 预设时长；0 = 立即发送、不可撤回。
                SettingsRow(
                    title: "发送缓冲（撤回窗口）",
                    subtitle: "发出的消息先在本机停留这么久才发给 agent，期间长按可撤回。关闭则立即发送。",
                    showsDivider: state.graceSeconds > 0
                ) {
                    Toggle("", isOn: Binding(
                        get: { state.graceSeconds > 0 },
                        set: { on in state.setGraceSeconds(on ? (state.graceSeconds > 0 ? state.graceSeconds : 10) : 0) }
                    ))
                    .labelsHidden()
                    .toggleStyle(.switch)
                }
                if state.graceSeconds > 0 {
                    SettingsRow(title: "缓冲时长") {
                        Picker("", selection: Binding(
                            get: { state.graceSeconds },
                            set: { state.setGraceSeconds($0) }
                        )) {
                            ForEach([10, 15, 30, 60, 120, 300], id: \.self) { seconds in
                                Text("\(seconds) 秒").tag(seconds)
                            }
                        }
                        .labelsHidden()
                        .pickerStyle(.menu)
                        .frame(width: WindowMetrics.pickerWidth)
                    }
                }
            }
        }
    }

    // MARK: 通知

    /// 与 Android 的 `QuietHoursRow` 同结构：开关 + 起止时间 + 跨午夜提示。
    /// 时间按原样保存（半截输入也允许），判定时才解析 —— 笔误永不静音整晚。
    private var quiet: some View {
        SettingsGroup(title: "", footnote: "静音时段：夜里 agent 的动静不该变成一夜的横幅") {
            SettingsRow(title: "静音时段", showsDivider: state.quietEnabled) {
                Toggle("", isOn: Binding(
                    get: { state.quietEnabled },
                    set: { state.setQuietEnabled($0) }
                ))
                .labelsHidden()
                .toggleStyle(.switch)
            }
            if state.quietEnabled {
                HStack(alignment: .top, spacing: SettingsMetrics.rowGap) {
                    quietTimeField("开始", text: Binding(
                        get: { state.quietFrom },
                        set: { state.setQuietFrom($0) }
                    ))
                    quietTimeField("结束", text: Binding(
                        get: { state.quietTo },
                        set: { state.setQuietTo($0) }
                    ))
                }
                .padding(.vertical, SettingsMetrics.rowGap)
                Text(L10n.t("此时段内消息不提醒；审批仍会到（它会卡住节点）。跨午夜的时段可以直接填，如 22:00 → 07:00。"))
                    .font(.system(size: Ux.bodySmSp))
                    .foregroundStyle(.secondary)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(.bottom, SettingsMetrics.rowGap)
            }
        }
    }

    private func quietTimeField(_ title: String, text: Binding<String>) -> some View {
        VStack(alignment: .leading, spacing: Ux.space2xs) {
            Text(L10n.t(title))
                .font(.system(size: Ux.labelSp))
                .foregroundStyle(.secondary)
            TextField("22:00", text: text)
                .textFieldStyle(.plain)
                .font(.system(size: Ux.bodySmSp, design: .monospaced))
                .padding(Ux.spaceXs)
                .background(Color.secondary.opacity(0.08))
                .clipShape(RoundedRectangle(cornerRadius: Ux.radiusField))
                .overlay {
                    if QuietHours.minuteOfDay(text.wrappedValue) == nil {
                        RoundedRectangle(cornerRadius: Ux.radiusField)
                            .stroke(Color.red, lineWidth: 1)
                    }
                }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    // MARK: 存储

    private var storage: some View {
        StoragePage()
    }

    // MARK: 发送队列

    private var outbox: some View {
        OutboxPage(
            outbox: state.outbox,
            onRetry: { id in Task { await state.retryOutboxItem(id) } },
            onDiscard: { state.discardOutboxItem($0) },
            onRetryAll: { Task { await state.retryAllOutbox() } }
        )
    }

    // MARK: 智能交接

    /// 开关与按节点模型，权威都在网关（多设备共享：手机上开了，这里也要是开的）。
    /// mac 不驱动序列 —— 点「立即交接」只是授权，stop / 写文档 / `/new` 全由网关做（见 Handoff.swift）。
    private var handoffPage: some View {
        VStack(alignment: .leading, spacing: SettingsMetrics.sectionGap) {
            SettingsGroup(
                title: "智能交接",
                footnote: "上下文压缩失效时，自动写交接文档、开新会话，并按节点切换模型。按节点配置——swarm 里每个 Hermes 的模型清单不同。"
            ) {
                SettingsRow(title: "到阈值就自动写交接单并开新会话", showsDivider: true) {
                    Toggle("", isOn: Binding(
                        get: { state.handoffEnabled },
                        set: { value in Task { await persistHandoff(enabled: value, models: state.handoffModels) } }
                    ))
                    .labelsHidden()
                    .toggleStyle(.switch)
                }
                ForEach(state.nodes, id: \.self) { node in
                    SettingsRow(title: node, showsDivider: true) {
                        HStack(spacing: Ux.spaceXs + 2) {
                            Text(state.handoffModels[node] ?? L10n.t("尚未选择模型"))
                                .font(.system(size: 12))
                                .foregroundStyle(state.handoffModels[node] == nil ? .secondary : .primary)
                            if state.handoffModels[node] != nil {
                                Button(L10n.t("移除")) {
                                    var next = state.handoffModels
                                    next[node] = nil
                                    Task { await persistHandoff(enabled: state.handoffEnabled, models: next) }
                                }
                                .buttonStyle(.plain)
                                .font(.system(size: 11))
                                .foregroundStyle(.red)
                            }
                        }
                    }
                }
                if state.nodes.isEmpty {
                    Text(L10n.t("还没有节点注册。"))
                        .font(.system(size: 11)).foregroundStyle(.secondary)
                        .frame(minHeight: SettingsMetrics.rowHeight)
                }
                if state.handoffModels.isEmpty {
                    Text(L10n.t("还没有配置节点——新会话沿用当前模型。"))
                        .font(.system(size: 11)).foregroundStyle(.secondary)
                }
                HStack(spacing: SettingsMetrics.rowGap) {
                    Button(L10n.t("+ 添加节点模型")) { openHandoffSheet() }
                        .buttonStyle(.plain).foregroundStyle(.tint).font(.system(size: 12))
                    Spacer()
                }
                .frame(minHeight: SettingsMetrics.rowHeight)
                if let handoffError {
                    Text(handoffError).font(.system(size: 11)).foregroundStyle(.red)
                }
            }
        }
        .sheet(isPresented: $handoffSheet) { handoffEditor }
    }

    private var handoffEditor: some View {
        VStack(alignment: .leading, spacing: Ux.spaceSm) {
            Text(L10n.t("节点与模型")).font(.system(size: 15, weight: .semibold))
            Text(L10n.t("先选节点，再选模型")).font(.system(size: 11)).foregroundStyle(.secondary)
            SettingsRow(title: "节点") {
                Picker("", selection: $handoffNode) {
                    ForEach(state.nodes, id: \.self) { Text($0).tag($0) }
                }
                .labelsHidden()
                .pickerStyle(.menu)
                .frame(width: WindowMetrics.menuWidth)
            }
            if handoffCatalogue.isEmpty {
                Text(L10n.t("该节点还没有上报模型。"))
                    .font(.system(size: 11)).foregroundStyle(.secondary)
            } else {
                ScrollView {
                    VStack(alignment: .leading, spacing: Ux.space2xs) {
                        ForEach(handoffCatalogue, id: \.label) { provider in
                            Text(provider.label).font(.system(size: 10, weight: .medium))
                                .foregroundStyle(.secondary)
                            ForEach(provider.models, id: \.self) { model in
                                Button {
                                    handoffModel = model
                                } label: {
                                    HStack(spacing: Ux.spaceXs - 2) {
                                        if handoffModel == model {
                                            Image(systemName: "checkmark").font(.system(size: 9, weight: .bold))
                                        }
                                        Text(model).font(.system(size: 12, design: .monospaced))
                                        Spacer()
                                    }
                                    .contentShape(Rectangle())
                                }
                                .buttonStyle(.plain)
                            }
                        }
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                }
                .frame(maxHeight: 200)
            }
            TextField(L10n.t("模型名（清单里没有可直接填写）"), text: $handoffModel)
                .textFieldStyle(.roundedBorder)
                .font(.system(size: 12, design: .monospaced))
            HStack {
                Spacer()
                Button(L10n.t("取消")) { handoffSheet = false }.buttonStyle(.plain)
                Button(L10n.t("保存")) {
                    let node = handoffNode, model = handoffModel.trimmingCharacters(in: .whitespaces)
                    guard !node.isEmpty, !model.isEmpty else { handoffSheet = false; return }
                    var next = state.handoffModels
                    next[node] = model
                    handoffSheet = false
                    Task { await persistHandoff(enabled: true, models: next) }
                }
                .buttonStyle(.borderedProminent)
                .disabled(handoffNode.isEmpty || handoffModel.trimmingCharacters(in: .whitespaces).isEmpty)
            }
        }
        .padding(Ux.spaceMd)
        .frame(width: WindowMetrics.editorWidth)
        .task(id: handoffNode) {
            handoffModel = state.handoffModels[handoffNode] ?? ""
            handoffCatalogue = handoffNode.isEmpty ? [] : await state.models(for: handoffNode)
        }
    }

    private func openHandoffSheet() {
        handoffNode = state.nodes.first ?? ""
        handoffModel = state.handoffModels[handoffNode] ?? ""
        handoffError = nil
        handoffSheet = true
    }

    private func persistHandoff(enabled: Bool, models: [String: String]) async {
        handoffError = await state.saveHandoff(enabled: enabled, models: models)
    }

    // MARK: 外观

    private var appearancePage: some View {
        VStack(alignment: .leading, spacing: SettingsMetrics.sectionGap) {
            SettingsGroup(title: "主题模式") {
                HStack(spacing: SettingsMetrics.rowGap) {
                    ForEach(ThemeMode.allCases) { mode in
                        let selected = appearance.mode == mode
                        Button {
                            appearance.mode = mode
                        } label: {
                            HStack(spacing: Ux.space2xs) {
                                if selected {
                                    Image(systemName: "checkmark").font(.system(size: 10, weight: .bold))
                                }
                                Text(L10n.t(mode.label)).font(.system(size: 12))
                            }
                            .padding(.horizontal, Ux.spaceSm)
                            .frame(height: 30)
                            .background(selected ? appearance.accent.opacity(0.22) : Color.secondary.opacity(0.10))
                            .clipShape(Capsule())
                        }
                        .buttonStyle(.plain)
                    }
                    Spacer()
                }
                .frame(minHeight: SettingsMetrics.rowHeight)
            }
            SettingsGroup(title: "强调色", footnote: "与手机端同一组色板；改动立即生效并保留。") {
                HStack(spacing: SettingsMetrics.rowGap + Ux.space2xs) {
                    ForEach(AccentOption.all) { option in
                        let selected = option.key == appearance.accentKey
                        Button { appearance.accentKey = option.key } label: {
                            ZStack {
                                Circle().fill(option.color).frame(width: Ux.spaceLg + 2, height: Ux.spaceLg + 2)
                                if selected {
                                    Image(systemName: "checkmark")
                                        .font(.system(size: 11, weight: .bold))
                                        .foregroundStyle(option.checkTint)
                                }
                            }
                            .overlay(
                                Circle().strokeBorder(
                                    selected ? Color.primary : Color.secondary.opacity(0.35),
                                    lineWidth: selected ? 2 : 1
                                ).frame(width: Ux.spaceXl - 2, height: Ux.spaceXl - 2)
                            )
                            .frame(width: Ux.spaceXl + 2, height: Ux.spaceXl + 2)
                        }
                        .buttonStyle(.plain)
                        .help(L10n.t(option.key))
                    }
                    Spacer()
                }
                .frame(minHeight: SettingsMetrics.rowHeight)
            }
        }
    }

    // MARK: 设备

    @State private var devicePending: DeviceRow?
    @State private var deviceNote: String?

    private var devices: some View {
        DevicesPage(
            rows: state.devices,
            pending: $devicePending,
            note: $deviceNote,
            currentName: state.creds?.deviceName ?? "",
            currentId: state.creds?.deviceId ?? ""
        ) { d in
            devicePending = d
            deviceNote = nil
        } onRefresh: {
            Task { await state.loadDevices() }
        }
        .confirmationDialog(
            devicePending.map { "退出 \($0.name.isEmpty ? $0.deviceId : $0.name)？" } ?? "退出该设备？",
            isPresented: Binding(get: { devicePending != nil }, set: { if !$0 { devicePending = nil } })
        ) {
            Button(L10n.t("确认退出"), role: .destructive) {
                guard let target = devicePending else { return }
                devicePending = nil
                Task { deviceNote = await state.revokeDevice(target.deviceId) ?? "已退出该设备" }
            }
            Button(L10n.t("取消"), role: .cancel) { devicePending = nil }
        } message: {
            Text(L10n.t("该设备会立刻断开，需要重新配对才能连回来。"))
        }
    }

    // MARK: 安全

    @State private var showPinSetup = false

    /// PIN 锁（对齐 Android 的 PinRow）：设置/修改/关闭。
    private var pinSection: some View {
        SettingsGroup(title: "PIN 锁", footnote: "冷启动与离开超过 60 秒后需要 PIN。PIN 只以哈希保存在本机。") {
            SettingsRow(title: state.pin.isEnabled ? "已开启（\(state.pin.pinLength ?? 0) 位）" : "未开启") {
                HStack(spacing: Ux.spaceXs + 2) {
                    Button(state.pin.isEnabled ? L10n.t("修改") : L10n.t("设置 PIN")) {
                        showPinSetup = true
                    }
                    .buttonStyle(.plain).foregroundStyle(.tint).font(.system(size: 12))
                    if state.pin.isEnabled {
                        Button(L10n.t("关闭")) {
                            state.pin.disable()
                            state.locked = false
                        }
                        .buttonStyle(.plain).foregroundStyle(.red).font(.system(size: 12))
                    }
                }
            }
        }
        .sheet(isPresented: $showPinSetup) { PinSetupSheet().environmentObject(state) }
    }

    // MARK: 维护

    /// Android 的 maintenance：仪表盘（看）+ 维护操作（做）。本批先落骨架和现有的上报入口，
    /// 耗电/连通性两张图下一批填。
    private var maintenance: some View {
        VStack(alignment: .leading, spacing: SettingsMetrics.sectionGap) {
            SettingsGroup(title: "仪表盘", footnote: "本机每 15 分钟采一次，保留 14 天，不上传。") {
                MaintenanceDashboardCards()
            }
            SettingsGroup(title: "维护操作", footnote: "重同步本机，或把管道日志发给 agent") {
                // 性能测试：用本机真实数据量一遍热路径，写进 perf-<时间>.log。
                SettingsRow(title: perfRunning ? "测试中…" : "性能测试") {
                    Button("运行") {
                        perfRunning = true
                        Task {
                            let r = await PerfProbe.run(state: state)
                            perfReport = r.summary
                            perfRunning = false
                        }
                    }
                    .buttonStyle(.plain).foregroundStyle(.tint).font(.system(size: 12))
                    .disabled(perfRunning)
                }
                if !perfReport.isEmpty {
                    Text(perfReport)
                        .font(.system(size: 10.5, design: .monospaced))
                        .textSelection(.enabled)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .padding(.vertical, SettingsMetrics.rowGap)
                }
                Divider().opacity(0.5)
                // 与 Android 的「发送日志」同一目的：把现场交给维护者，而不是口头描述现象。
                Text(state.diagnostics())
                    .font(.system(size: 11, design: .monospaced))
                    .textSelection(.enabled)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(.vertical, SettingsMetrics.rowGap)
                Divider().opacity(0.5)
                SettingsRow(title: "发送诊断日志") {
                    Button(state.uploadBusy ? "上传中…" : "上传") {
                        Task { uploadedLogURL = await state.uploadLog() }
                    }
                    .buttonStyle(.plain).foregroundStyle(.tint).font(.system(size: 12))
                    .disabled(state.uploadBusy)
                }
                Divider().opacity(0.5)
                // 诊断导出（判据 `macos_logging_facade` ④）：把环形缓冲 + 落盘日志合成一份自采报告，
                // 落成本机文件并在访达里选中 —— 用户不依赖网络也能把现场交出去。
                SettingsRow(title: "导出诊断") {
                    Button(L10n.t("导出")) {
                        let stamp = ISO8601DateFormatter().string(from: Date())
                            .replacingOccurrences(of: ":", with: "")
                        let dest = Log.directory.appendingPathComponent("diagnostics-\(stamp).txt")
                        try? Log.export().write(to: dest, atomically: true, encoding: .utf8)
                        exportedLogURL = dest.path
                        NSWorkspace.shared.activateFileViewerSelecting([dest])
                    }
                    .buttonStyle(.plain).foregroundStyle(.tint).font(.system(size: 12))
                }
                if let path = exportedLogURL {
                    Text("已导出：\(path)")
                        .font(.system(size: 11))
                        .foregroundStyle(.secondary)
                        .textSelection(.enabled)
                }
                Divider().opacity(0.5)
                SettingsRow(title: "打开日志文件夹") {
                    Button(L10n.t("打开")) {
                        NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath: Log.path)])
                    }
                    .buttonStyle(.plain).foregroundStyle(.tint).font(.system(size: 12))
                }
                Divider().opacity(0.5)
                SettingsRow(title: "复制状态") {
                    Button(L10n.t("复制")) {
                        NSPasteboard.general.clearContents()
                        NSPasteboard.general.setString(state.diagnostics(), forType: .string)
                    }
                    .buttonStyle(.plain).foregroundStyle(.tint).font(.system(size: 12))
                }
                if let url = uploadedLogURL {
                    Text("已上传：\(url)")
                        .font(.system(size: 11))
                        .foregroundStyle(.secondary)
                        .textSelection(.enabled)
                }
            }
            SettingsGroup(title: "调试",
                          footnote: "诊断 HUD 在窗口右上角显示可复制的 raw 快照（版本/建构号、端点、最近一次成功读数、渲染计数），默认关。") {
                SettingsRow(title: "调试 HUD") {
                    Toggle("", isOn: $state.debugHudEnabled)
                        .labelsHidden().toggleStyle(.switch)
                }
            }
        }
    }

    /// 「62% · 12.4/20.1 MB · 直连」——三个数都要有，否则看不出是卡住还是在走隧道。
    private var downloadDetail: String {
        let u = state.updater
        let pct = u.progress.map { "\(Int($0 * 100))%" } ?? "…"
        let done = ByteCountFormatter.string(fromByteCount: u.bytesDone, countStyle: .file)
        let total = u.bytesTotal > 0 ? ByteCountFormatter.string(fromByteCount: u.bytesTotal, countStyle: .file) : "?"
        return "\(pct) · \(done)/\(total) · \(u.source ?? "直连")"
    }

    // MARK: 关于

    private var about: some View {
        VStack(alignment: .leading, spacing: SettingsMetrics.sectionGap) {
            // 与 Android 的 AboutHeader 一致：标识在版本/更新/许可这些行之前。
            AboutHeader()
            SettingsGroup(title: "关于") {
                Text(L10n.t("私有、自托管的智能体通道。所有流量只经过你自己的服务器。"))
                    .font(.system(size: 12))
                    .foregroundStyle(.secondary)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .frame(minHeight: SettingsMetrics.rowHeight)
                Divider().opacity(0.5)
                // 版本 + 检查更新：Android 在关于页只留这一行（目录里也显示版本号）。
                SettingsValueRow(
                    title: "版本",
                    value: "HermesLink \(Updater.currentVersion)（build \(Updater.currentBuild)）",
                    showsDivider: true
                )
                updateRow
            }
            SettingsGroup(title: "开源许可") {
                SettingsNavRow(title: "开源许可", value: "SwiftTerm 等") { showLicenses = true }
            }
        }
        .sheet(isPresented: $showLicenses) {
            VStack(alignment: .leading, spacing: Ux.spaceXs + 2) {
                Text(L10n.t("开源许可")).font(.system(size: 15, weight: .semibold))
                ScrollView {
                    Text(Self.ossText)
                        .font(.system(size: 12))
                        .textSelection(.enabled)
                        .frame(maxWidth: .infinity, alignment: .leading)
                }
                HStack {
                    Spacer()
                    Button(L10n.t("完成")) { showLicenses = false }.keyboardShortcut(.defaultAction)
                }
            }
            .padding(Ux.spaceMd)
            .frame(width: WindowMetrics.licenseWidth, height: WindowMetrics.licenseHeight)
        }
    }

    /// 更新四态（可更新 / 下载中 / 已下载 / 失败），判据与 Android 的 `AppUpdate` 同一套：
    /// 下载中看到 百分比 + 字节 + 走的是直连还是隧道；失败能看见原因并重试（n/3）。
    /// 检查失败（`release == nil` 且 `phase == .failed`）单独一支，**绝不**落到「已是最新」——
    /// 把"网络坏了"显示成"已是最新"正是 M-380 报的现象。
    @ViewBuilder
    private var updateRow: some View {
        if let r = state.updater.release {
            SettingsRow(title: "可用", subtitle: "\(r.version)（build \(r.build)）", showsDivider: true) {
                switch state.updater.phase {
                case .downloading:
                    Text(downloadDetail)
                        .font(.system(size: 12, design: .monospaced))
                        .foregroundStyle(.secondary)
                case .ready:
                    Button(L10n.t("安装")) { Task { await state.updater.install() } }
                        .buttonStyle(.plain).foregroundStyle(.tint).font(.system(size: 12))
                case .failed:
                    Button("重试 \(max(1, state.updater.attempts))/\(state.updater.maxAttempts)") {
                        Task { await state.updater.retry() }
                    }
                    .buttonStyle(.plain).foregroundStyle(.tint).font(.system(size: 12))
                case .available, .idle:
                    Button(L10n.t("更新")) { Task { await state.updater.install() } }
                        .buttonStyle(.plain).foregroundStyle(.tint).font(.system(size: 12))
                }
            }
            if !r.notes.isEmpty {
                Text(r.notes)
                    .font(.system(size: 11))
                    .foregroundStyle(.secondary)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(.vertical, SettingsMetrics.rowGap)
            }
        } else if state.updater.phase == .failed {
            SettingsRow(title: "检查失败", showsDivider: true) {
                Button("重试 \(max(1, state.updater.attempts))/\(state.updater.maxAttempts)") {
                    Task { await state.updater.check() }
                }
                .buttonStyle(.plain).foregroundStyle(.tint).font(.system(size: 12))
            }
        } else {
            SettingsRow(title: "已是最新", showsDivider: true) { Text("·").foregroundStyle(.secondary) }
        }
        if let err = state.updater.lastError, state.updater.phase == .failed {
            Text(err).font(.system(size: 11)).foregroundStyle(.red)
        }
        SettingsRow(title: "检查更新") {
            Button(state.updater.checking ? L10n.t("检查中…") : "检查") {
                Task { await state.updater.check() }
            }
            .buttonStyle(.plain).foregroundStyle(.tint).font(.system(size: 12))
            .disabled(state.updater.checking || state.updater.installing)
        }
    }

    /// 与 Android 一样写死清单（不是运行时扫描）：这行字是给读者看的，扫描结果里全会是编译期依赖。
    /// mac 侧的实际第三方依赖只有 SwiftTerm（终端）；其余是 Apple 系统框架。
    static let ossText = """
HermesLink 使用了以下开源组件：

第三方
• SwiftTerm（Miguel de Icaza 等）—— 终端视图，MIT 许可证

系统框架（随 macOS 提供）
• SwiftUI / AppKit / WebKit / UserNotifications（Apple）
• Swift 标准库与 Foundation

SwiftTerm 许可证全文：https://github.com/migueldeicaza/SwiftTerm/blob/master/LICENSE
"""
    }

/// 设备列表页。抽成独立视图是为了能被离屏渲染核对（`--render-devices`）：
/// 这一屏以前只有"名字 + 平台"，没有机型/版本/最后在线，也没有退出按钮。
struct DevicesPage: View {
    let rows: [DeviceRow]
    @Binding var pending: DeviceRow?
    @Binding var note: String?
    /// 网关列表还没回来时，至少让用户看见「本机」是哪台（原 thisMac 页里 Android 有的那部分）。
    var currentName: String = ""
    var currentId: String = ""
    var onSignOut: (DeviceRow) -> Void
    var onRefresh: () -> Void

    var body: some View {
        SettingsGroup(title: "已连接设备", footnote: "每台设备各自配对；退出一台不影响其他设备。") {
            if !rows.contains(where: { $0.current }), !currentName.isEmpty || !currentId.isEmpty {
                VStack(alignment: .leading, spacing: Ux.space2xs - 1) {
                    HStack(spacing: Ux.spaceXs - 2) {
                        Text(currentName.isEmpty ? currentId : currentName)
                            .font(.system(size: 13, weight: .medium))
                        Text(L10n.t("本机"))
                            .font(.system(size: 10, weight: .semibold))
                            .foregroundStyle(.tint)
                    }
                    if !currentId.isEmpty {
                        Text("设备 ID \(currentId)")
                            .font(.system(size: 11, design: .monospaced))
                            .foregroundStyle(.secondary)
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(.vertical, SettingsMetrics.rowGap)
                Divider().opacity(0.5)
            }
            if rows.isEmpty {
                EmptyState(
                    title: L10n.t("读取中…"),
                    reason: L10n.t("正在从网关读取已连接设备。")
                )
            } else {
                ForEach(Array(rows.enumerated()), id: \.element.deviceId) { index, d in
                    HStack(alignment: .center, spacing: Ux.spaceXs) {
                        VStack(alignment: .leading, spacing: Ux.space2xs - 1) {
                            HStack(spacing: Ux.spaceXs - 2) {
                                Text(d.name.isEmpty ? (d.model.isEmpty ? d.deviceId : d.model) : d.name)
                                    .font(.system(size: 13, weight: .medium))
                                    .lineLimit(1)
                                if d.current {
                                    Text(L10n.t("本机"))
                                        .font(.system(size: 10, weight: .semibold))
                                        .foregroundStyle(.tint)
                                }
                            }
                            let parts = deviceParts(d)
                            if !parts.isEmpty {
                                Text(parts).font(.system(size: 11)).foregroundStyle(.secondary).lineLimit(2)
                            }
                            if let seen = ListTime.relative(d.lastSeen) {
                                Text("最后在线 \(seen)").font(.system(size: 11)).foregroundStyle(.tertiary)
                            }
                        }
                        Spacer(minLength: 8)
                        // 退出按钮要对齐**整块**信息的垂直中心，而不是第一行（owner 2026-10-30：
                        // 它贴在名字那一行，看起来是"没居中"）。HStack 默认 .center 即可，
                        // 但行内有 Spacer 时必须显式给 alignment。
                        if d.revocable {
                            Button(L10n.t("退出该设备")) { onSignOut(d) }
                                .buttonStyle(.plain).foregroundStyle(.red).font(.system(size: 12))
                                .fixedSize()
                        }
                    }
                    .padding(.vertical, SettingsMetrics.rowGap)
                    if index < rows.count - 1 { Divider().opacity(0.5) }
                }
            }
            if let note {
                Text(note).font(.system(size: 11)).foregroundStyle(.red)
            }
            Divider().opacity(0.5)
            SettingsRow(title: "设备列表") {
                Button(L10n.t("刷新")) { onRefresh() }
                    .buttonStyle(.plain).foregroundStyle(.tint).font(.system(size: 12))
            }
        }
    }

    private func deviceParts(_ d: DeviceRow) -> String {
        var parts: [String] = []
        // osVersion 已经带系统名（"Android 15" / "26.6.2" 对应 macos），再拼 platform 会变成
        // "android Android 15" —— 两端都犯过这个重影。
        let os = d.osVersion.isEmpty ? d.platform : d.osVersion
        if !os.isEmpty { parts.append(os) }
        if !d.model.isEmpty && d.model != d.name { parts.append(d.model) }
        if !d.appVersion.isEmpty { parts.append("App " + d.appVersion) }
        return parts.joined(separator: " · ")
    }
}

extension AppState {
    /// 手填直连证书指纹（sha256/base64）。与 Android 的 `directPin` 字段同一语义：
    /// 空值表示不手工覆盖，交回网关下发的指纹快照。
    func setDirectPin(_ raw: String) {
        guard var c = creds else { return }
        let pin = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        c.certPin = pin
        c.certPins = pin.isEmpty ? [] : [pin]
        do {
            try CredentialsStore.save(c)
            creds = c
            CertPin.configure(pins: c.allPins)
            Log.write("direct pin: \(pin.isEmpty ? "cleared" : "manual")")
            Task { await reconnect() }
        } catch {
            banner = "保存直连指纹失败：\(error.localizedDescription)"
        }
    }
}
