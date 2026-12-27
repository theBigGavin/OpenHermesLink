import SwiftUI
import Combine
import AppKit

/// 一个会话：消息流 + 输入框。
///
/// 这里只做「摆放 + 把视图事件转给 `ChatScroller`」。滚动位置、贴底意图、恢复校正
/// 全部在 `ChatScroll.swift` —— 那些逻辑原来是 16 个 @State + 4 个 Task 摊在这个文件里。
struct ChatView: View {
    @EnvironmentObject private var state: AppState
    @Environment(\.colorScheme) private var scheme
    let contact: Contact
    /// compact（<600dp）时列表与聊天互斥：由布局层给一个返回列表的动作；
    /// 两栏模式下为 nil，标题栏不出现返回箭头。
    var onBack: (() -> Void)? = nil
    /// M-387：宽屏时决策面板是常驻第三栏（由布局层渲染），标题栏的清单按钮改为开合那一栏，
    /// 不再弹 sheet。更窄时（false）保持原来的浮层行为。
    var decisionColumn = false
    /// 宽屏第三栏的开合状态（所有权在 `ContentView`）；浮层模式下是常量，不参与。
    @Binding var decisionPanelOpen: Bool

    private var rows: [Msg] { state.threads[contact.id] ?? [] }
    /// 打开会话那一刻的已读位（之后自己读消息会推进 readSeq，分隔线不能跟着往下跑）。
    @State private var unreadFrom: Int64 = 0
    @State private var forwarding: [Msg] = []
    @State private var showForward = false
    /// 会话详情页（点标题栏进入，与 Android 同一入口语义）。
    @State private var showDetail = false
    /// 决策面板（读 `/api/v1/decisions`，按 profile 筛选）。
    @State private var showDecisions = false
    /// 把手气泡取数用的服务端待决 decisions（打开会话/面板收起后刷新；本地卡随消息实时变化）。
    @State private var decisionPending: [DecisionItem] = []
    @StateObject private var selection = ChatSelection()
    /// 渲染窗口：只把最近这么多行交给列表。
    /// 实测跳一屏的开销随**总行数**增长（400 行 109ms / 1200 行 162ms），因为 LazyVStack 跨行跳转
    /// 要把沿途每行的估算高度换成真实高度。窗口有界 → 最坏开销有界。
    /// 「加载更早的消息」每次 +200，用户要看多远就放多远（与 Android 的按需翻页同语义）。
    private static let renderWindow = 400
    private static let renderWindowStep = 200
    @State private var renderedCount = ChatView.renderWindow
    /// 「加载更早的消息」按钮的忙碌态（与 Android 的 load-older 按钮同语义：点了才加载）。
    @State private var loadingOlder = false
    /// 标题栏里「正在输入」后面那串点的动画：静止的省略号看起来像卡住了。
    @State private var typingDots = 1
    @StateObject private var scroll = ChatScroller()

    /// 显式 init：让 `decisionPanelOpen` 可缺省（`.constant(false)`）——独立渲染本视图
    /// （离屏单测 / 预览）时不必造一个 Binding。
    init(contact: Contact, onBack: (() -> Void)? = nil, decisionColumn: Bool = false,
         decisionPanelOpen: Binding<Bool> = .constant(false)) {
        self.contact = contact
        self.onBack = onBack
        self.decisionColumn = decisionColumn
        self._decisionPanelOpen = decisionPanelOpen
    }

    private var session: ChatScroller.Session {
        .init(key: contact.id, node: contact.node, profile: contact.profile)
    }
    /// 每帧都要用到的两串装饰标记。`ChatGrouping` 是 O(n) 且带日期格式化，
    /// 以前滚动时 `visibleRowID` / `pinned` 每次都变、body 跟着重算，600 行的会话每帧都要重来一遍
    /// —— 这就是"滚动发涩、点浮动按钮卡"的直接原因。逆序模型下不再回写可见行锚点，
    /// 仍按行集合指纹缓存，行变了才重算。
    private static var rowCache: [String: [ChatListRow]] = [:]

    /// 展示模型：行集合指纹没变就复用（滚动不再触发重算）。
    /// 只把窗口内的行交给视图。
    private var visibleRows: [Msg] {
        // 两类行必须在窗口里，否则窗口化会静默吃掉已有功能：
        //   · 打开会话的位置锚点——切走再回来位置记忆失效（日志里只有"补页"看不出异常）；
        //   · 搜索跳转目标——`ChatScroller.jump` 在窗口里找不到行就什么都不做。
        // 取两者中更早的一个（seq 越小越早）。UserDefaults 读，body 频率低，代价可忽略。
        let anchor = ScrollMemory.load(node: contact.node, profile: contact.profile)?.seq ?? 0
        let target = state.scrollTarget ?? 0
        let mustInclude = [anchor, target].filter { $0 > 0 }.min() ?? 0
        return ChatListModel.renderWindow(rows, cap: renderedCount, including: mustInclude)
    }

    private func decorations(for rows: [Msg]) -> [ChatListRow] {
        let key = "\(contact.id)#\(rows.count)#\(rows.first?.id ?? "-")#\(rows.last?.id ?? "-")#\(unreadFrom)#\(renderedCount)"
        if let hit = Self.rowCache[key] { return hit }
        let fresh = ChatListModel.prepare(rows: rows, unreadFrom: unreadFrom)
        // 渲染计数（诊断用）：只在**重算渲染行**时记一次，不在每帧热路径里发请求。
        RenderProbe.record(rows: rows)
        Self.rowCache = [key: fresh]          // 只留最新一份，避免无限增长
        return fresh
    }

    private let typingTimer = Timer.publish(every: 0.5, on: .main, in: .common).autoconnect()
    private var running: Bool { state.typing[contact.id] == true }

    /// 当前模型的徽标文案（issue #21 / M-423）：runtime 主源 → `/model` 卡片兜底 → 「模型未知」。
    /// 绝不拿节点配置的默认模型冒充当前模型。
    private var modelLabel: String {
        ModelBadge.label(runtime: state.runtimeModels[contact.id], rows: rows)
    }

    var body: some View {
        let _ = Profiler.mark("ChatView.body")
        // 这两个数组**每帧只算一次**。以前它们是计算属性，而 ForEach 的闭包按行访问，
        // 每行都重算整表 → O(n²) 且每项都要解析日期：400 行的会话一次 body 要 2 秒
        //（sample 里 1910/4900 个样本落在 ChatGrouping.dayBreaks）。
        let prepared = decorations(for: visibleRows)
        return VStack(spacing: 0) {
            header
                .onAppear { captureUnreadAnchor() }
                .onDisappear { scroll.saveNow(session, rows: rows) }
            Divider()
            // 交接横幅：钉在聊天区顶部，**不是列表项** —— 列表项会随滚动跑掉，
            // 而这条提示要求用户在任何位置都能看到并处理（与 Android 的 overlay 同一位置）。
            if let b = state.handoff.banner(contact.id) {
                HandoffBannerView(
                    banner: b,
                    onStart: { Task { await state.startHandoff(node: contact.node, profile: contact.profile) } },
                    onDismiss: { state.dismissHandoff(node: contact.node, profile: contact.profile) })
                Divider()
            }
            ChatList(scroll: scroll, selection: selection, contact: contact,
                     prepared: prepared,
                     onLoadOlder: { renderedCount += ChatView.renderWindowStep })
            Divider()
            if selection.selecting {
                selectionBar
            } else {
                composer
            }
        }
        // M-386：对话页与决策面板用同一套主题背景（`ContentBackground.*` → `Ux.surface`），
        // 面板不再是被 macOS 弹层默认材质染深的那一层。判据见 `PanelBackgroundTests`。
        .background(ContentBackground.chat(scheme))
        .onReceive(typingTimer) { _ in
            typingDots = running ? (typingDots % 3 + 1) : 1
            // 流式/工作中：内容在长，贴底状态必须按实时几何重算，否则「发了消息不跟到底」。
            if running { scroll.updatePinned() }
        }
        // 气泡取数：打开会话时拉一次服务端待决 decisions（本地待决卡随 `rows` 实时算，见 `pendingCards`）。
        .task(id: contact.id) { await loadDecisionPending() }
        // issue #21 / M-423：进入会话问一次当前模型；链路上线 / 订阅集合变化时重问一次
        // （首次请求可能在订阅建立前被网关的 (node, profile) 扇出丢掉，A-285 自愈）。
        .task(id: contact.id) { state.requestRuntime(node: contact.node, profile: contact.profile) }
        .onChange(of: state.subscriptionRevision) { _, _ in
            state.requestRuntime(node: contact.node, profile: contact.profile)
        }
        // 面板里裁决/延期后收起：重新拉一次，气泡数字跟着落。
        .onChange(of: showDecisions) { _, showing in
            if !showing { Task { await loadDecisionPending() } }
        }
        // M-387：三栏模式下收起那一栏时，同样把把手气泡的待决数字刷新到最新。
        .onChange(of: decisionPanelOpen) { _, open in
            if !open { Task { await loadDecisionPending() } }
        }
        .sheet(isPresented: $showForward) {
            ForwardSheet(contacts: state.contacts, source: contact.id) { target in
                let jobs = forwarding
                forwarding = []
                Task {
                    for m in jobs { await state.forward(m, to: target) }
                    selection.clear()
                }
            }
        }
        .sheet(isPresented: $showDetail) {
            SessionDetailView(contact: contact).environmentObject(state)
        }
        .sheet(isPresented: $showDecisions) {
            // 面板与把手气泡同一合并口径：把会话里的本地待决卡一起喂进去。
            DecisionPanelView(profile: contact.profile, cards: pendingCards).environmentObject(state)
        }
    }

    /// 本地已知的待决审批/选择卡（未答的审批/选择卡），来自本会话消息。
    private var pendingCards: [PendingCard] { PendingCard.from(rows) }

    /// 把手气泡数字：服务端待决 decisions + 本地待决卡，数「待决」行数（0 = 隐藏）。
    private var decisionBadgeCount: Int {
        DecisionPanelMerge.pendingCount(decisions: decisionPending, cards: pendingCards,
                                        profile: contact.profile)
    }

    private func loadDecisionPending() async {
        guard let api = state.gateway else { decisionPending = []; return }
        decisionPending = (try? await api.decisions(profile: contact.profile, status: "pending")) ?? []
    }

    /// 多选工具条：与 Android 的底部操作条对应（转发 / 删除 / 完成）。
    private var selectionBar: some View {
        HStack(spacing: Ux.spaceSm) {
            Text("已选 \(selection.selected.count) 条").font(.system(size: Ux.labelSp)).foregroundStyle(.secondary)
            Spacer()
            Button(L10n.t("转发")) {
                forwarding = rows.filter { selection.selected.contains($0.id) }
                showForward = true
            }
            .disabled(selection.selected.isEmpty)
            Button(L10n.t("删除"), role: .destructive) {
                let victims = BatchDelete.victims(rows: rows, selected: selection.selected)
                Task {
                    for m in victims { await state.delete(m) }
                    selection.clear()
                }
            }
            .disabled(!rows.contains { selection.selected.contains($0.id) && $0.isMine })
            Button(L10n.t("完成")) { selection.clear() }
        }
    }

    private func captureUnreadAnchor() {
        if unreadFrom == 0, contact.readSeq > 0, contact.readSeq < contact.lastSeq {
            unreadFrom = contact.readSeq + 1
        }
    }

    private var header: some View {
        HStack(spacing: Ux.spaceSm - 2) {
            if let onBack {
                Button(action: onBack) {
                    Image(systemName: "chevron.left")
                        .font(.system(size: Ux.labelSp, weight: .semibold))
                }
                .buttonStyle(.plain)
                .help(L10n.t("返回会话列表"))
                .accessibilityLabel(L10n.t("返回会话列表"))
            }
            Button { showDetail = true } label: {
            VStack(alignment: .leading, spacing: 1) {
                // 与 Android 的 `Contact.displayTitle` 同一规则：没有自定义标题就是 `node · profile`。
                // 只写 profile 时，五台节点各有一个 `default`，标题栏看不出是哪一个（owner 2026-10-30）。
                // M-442：收藏夹用 owner 可辨的名字（如「收藏夹」），不印合成的 node id。
                Text(contact.displayTitle)
                    .font(.title3).bold()
                // 「正在输入」和 Android 一样放在标题栏，不占气泡列表的一行 ——
                // 放在列表末尾时它会被当成"最后一条消息"，跟随滚动也会停在它前面
                //（owner 2026-10-30：位置不一致，还影响到底）。
                if running {
                    Text(L10n.t("正在输入") + String(repeating: ".", count: typingDots))
                        .font(.caption).foregroundStyle(Color.accentColor)
                } else if contact.favorites {
                    // 没有节点就没有在线态可报：说明它是什么，而不是编一个"离线"。
                    Text(L10n.t("本地收藏 · 不经过节点"))
                        .font(.caption).foregroundStyle(.secondary)
                } else {
                    HStack(spacing: Ux.space2xs) {
                        Text(contact.node)
                            .font(.caption).foregroundStyle(.secondary)
                        StateChip(text: ContactStatus.label(contact.nodeState,
                                                             lastActiveAt: contact.lastActiveAt,
                                                             localize: L10n.t),
                                  tone: ContactStatus.tone(contact.nodeState))
                        // 当前模型（issue #21 / M-423）：runtime 主源 → `/model` 卡片兜底 →
                        // 「模型未知」。与 Android 消息视口顶部浮层同一数据源，两端读同一个值。
                        Text(modelLabel)
                            .font(.caption).foregroundStyle(.secondary)
                            .lineLimit(1)
                            .truncationMode(.middle)
                            .accessibilityLabel(L10n.t("当前模型"))
                    }
                }
            }
            }
            .buttonStyle(.plain)
            .help(L10n.t("会话详情"))
            Spacer()
            Button {
                if decisionColumn { decisionPanelOpen.toggle() } else { showDecisions = true }
            } label: {
                Image(systemName: "checklist")
                    // 待决策气泡（M-385）：数字=待决条数（服务端 pending + 本地待决卡，与面板同一处）；
                    // 0 条不显示（`badgeText` 返回 nil）。
                    .overlay(alignment: .topTrailing) {
                        if let text = DecisionPanelMerge.badgeText(decisionBadgeCount) {
                            DecisionBadge(text: text)
                        }
                    }
            }
            .buttonStyle(.plain)
            .help(L10n.t("决策面板"))
            .accessibilityLabel(L10n.t("决策面板"))
            if running {
                Button(L10n.t("停止")) { Task { await state.stopTurn() } }
                    .foregroundStyle(Ux.danger(scheme))
            }
            // 「重新读取」原来放在标题栏，与主界面那个刷新按钮重复；Android 没有这个按钮。
            // 需要时走菜单「会话 → 重新读取当前会话」。
        }
        .padding(.horizontal, Ux.spaceMd).padding(.vertical, Ux.spaceSm - 2)
    }

    private var composer: some View {
        VStack(alignment: .leading, spacing: Ux.spaceSm / 2) {
            if state.failedSend != nil {
                HStack(spacing: Ux.spaceXs) {
                    Image(systemName: "exclamationmark.triangle.fill").foregroundStyle(Ux.attention(scheme))
                    Text(L10n.t("上一条发送失败")).font(.caption)
                    Spacer()
                    Button(L10n.t("重发")) { Task { await state.retryFailed() } }
                        .buttonStyle(.borderless)
                        .font(.caption)
                    Button { state.failedSend = nil } label: { Image(systemName: "xmark.circle.fill") }
                        .buttonStyle(.plain)
                }
                .padding(.horizontal, Ux.spaceSm).padding(.top, Ux.spaceXs)
            }
            if let target = state.replyingTo {
                HStack(spacing: Ux.spaceSm / 2) {
                    Rectangle().fill(Color.accentColor).frame(width: Ux.hairline * 2, height: Ux.spaceLg + 2)
                    VStack(alignment: .leading, spacing: 1) {
                        Text(target.isMine ? "回复自己" : "回复 \(target.node)")
                            .font(.caption2).foregroundStyle(.secondary)
                        Text(MarkdownParser.plain(target.text)).font(.caption).lineLimit(1)
                    }
                    Spacer()
                    Button { state.replyingTo = nil } label: { Image(systemName: "xmark.circle.fill") }
                        .buttonStyle(.plain)
                }
                .padding(.horizontal, Ux.spaceSm).padding(.top, Ux.spaceXs)
            }
            if !state.pending.isEmpty || state.uploading {
                HStack(spacing: Ux.spaceSm / 2) {
                    ForEach(state.pending) { a in
                        HStack(spacing: Ux.space2xs) {
                            Image(systemName: "paperclip")
                            Text(a.name).lineLimit(1)
                            Button {
                                state.pending.removeAll { $0.mediaId == a.mediaId }
                            } label: { Image(systemName: "xmark.circle.fill") }
                                .buttonStyle(.plain)
                        }
                        .font(.caption)
                        .padding(.horizontal, Ux.spaceXs).padding(.vertical, Ux.space2xs - 1)
                        .background(Color.secondary.opacity(0.12))
                        .clipShape(Capsule())
                    }
                    if state.uploading {
                        ProgressView().controlSize(.small)
                        Text(L10n.t("上传中…")).font(.caption).foregroundStyle(.secondary)
                    }
                    Spacer()
                }
                .padding(.horizontal, Ux.spaceSm).padding(.top, Ux.spaceXs)
            }
        HStack(alignment: .center, spacing: Ux.spaceXs) {
            // 顺序由 `ComposerLayout.order` 决定（输入框 → 附件 → 发送，与 Android 同序），
            // 不在这里手写三个兄弟视图的顺序。
            ForEach(ComposerLayout.order, id: \.self) { control in
                switch control {
                case .field: composerField
                case .attach: composerAttach
                case .send: composerSend
                }
            }
        }
        .padding(Ux.spaceSm)
        }
    }

    /// 输入框：`NSTextView` 套 `NSScrollView`（M-432）——回车在光标处换行、选区可替换、
    /// 超过 4 行自身滚动。默认 56pt（= Android Material OutlinedTextField 默认 56dp），
    /// 高度封顶在 `ComposerLayout.maxLines` 行，两个上限同源于 `ComposerLayout`。
    private var composerField: some View {
        ComposerTextView(
            text: $state.draft,
            placeholder: "发消息…",
            font: NSFont.preferredFont(forTextStyle: .body),
            // ⌘Return 发送（Return / Shift+Return / Option+Return 换行，与 Android 一致）。
            onSend: { Task { await state.send() } },
            // 粘贴板里有图/文件就上传成附件；纯文本在光标处粘贴（超上限会截断并提示，M-1108）。
            onPasteFiles: { Task { await state.pasteImage() } },
            // 纯文本粘贴超过输入上限被截断：提示用户丢了多少，不静默丢（M-1108）。
            onPasteTruncated: { dropped in
                state.banner = "粘贴内容超过 \(ComposerPaste.maxCharacters) 字上限，已截断（丢弃 \(dropped) 字）"
            })
            .frame(maxWidth: .infinity)
            .background(Ux.surface(scheme))
            .clipShape(RoundedRectangle(cornerRadius: Ux.radiusField))
            .overlay(RoundedRectangle(cornerRadius: Ux.radiusField).stroke(Ux.outlineVariant(scheme)))
            // 与气泡同一个做法：给容器一个固定 identifier，AX 才能量到输入框而不是文字行高。
            .accessibilityElement(children: .contain)
            .accessibilityIdentifier(ComposerLayout.fieldAccessibilityIdentifier)
    }

    private var composerAttach: some View {
        Button {
            Task { await state.attach() }
        } label: { Image(systemName: "paperclip") }
            .help(L10n.t("添加附件"))
    }

    private var composerSend: some View {
        Button {
            Task { await state.send() }
        } label: { Image(systemName: "paperplane.fill") }
            .disabled(state.draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
    }
}

struct MessageRow: View {
    let msg: Msg
    /// 被引用的那条（找不到时显示占位，而不是消失）。
    var quote: Msg?
    var delivered = false
    /// 气泡上限（列宽 × 0.82 − 24），由列表从注入的正文列宽算好后传进来。
    var maxWidth = ChatMetrics.bubbleMaxWidth(columnWidth: AdaptiveLayout.columnWidth(nil))
    /// A-383：整段会话里全部图片附件（跨消息，按时间顺序）。点开大图后左右切换在这串里走。
    /// 为空时回退到「本消息内的图片」（`imageAttachments`），独立渲染这条行时行为不回归。
    var imageGroup: [Attachment] = []
    var selecting = false
    var isSelected = false
    /// 是否显示时间戳：只有"组末"（换说话人 / 跨天 / 最后一条）为 true。
    /// 组内不画时间 —— 与 Android 的 ChatGrouping 同一条规则。
    var showsStamp = true
    /// 宽限窗内这条消息的到期时间；非 nil 时气泡右下角显示剩余秒数。只对"自己的、还没发出"的行有值。
    var withdrawDeadline: Date? = nil
    /// 会话当前模型的实时值（`op=runtime`）。只被模型选择卡用：让卡片里的「当前：」显示节点
    /// 此刻的会话模型，而不是生成卡片那一刻的快照（M-423，卡片为空时截图为「当前：—」）。
    var liveModel: (provider: String, model: String)? = nil
    var onToggleSelect: (() -> Void)? = nil

    static func sameDay(_ a: String?, _ b: String?) -> Bool {
        guard let da = date(a), let db = date(b) else { return a == b }
        return Calendar.current.isDate(da, inSameDayAs: db)
    }

    static func dayLabel(_ raw: String?) -> String {
        guard let d = date(raw) else { return "" }
        return dayFmt.string(from: d)
    }

    /// 解析 `at`。**不许在这里 new 格式化器**：这个函数每次 body 求值会被每行调用一次，
    /// 而 `ISO8601DateFormatter()` 的初始化要走 ICU（`udat_open`），几百微秒一次 —— 700 行
    /// 足够让主线程转圈。两个静态实例覆盖「带小数秒」与「不带」两种线上形状。
    static func date(_ raw: String?) -> Date? { WireDate.parse(raw) }

    static let monthDayFmt: DateFormatter = {
        let f = DateFormatter()
        f.dateFormat = "MM-dd"
        return f
    }()

    static let dayFmt: DateFormatter = {
        let f = DateFormatter()
        f.dateFormat = "yyyy年M月d日"
        return f
    }()
    let onAnswer: (String) -> Void
    /// 卡片提交：返回错误文案（nil = 成功）。
    var onResolveCard: (Msg, String) async -> String? = { _, _ in nil }

    static let iso = ISO8601DateFormatter()
    static let clockFmt: DateFormatter = {
        let f = DateFormatter()
        f.dateFormat = "HH:mm"
        return f
    }()

    /// 气泡上的时间戳，规则与 Android `messageTimestamp` 一致：
    /// 今天「HH:mm」，昨天「昨天 HH:mm」，更早「MM-dd HH:mm」。
    /// 只显示 HH:mm 的版本会让人翻历史时分不清"今天 09:12"还是"三天前 09:12"。
    static func clock(_ raw: String?) -> String? {
        guard let raw, !raw.isEmpty, let d = date(raw) else { return nil }
        let cal = Calendar.current
        let hm = clockFmt.string(from: d)
        if cal.isDateInToday(d) { return hm }
        if cal.isDateInYesterday(d) { return "昨天 " + hm }
        return monthDayFmt.string(from: d) + " " + hm
    }

    /// 纯文本消息按文字宽度收缩；带块级结构（代码块/表格/标题/列表）的一律用满宽，
    /// 因为那些块本来就是横向铺开的。footer（时间 + 撤回倒计时 + 状态）也算进自然宽度，
    /// 否则「好的」这类短文本会把 footer 挤出气泡。
    private var naturalWidth: CGFloat? {
        BubbleWidth.naturalWidth(
            rawText: msg.text,
            deleted: msg.deleted,
            isCard: msg.isCard,
            hasBlockMarkup: hasBlockMarkup,
            showsStamp: showsStamp,
            stamp: MessageRow.clock(msg.at),
            isMine: msg.isMine,
            withdrawSeconds: WithdrawPolicy.remainingSeconds(deadline: withdrawDeadline, now: Date()),
            maxWidth: maxWidth
        )
    }

    private var hasBlockMarkup: Bool {
        msg.text.split(separator: "\n").contains { line in
            let l = line.trimmingCharacters(in: .whitespaces)
            return l.hasPrefix("#") || l.hasPrefix("- ") || l.hasPrefix("* ") || l.first?.isNumber == true && l.contains(". ")
        }
    }

    /// 这条消息里的图片附件，顺序与消息里一致 —— 点开大图后左右切换就在这串里走（#367）。
    private var imageAttachments: [Attachment] { msg.attachments.filter { $0.isImage } }

    /// 点开大图后左右切换的真正图组（A-383）：整段会话的图优先，拿不到时退回本消息内的图。
    private var pagingImages: [Attachment] {
        imageGroup.isEmpty ? imageAttachments : imageGroup
    }

    var body: some View {
        let _ = Profiler.mark("MessageRow.body")
        AppBubble(fromMe: msg.isMine, maxWidth: maxWidth, fixedWidth: naturalWidth,
                  selected: isSelected,
                  contentPadding: ChatMetrics.bubblePadding,
                  startSlot: selecting && !msg.isMine ? AnyView(checkmark) : nil,
                  endSlot: selecting && msg.isMine ? AnyView(checkmark) : nil) {
            VStack(alignment: .leading, spacing: Ux.spaceSm / 2) {
                if let quote {
                    quoteHeader(quote)
                } else if msg.replyTo != nil {
                    quoteHeader(nil)
                }
                ForEach(msg.attachments) { a in
                    AttachmentView(attachment: a, siblings: pagingImages)
                }
                if msg.deleted {
                    Text("消息已删除")
                        .font(.system(size: Ux.labelSp))
                        .italic()
                        .foregroundStyle(.secondary)
                } else if !msg.text.isEmpty {
                    MarkdownText(source: msg.text)
                        .textSelection(.enabled)
                        .frame(maxWidth: .infinity, alignment: .leading)
                }
                if msg.isCard {
                    // 卡片有四种 subkind（审批/模型/选择/斜杠确认），渲染走 InteractiveCardView；
                    // 原来这里四个固定按钮，模型卡和选择卡点了也是错的 value。
                    InteractiveCardView(msg: msg, liveModel: liveModel) { value in
                        await onResolveCard(msg, value)
                    }
                }
            }
        } footer: {
            // 时间 + 状态在气泡内右下角（Android 的 footer 槽）。放在气泡外会让每行多出一条
            // 独立文字行，行距看着忽大忽小 —— 截图里"气泡乱跳"的一半来源就是这个。
            if showsStamp || msg.isMine {
                HStack(spacing: BubbleWidth.footerSpacing) {
                    Spacer(minLength: 0)
                    // 宽限窗内的撤回倒计时：与 Android 的倒计时同语义，秒数由 TimelineView 每秒自刷。
                    // 只对"自己的、还没发出"的行显示 —— 发出/撤回后 withdrawDeadline 变 nil，芯片消失。
                    if let deadline = withdrawDeadline {
                        TimelineView(.periodic(from: .now, by: 1)) { context in
                            let s = WithdrawPolicy.remainingSeconds(deadline: deadline, now: context.date) ?? 0
                            HStack(spacing: BubbleWidth.withdrawSpacing) {
                                Image(systemName: "clock.arrow.circlepath").font(.system(size: BubbleWidth.withdrawIconSize))
                                Text("\(s)s").font(.system(size: BubbleWidth.withdrawSize, weight: .medium))
                            }
                            .foregroundStyle(Color.accentColor)
                        }
                        .help(L10n.t("撤回"))
                    }
                    if showsStamp, let stamp = MessageRow.clock(msg.at) {
                        Text(stamp).font(.system(size: BubbleWidth.stampSize)).foregroundStyle(.secondary)
                            .lineLimit(1).fixedSize(horizontal: true, vertical: false)
                    }
                    if msg.isMine {
                        Image(systemName: msg.seq <= 0 ? "clock" : (delivered ? "checkmark.circle" : "checkmark"))
                            .font(.system(size: BubbleWidth.statusIconSize))
                            .foregroundStyle(.secondary)
                    }
                }
            }
        }
    }

    private var checkmark: some View {
        Button { onToggleSelect?() } label: {
            Image(systemName: isSelected ? "checkmark.circle.fill" : "circle")
                .font(.system(size: Ux.titleSp))
                .foregroundStyle(isSelected ? Color.accentColor : Color.secondary)
        }
        .buttonStyle(.plain)
    }

    /// 引用块：竖线 + 作者 + 原文两行，贴在气泡顶部。
    @ViewBuilder
    private func quoteHeader(_ q: Msg?) -> some View {
        HStack(spacing: Ux.spaceSm / 2) {
            RoundedRectangle(cornerRadius: 1).fill(Color.accentColor.opacity(0.55)).frame(width: Ux.hairline * 2)
            VStack(alignment: .leading, spacing: 1) {
                Text(q.map { $0.isMine ? "你" : $0.node } ?? "原消息")
                    .font(.system(size: Ux.labelSp - 2, weight: .semibold)).foregroundStyle(.secondary)
                Text(q.map { MarkdownParser.plain($0.text) } ?? "（找不到原消息）")
                    .font(.system(size: Ux.labelSp - 1)).lineLimit(2).foregroundStyle(.secondary)
            }
        }
    }
}

/// 一个附件：图片显示缩略图（点开大图），其它显示文件名。
///
/// 图片缩略图走 `MediaThumbnail`（本地缓存优先、后台下载，见 #369/#374）—— 不再用直接吃签名直链的
/// `AsyncImage`（那样每滚动一次就重下一次）。
struct AttachmentView: View {
    @EnvironmentObject private var state: AppState
    let attachment: Attachment
    /// 左右切换的图组（A-383）：整段会话的图片附件（跨消息）。空则由调用处退回本消息内的图。
    let siblings: [Attachment]
    @State private var showLarge = false
    /// 文本附件：在 App 内读（Markdown 格式化 / 代码高亮 / 行号），而不是丢给系统。
    @State private var showText = false

    var body: some View {
        Group {
            if attachment.isImage {
                MediaThumbnail(mediaId: attachment.mediaId)
                    .frame(maxWidth: 260, maxHeight: 260)
                    .clipShape(RoundedRectangle(cornerRadius: Ux.radiusField))
                    .contentShape(Rectangle())
                    .onTapGesture { showLarge = true }
                    .sheet(isPresented: $showLarge) {
                        let group = siblings.isEmpty ? [attachment] : siblings
                        LargeImageView(items: group,
                                       startIndex: group.firstIndex { $0.mediaId == attachment.mediaId } ?? 0)
                            .environmentObject(state)
                    }
            } else {
                Button {
                    if isText {
                        showText = true
                    } else {
                        state.openExternally(attachment)
                    }
                } label: {
                    chip(icon: isText ? "doc.text" : "paperclip")
                }
                .buttonStyle(.plain)
                .task {
                    // M-457：一出现就后台下载（离开聊天窗口/滚动不打断），进度与失败由同一份
                    // 台账报出；重进 `.task` 再跑时合并到在飞的那一份，不重复下载。
                    if !isText { _ = await state.attachmentFile(attachment) }
                }
                .sheet(isPresented: $showText) {
                    TextAttachmentSheet(attachment: attachment).environmentObject(state)
                }
            }
        }
    }

    private var isText: Bool { textKindOf(name: attachment.name, mime: nil) != nil }
    private var job: MediaDownload? { state.attachmentJob(attachment) }

    /// 非图片附件的气泡：下载中 = 进度条 + 百分比（真实字节读数）；失败 = 原因（点按重试）；
    /// 否则 = 图标 + 文件名。
    @ViewBuilder
    private func chip(icon: String) -> some View {
        HStack(spacing: Ux.space2xs) {
            if let progress = job?.progress {
                if let fraction = progress.fraction {
                    ProgressView(value: fraction).controlSize(.small)
                        .frame(width: ChatMetrics.attachmentProgressWidth)
                    Text("\(Int((fraction * 100).rounded()))%")
                } else {
                    ProgressView().controlSize(.small)
                    Text(StorageAdmin.humanBytes(progress.received))
                }
            } else if let failure = job?.failure {
                Image(systemName: "exclamationmark.triangle")
                Text(failure.reason).lineLimit(1)
            } else {
                Image(systemName: icon)
                Text(attachment.name).lineLimit(1)
            }
        }
        .font(.caption)
        .padding(.horizontal, Ux.spaceXs).padding(.vertical, Ux.space2xs - 1)
        .background(Color.secondary.opacity(0.15))
        .clipShape(RoundedRectangle(cornerRadius: Ux.radiusField))
    }
}

/// 大图预览：左右切换（#367）、按原图渲染 + 多方向拖动看全貌（#368）、缓存优先（#369）。
///
/// 清晰与全貌用 `NSImage` 按原图画，缩放走布局尺寸（不是 `scaleEffect` 拉伸已栅格化的层），
/// 偏移由 `PreviewPannable` 夹到内容比视口大出的那一半；字节走 `state.imageBytes`（缓存优先）。
struct LargeImageView: View {
    /// 可切换的图片列表（顺序与消息里的排列一致）。
    let items: [Attachment]
    @EnvironmentObject private var state: AppState
    @Environment(\.dismiss) private var dismiss
    @State private var index: Int
    @State private var data: Data?
    @State private var loading = false
    @State private var scale: CGFloat = 1
    @State private var offset: CGSize = .zero
    /// 上一帧的拖动累计位移，用来算增量（M-443 累加式平移）。
    @State private var dragTranslation: CGSize = .zero
    /// 本次捏合开始时的缩放；`MagnificationGesture` 的 value 是相对手势起点的倍数（M-443）。
    @State private var pinchScale: CGFloat = 1

    init(items: [Attachment], startIndex: Int) {
        self.items = items
        _index = State(initialValue: items.isEmpty ? 0 : min(max(0, startIndex), items.count - 1))
    }

    private var image: NSImage? { data.flatMap { NSImage(data: $0) } }
    private var imageSize: CGSize { image?.size ?? .zero }

    var body: some View {
        VStack(spacing: 0) {
            HStack(spacing: Ux.spaceSm) {
                Text(items.indices.contains(index) ? items[index].name : "")
                    .font(Ux.title.font).lineLimit(1)
                if items.count > 1 {
                    Text("\(index + 1)/\(items.count)").font(Ux.label.font).foregroundStyle(.secondary)
                }
                Spacer()
                Button { go(-1) } label: { Image(systemName: "chevron.left") }
                    .disabled(PreviewPaging.step(from: index, by: -1, count: items.count) == nil)
                    .keyboardShortcut(.leftArrow, modifiers: [])
                Button { go(1) } label: { Image(systemName: "chevron.right") }
                    .disabled(PreviewPaging.step(from: index, by: 1, count: items.count) == nil)
                    .keyboardShortcut(.rightArrow, modifiers: [])
                Button("关闭") { dismiss() }.keyboardShortcut(.escape)
            }
            .padding(Ux.spaceSm)
            Divider()
            canvas
        }
        .frame(minWidth: 700, minHeight: 560)
        .task(id: index) { await load() }
    }

    private var canvas: some View {
        GeometryReader { geo in
            let size = PreviewPannable.contentSize(image: imageSize, viewport: geo.size, scale: scale)
            ZStack {
                if let image {
                    Image(nsImage: image).resizable().interpolation(.high)
                        .frame(width: size.width, height: size.height)
                        .offset(offset)
                } else if currentProgress != nil || loading {
                    downloadStatus
                } else if let failure = currentJob?.failure {
                    failureStatus(failure)
                } else {
                    Text(L10n.t("图片加载失败")).foregroundStyle(.secondary)
                }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .clipped()
            .contentShape(Rectangle())
            // A-383：拖动既是"放大后平移看全貌"（#368），也是"左右滑动切换整组图"。
            // 未放大（scale=1）时横向滑动过阈值 → 翻页；放大后只平移、不误翻页。
            // M-443：平移必须**累加**（offset += 本次增量），否则松手再拖会弹回中心、一次拖动最多
            // 移动一屏 → 高倍放大时四边拖不到。增量 = 本帧 translation − 上一帧 translation。
            .gesture(DragGesture()
                .onChanged { value in
                    let delta = CGSize(width: value.translation.width - dragTranslation.width,
                                       height: value.translation.height - dragTranslation.height)
                    offset = PreviewPannable.panned(current: offset, delta: delta,
                                                    image: imageSize, viewport: geo.size, scale: scale)
                    dragTranslation = value.translation
                }
                .onEnded { value in
                    dragTranslation = .zero
                    if scale <= 1, let delta = PreviewSwipe.step(translation: value.translation) { go(delta) }
                })
            // M-443：缩放也要累加 —— value 相对本次手势起点，直接当 scale 会在松开后再捏时从 1 重来。
            .simultaneousGesture(MagnificationGesture()
                .onChanged { value in
                    scale = PreviewPannable.zoomed(from: pinchScale, magnification: value)
                    offset = PreviewPannable.clamp(offset, image: imageSize, viewport: geo.size, scale: scale)
                }
                .onEnded { _ in pinchScale = scale })
            .onTapGesture(count: 2) {
                scale = scale > 1 ? 1 : 2
                offset = .zero
                pinchScale = scale
            }
        }
    }

    private func go(_ delta: Int) {
        if let next = PreviewPaging.step(from: index, by: delta, count: items.count) { index = next }
    }

    private var mediaId: String? { items.indices.contains(index) ? items[index].mediaId : nil }
    private var currentJob: MediaDownload? { mediaId.flatMap { state.mediaJob($0) } }
    private var currentProgress: DownloadProgress? { currentJob?.progress }

    /// 加载中：进度条 + 百分比 + 预计剩余（#373）——不再只有一个转圈。
    @ViewBuilder
    private var downloadStatus: some View {
        VStack(spacing: Ux.spaceSm) {
            if let frac = currentProgress?.fraction {
                ProgressView(value: frac)
                Text("\(Int((frac * 100).rounded()))%")
                    .font(Ux.label.font).foregroundStyle(.secondary)
            } else {
                ProgressView()
            }
            if let eta = currentProgress?.remainingSeconds {
                Text("还剩约 \(Int(eta.rounded())) 秒")
                    .font(Ux.label.font).foregroundStyle(.secondary)
            }
        }
    }

    /// 加载失败：说出原因（HTTP 码/超时/离线/磁盘/取消），可重试（#373）。
    @ViewBuilder
    private func failureStatus(_ failure: DownloadFailure) -> some View {
        VStack(spacing: Ux.spaceSm) {
            Image(systemName: "exclamationmark.triangle")
            Text(failure.reason).foregroundStyle(.secondary)
            if failure.isRetryable {
                Button(L10n.t("重试")) { Task { await load() } }
            }
        }
    }

    private func load() async {
        data = nil
        loading = true
        scale = 1
        offset = .zero
        dragTranslation = .zero
        pinchScale = 1
        if items.indices.contains(index) {
            data = await state.imageBytes(items[index].mediaId)
        }
        loading = false
    }
}

/// 交接横幅。位置、文案与按钮可见性全部来自 `HandoffBanner.make`（纯函数，单测直接断言），
/// 这里只负责摆放 —— 逻辑和界面分开，才能在没有屏幕录制权限时用 `--selftest --handoff` 验。
struct HandoffBannerView: View {
    let banner: HandoffBanner
    @Environment(\.colorScheme) private var scheme
    var onStart: () -> Void = {}
    var onDismiss: () -> Void = {}
    /// 离屏渲染（ImageRenderer）画不出 `.borderless` 按钮，会画成一个红圈斜杠占位图 ——
    /// 截图核对文案时用这个开关把按钮降级成同样字号的文字（真机上永远是按钮）。
    var preview: Bool = false

    var body: some View {
        HStack(alignment: .center, spacing: Ux.spaceXs) {
            Image(systemName: "exclamationmark.triangle.fill")
                .font(.system(size: Ux.labelSp))
                .foregroundStyle(Ux.attention(scheme))
            VStack(alignment: .leading, spacing: 1) {
                Text(banner.text)
                    .font(.system(size: Ux.labelSp - 1, weight: .medium))
                    .fixedSize(horizontal: false, vertical: true)
                if let detail = banner.detail {
                    Text(detail)
                        .font(.system(size: Ux.labelSp - 2))
                        .foregroundStyle(.secondary)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
            Spacer(minLength: Ux.spaceSm / 2)
            if banner.canStart { action(L10n.t("立即交接"), semibold: true, run: onStart) }
            if banner.canTakeover { action(L10n.t("继续交接"), semibold: true, run: onStart) }
            if banner.canDismiss { action(L10n.t("知道了"), semibold: false, run: onDismiss) }
        }
        .padding(.horizontal, Ux.spaceSm - 2)
        .padding(.vertical, Ux.spaceSm / 2)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Ux.attention(scheme).opacity(0.12))
    }

    @ViewBuilder
    private func action(_ title: String, semibold: Bool, run: @escaping () -> Void) -> some View {
        if preview {
            Text(title)
                .font(.system(size: Ux.labelSp - 1, weight: semibold ? .semibold : .regular))
                .foregroundStyle(semibold ? Color.accentColor : Color.secondary)
        } else {
            Button(title, action: run)
                .buttonStyle(.borderless)
                .font(.system(size: Ux.labelSp - 1, weight: semibold ? .semibold : .regular))
                .foregroundStyle(semibold ? Color.accentColor : Color.secondary)
        }
    }
}



