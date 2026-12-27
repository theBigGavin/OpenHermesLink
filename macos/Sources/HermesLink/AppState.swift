import Foundation
import SwiftUI
import AppKit

/// 单窗口状态：联系人、当前会话、发送、帧处理。
///
/// 与 Android 的 Link 是同一个角色，但只保留桌面需要的那部分（没有后台服务、没有通知渠道）。
@MainActor
final class AppState: ObservableObject {
    /// PIN 锁（对齐 Android `PinStore`）：只在界面层拦一道，协议与凭据都不变。
    let pin = PinStore()
    @Published var locked = false
    /// 离开前台的时间点，用于「回来后超过 60s 就重新上锁」。
    private var leftAt: Date?
    @Published var creds: Credentials?
    @Published var status: GatewayLink.Status = .offline
    @Published var contacts: [Contact] = []
    @Published var selected: String? {        // "node/profile"
        didSet {
            // 切窗：把当前窗的草稿存回 `drafts`，再把新窗自己那份恢复到输入框（#175）。
            // 规则在纯函数 `DraftBook.switching` 里，这里只取值。
            guard selected != oldValue else { return }
            let next = DraftBook.switching(from: oldValue, to: selected,
                                           currentDraft: draft, drafts: drafts)
            drafts = next.drafts
            draft = next.draft
        }
    }
    /// 最后一次打开过的会话。切到设置/终端/小应用时，SwiftUI 会拆掉中间的会话列表，
    /// 它的 selection 随之归零 —— 再点"对话"就只剩"选一个会话"的空页（owner 2026-10-30 报的
    /// "进不去"）。记住它，回到对话页时恢复。
    /// 跨文件：`AppState+Sessions` 的 `open` 会写它（W-301 拆文件后放宽 setter）。
    var lastSelected: String?
    @Published var threads: [String: [Msg]] = [:] { didSet { replyIndexCache.removeAll() } }
    var replyIndexCache: [String: [String: Msg]] = [:]   // 每会话的回复引用索引，随 threads 整体失效

    // MARK: - PIN

    /// 冷启动时若设了 PIN，就先锁住。
    func applyColdStartLock() {
        locked = pin.isEnabled
        Log.write("pin: 冷启动 locked=\(locked)")
    }

    @discardableResult
    func unlock(with input: String) -> PinStore.CheckResult {
        let r = pin.check(input)
        if r == .ok { locked = false }
        return r
    }

    func lockNow() {
        guard pin.isEnabled else { return }
        locked = true
        Log.write("pin: 手动上锁")
    }

    /// App 失去/回到前台：与 Android 的 ON_STOP/ON_START 同一规则。
    func noteResignActive() { leftAt = Date() }
    func noteBecomeActive() {
        defer { leftAt = nil }
        guard pin.isEnabled, let left = leftAt,
              Date().timeIntervalSince(left) > PinStore.relockAfter else { return }
        locked = true
        Log.write("pin: 离开 \(Int(Date().timeIntervalSince(left)))s → 重新上锁")
    }
    /// 键是 **node/profile**，不是 profile：五台节点都有一个叫 default 的会话，
    /// 只按 profile 存会让"某一台正在输入"点亮所有 default（实测过）。
    @Published var typing: [String: Bool] = [:]
    @Published var banner: String?
    @Published var nodeFilter: String?

    // MARK: - 会话当前模型（issue #21 / M-423）
    /// 每会话当前模型，来自节点 `op=runtime` 帧。键 = (node, profile)，不是裸 profile：
    /// 五台节点都有 `default`，用裸 profile 会让两个节点互相覆盖（Android `Link.kt:142-147` 同键）。
    @Published var runtimeModels: [String: RuntimeModel] = [:]
    /// socket 的订阅集合每变一次 +1（hello 发出、或 `subscribe` 真发出去）。开着的会话盯着它
    /// 重问一次 `runtime`：首次 `runtime.get` 的答案可能在订阅建立前被网关的 (node, profile)
    /// 扇出丢掉（Android A-285），订阅变化后重问让徽标自愈。
    @Published var subscriptionRevision = 0
    /// 本机发出的 `runtime.get` 台账（键 = node/profile，有上限）。诊断/判据用：
    /// "打开会话时到底问没问"必须能从读数回答，而不是靠猜。
    @Published private(set) var runtimePullLog: [String] = []

    /// 记一笔 `runtime.get`（只留最近 50 条）。setter 留在本文件，避免别处的 `private(set)` 写入歧义。
    func noteRuntimePull(_ key: String) {
        runtimePullLog.append(key)
        if runtimePullLog.count > 50 { runtimePullLog.removeFirst(runtimePullLog.count - 50) }
    }

    /// 主菜单：四个目的地。放在侧栏顶部（不是工具栏右上角的图标堆）——
    /// 桌面/平板/折叠屏的惯例是导航在左边，工具栏只放与当前页相关的动作。
    enum MainTab: String, CaseIterable, Identifiable {
        case chats, terminal, miniapps, settings
        var id: String { rawValue }
        var title: String {
            switch self {
            case .chats: return "对话"
            case .terminal: return "终端"
            case .miniapps: return "小应用"
            case .settings: return "设置"
            }
        }
        var icon: String {
            switch self {
            case .chats: return "bubble.left.and.bubble.right"
            case .terminal: return "terminal"
            case .miniapps: return "square.grid.2x2"
            case .settings: return "gearshape"
            }
        }
    }

    @Published var tab: MainTab = .chats
    // 旧的三个布尔量保留为派生值：别的代码按它们判断，改成计算属性就不用逐处改调用点。
    var showSettings: Bool {
        get { tab == .settings }
        set { tab = newValue ? .settings : .chats }
    }
    /// 聊天视图要滚到的那条消息（搜索跳转用），消费后清空。
    @Published var scrollTarget: Int64?
    let updater = Updater()
    var showMiniApps: Bool {
        get { tab == .miniapps }
        set { tab = newValue ? .miniapps : .chats }
    }
    var showTerminal: Bool {
        get { tab == .terminal }
        set { tab = newValue ? .terminal : .chats }
    }
    /// 置顶/免打扰/从列表移除（设备级偏好，与 Android 同一套语义）。
    @Published var prefs = ConversationPrefsStore.load()
    /// 上次看到的最大 seq。冷启动拿它当 since_seq，网关只补差量。
    var cursor: Int64 = 0     // 跨文件：AppState+Send 发完要推进游标
    /// 本机每个会话读到哪（重装后用它把网关的已读位补回去）。
    private var reads: [String: Int64] = [:]
    private var savePending = false
    /// 本地缓存里有内容时会话不需要先等网络（隧道上取一次历史 13s，实测）。
    private var cacheComplete = false
    @Published var miniApps: [MiniApp] = []
    @Published var devices: [DeviceRow] = []
    /// 智能交接：状态镜像（键 `node/profile`）+ 设置。开关与按节点模型的权威在网关，
    /// 这里只是最近一次读到的副本 —— 任何设备改了，`handoff.config` 帧会让所有设备跟上。
    @Published var handoff = HandoffMirror()
    @Published var handoffEnabled = false
    @Published var handoffModels: [String: String] = [:]
    /// 每窗一份草稿（键 = 会话 key `node/profile`）。旧实现只有一个 `draft` 字符串，
    /// 所有会话共用，切窗时上一窗没发出去的半句被带进新窗（owner 报的 #175）。
    /// 切窗时由 `selected.didSet` 走 `DraftBook.switching`；异步还原（失败/撤回/重发）
    /// 走 `restoreDraft(_:to:)`，两处都保持"表里记着当前窗最新草稿"这条不变式。
    /// `private(set)`：`AppState+Send` 要读目标窗的草稿判断是否为空，但只有本文件能写。
    @Published private(set) var drafts: [String: String] = [:]
    /// 当前窗正在编辑的草稿。仍是 `@Published`，`ChatView` 的 `$state.draft` 绑定照旧。
    @Published var draft: String = ""

    /// 把文本放回它所属的会话窗（发送失败还原 / 撤回 / 重发用，规则见 `DraftBook.restoring`）。
    /// 当前窗直接写 `draft`；别的窗只写 `drafts`，不把文字粘到当前窗（#364）。
    func restoreDraft(_ text: String, to key: String) {
        let next = DraftBook.restoring(text, to: key, selected: selected,
                                       currentDraft: draft, drafts: drafts)
        drafts = next.drafts
        draft = next.draft
    }

    /// 清空当前窗的草稿（发送成功后）。`draft` 与 `drafts[selected]` 一起清，
    /// 避免表里留着"已经发出去的半句"（#364 的另一半）。
    func clearDraft() {
        draft = ""
        if let selected { drafts[selected] = "" }
    }
    /// 已经上传完、等着随下一条消息发出去的附件。
    @Published var pending: [Attachment] = []
    /// 流式草稿：agent 正在生成的文字（按 node/profile）。不落库、不通知、不动预览，
    /// 与 Android 一致 —— 最终的 `op=message` 才是持久化的那条。
    /// 每个会话"已送达"的最大 seq（来自 receipt 帧），只用于气泡上的勾。
    @Published var delivered: [String: Int64] = [:]
    @Published var streamDraft: [String: String] = [:]
    /// 有一个上传（附件 / 粘贴图片）在进行。输入条上显示"上传中…"。
    @Published var uploadBusy = false
    /// 发送失败的待重发内容（失败后 draft 会被还原，但用户可能已经切走了）。
    /// 带 `key`：重发要把内容放回**失败那条所在的窗**，不能落到当前窗（#364）。
    @Published var failedSend: (text: String, attachments: [Attachment], replyTo: Msg?, key: String)?
    /// 正在回复哪条（输入框上方会显示引用条）。
    @Published var replyingTo: Msg?
    @Published var uploading = false
    /// 一次中断的附件上传（本地文件 URL + 名字），等链路恢复后从网关断点续传。
    /// 旧实现失败只弹一句 banner、附件直接丢掉 —— 就是 owner 说的"上传一阵就没了"（M-776）。
    @Published var failedUploads: [FailedUpload] = []
    /// 图片预览的本地缓存（#369）：命中就不打网关，有上限/淘汰，见 `MediaImageCache`。
    let imageCache = MediaImageCache()
    /// 后台下载台账（#374/#373）：持有在飞的下载任务与进度，与视图生命周期解耦。
    /// 与 `imageCache` 共用同一份磁盘缓存（命中即返回，不打网关）。
    let downloads: MediaDownloadCenter

    init() {
        downloads = MediaDownloadCenter(cache: imageCache)
        // 把下载台账的变化转发给 `objectWillChange` —— 视图订阅的是 `AppState`，
        // 嵌套的 `MediaDownloadCenter` 变了不会自动触发重绘，必须在这里转一处。
        downloads.onJobsChanged = { [weak self] in self?.objectWillChange.send() }
    }
    @Published var searchQuery = ""
    @Published var searchHits: [SearchHit] = []
    @Published var searching = false
    @Published var showSearch = false
    /// 调试 HUD：默认**关**（开关在设置 → 维护里）。开着时主窗口右上角显示可复制的 raw 快照。
    @Published var debugHudEnabled = false
    /// 最近一次成功读数（会话对账 / 详情读取）的时刻，epoch ms。给 HUD 与诊断用。
    @Published var lastReadAtMs: Int64?

    /// 性能探针在 CLI 模式下只要缓存、不要网络：boot() 会连接网关并按退避重试，
    /// 在无人值守的终端里会一直转（实测 --perf 就卡在这里）。缓存足够量本地热路径。
    func loadCacheForProbe() { loadCache() }

    /// 性能探针在 CLI 模式下要量一次真实往返：只解析端点、建 REST 客户端，**不建长连接**。
    /// 之前的 --perf 完全跳过网络，net_ms 永远是 0 —— 一个"七项齐全"但有一项是假零的报告。
    func prepareProbeNetwork() {
        guard let stored = CredentialsStore.load() else { return }
        CertPin.configure(pins: stored.allPins)
        // 直接用配对时记下的网关地址，**不做端点探测**：`Endpoints.resolve` 会去试每个候选
        // （隧道 + 直连 + SNI），在没有网络/被墙时能挂几分钟 —— CLI 的 --perf 就是这样卡死的。
        // 4 秒超时足够量一次局域网/公网往返，超时也是一条真实读数（net_ms 会≈4000）。
        activeBase = stored.server
        api = GatewayAPI(base: stored.server, deviceId: stored.deviceId, secret: stored.secret, timeout: 4)
        Log.write("probe: endpoint=\(stored.server)（不做探测）")
    }

    /// 性能探针用的只读出口（网络往返）。不对外提供写操作。
    var probeAPI: GatewayAPI? { api }
    var probeEndpoint: String { activeBase }

    /// 拆分后跨文件访问（AppState+Send/Handoff/Frames 都在这条链路上）。
    private(set) var api: GatewayAPI?
    /// 给小程序 Bridge 用：页面拿不到 base 与凭据，请求由这一侧代发。
    var gateway: GatewayAPI? { api }

    /// 命令行探针用：进程里只有一份 AppState，探针拿它的凭据发请求，
    /// 这样"探针通过"与"App 里能用"是同一套凭据、同一套 pin。
    static weak var current: AppState?
    static var sharedGateway: GatewayAPI? { current?.gateway }
    private var link: GatewayLink?
    /// 出站帧的传输口。真实值是 `link`；测试注入假实现以断言"确实发了 runtime.get"，
    /// 不用建真 socket（见 `RuntimeModelTests`）。
    var frameTransport: (any RuntimeFrameTransport)?
    var handoffTask: Task<Void, Never>?
    private(set) var activeBase: String = ""

    var selectedContact: Contact? {
        guard let selected else { return nil }
        return contacts.first { $0.id == selected }
    }

    // 会话列表层的读写（过滤/排序、置顶/免打扰/隐藏、选择恢复、Dock 角标）已搬到
    // `AppState+ConversationList.swift`（M-434 体量棘轮）。

    /// 标记已读：把已读位推到该会话最新一条，网关据此清掉未读（跨设备一致）。
    func noteRead(_ key: String, _ seq: Int64) {
        guard seq > (reads[key] ?? 0) else { return }
        reads[key] = seq
        scheduleSave()
    }

    /// 已读上报去重：同一个 (node, profile, seq) 只发一次。
    /// 日志里 10 分钟出现过 205 次 POST /api/v1/read，全是同一个 seq 在循环重发。

    private var reportedRead: [String: Int64] = [:]

    func reportRead(node: String, profile: String, seq: Int64) async {  // 非 private：AppState+Sessions 的 open 也要调（W-301）
        guard seq > 0 else { return }
        var n = node
        if n.isEmpty {
            // 不带 node 网关只能猜；profile 名在五个节点上重名，猜不出就 409（实测每 2 秒一次，
            // 已读位永远同步不了）。从联系人里按 profile 反查。
            let hits = contacts.filter { $0.profile == profile }
            guard hits.count == 1 else {
                Log.write("read skip: profile=\(profile) 无法确定 node（\(hits.count) 个候选）")
                return
            }
            n = hits[0].node
        }
        let key = "\(n)/\(profile)"
        guard seq > (reportedRead[key] ?? 0) else { return }
        reportedRead[key] = seq
        guard let api else { return }
        await api.reportRead(node: n, profile: profile, seq: seq)
    }

    func markRead(_ c: Contact) async {
        guard c.lastSeq > 0 else { return }
        noteRead(c.id, c.lastSeq)
        await reportRead(node: c.node, profile: c.profile, seq: c.lastSeq)
        if let i = contacts.firstIndex(where: { $0.id == c.id }) {
            contacts[i].readSeq = c.lastSeq
        }
    }

    /// 用户此刻是否真的在看这个会话。
    ///
    /// 「选中了」不足以算读过：窗口可能被别的 App 盖住（`NSApp.isActive == false`），也可能
    /// 正锁着 PIN。这两种情况下消息只是**到达**，不是**被读**，不能推进已读位 —— 那个位是
    /// 跨设备共享的，一推就把手机上的徽标一起清了。
    private func isReading(_ key: String) -> Bool {
        selected == key && NSApp.isActive && !locked
    }

    // M-442：收藏夹的合成 node（`_favorites`）不是一台机器，不该出现在节点筛选胶囊里。
    var nodes: [String] { Array(Set(contacts.filter { !$0.favorites }.map { $0.node })).sorted() }

    // MARK: - 启动

    /// 把上次的会话读回内存。这一步必须在网络请求之前完成 —— 它的意义就是"不用等网络"。
    private func loadCache() {
        // 存储换成 SQLite（按会话取页）。ThreadCache 只在 HistoryStore 里做一次性迁移。
        let (c, restored, restoredReads) = HistoryStore.loadAll()
        cursor = c
        // 历史缓存里可能已经存在"同 base+同文本"的两行（源头已修，历史还在）。
        threads = restored.mapValues { MsgThreads.deduped($0) }
        reads = restoredReads
        if !restored.isEmpty {
            Log.write("cache: restored \(restored.count) conversations, cursor=\(c)")
        }
    }

    /// 写盘去抖：每来一条消息都写一次既费磁盘也占主线程。
    func scheduleSave() {
        guard !savePending else { return }
        savePending = true
        DispatchQueue.main.asyncAfter(deadline: .now() + 2) { [weak self] in
            guard let self else { return }
            self.savePending = false
            let maxSeq = self.threads.values.flatMap { $0 }.map(\.seq).max() ?? self.cursor
            self.cursor = max(self.cursor, maxSeq)
            HistoryStore.persist(cursor: self.cursor, threads: self.threads, reads: self.reads)
            let main = self.threads["node-1/default"]?.map(\.seq).max() ?? 0
            Log.write("cache saved: cursor=\(self.cursor) convs=\(self.threads.count) main_max=\(main)")
        }
    }

    /// 手动设置直连候选（每行一个），保存后立即重连。
    ///
    /// 自动探测只在**已发布的候选**里选；网关没发布过、或者临时换了网络（公司网只通某个内网地址），
    /// 就没有任何入口能改 —— Android 一直有这两个输入框，Mac 之前没有。
    func setDirectEndpoints(_ raw: String) {
        guard var c = creds else { return }
        let list = raw.split(whereSeparator: { $0 == "," || $0 == "\n" || $0 == " " })
            .map { $0.trimmingCharacters(in: .whitespaces) }
            .filter { !$0.isEmpty }
        c.direct = list
        do {
            try CredentialsStore.save(c)
            creds = c
            Log.write("direct endpoints: \(list.count) 个（手动）")
            Task { await reconnect() }
        } catch {
            banner = "保存直连地址失败：\(error.localizedDescription)"
        }
    }

    /// 重新解析端点并重建连接（保留当前会话与缓存）。
    func reconnect() async {
        Log.write("reconnect: 重新选择端点")
        link?.stop()
        link = nil
        await connect()
    }

    private var offlineStreak = 0

    func boot() async {
        AppDelegate.shared = self
        loadCache()
        if !LaunchArgs.openChat.isEmpty {
            // 缓存里已经有这个会话就直接选中，不等网络（复现用）。
            if contacts.contains(where: { $0.id == LaunchArgs.openChat }) {
                selected = LaunchArgs.openChat
                Log.write("launch: opened \(LaunchArgs.openChat) (cached)")
            }
        }
        guard let stored = CredentialsStore.load() else { return }
        creds = stored
        await connect()
        if !LaunchArgs.openChat.isEmpty, selected != LaunchArgs.openChat,
           contacts.contains(where: { $0.id == LaunchArgs.openChat }) {
            selected = LaunchArgs.openChat
            Log.write("launch: opened \(LaunchArgs.openChat) (after connect)")
        }
    }

    func connect() async {
        guard let stored = creds else { return }
        status = .connecting
        CertPin.configure(pins: stored.allPins)
        // 指纹/直连列表以网关当下说法为准（手里的是配对时的快照）。
        let c = await CredentialsStore.refresh(stored)
        creds = c
        CertPin.configure(pins: c.allPins)
        let base = await Endpoints.resolve(c)
        activeBase = base
        Log.write("connect: endpoint=\(base) pins=\(c.allPins.count)")
        api = GatewayAPI(base: base, deviceId: c.deviceId, secret: c.secret)
        // 更新检查/下载单开一条客户端：这条路径要容忍慢链路（实测 5–30s，见
        // `Updater.transferTimeout`），而通用 API 的 30s 默认超时不跟着放长 —— 聊天请求
        // 仍要"快失败、快重试"。以前 updater 从未 bind，check() 里 `guard let api` 直接静默
        // return，界面于是恒显「已是最新」（M-380）。
        updater.bind(GatewayAPI(base: base, deviceId: c.deviceId, secret: c.secret,
                                timeout: Updater.transferTimeout))

        let l = GatewayLink(base: base, deviceId: c.deviceId, secret: c.secret, clientId: c.clientId,
                            appVersion: "swift-\(Updater.currentVersion)", sinceSeq: cursor)
        l.onStatus = { [weak self] s in
            Task { @MainActor in
                guard let self else { return }
                self.status = s
                if s == .online {
                    self.offlineStreak = 0
                    // 上线 = 握手完成、hello 随后带着订阅发出：订阅集合这一变，开着的会话要重问
                    // 一次 runtime（首次请求可能在订阅建立前被网关扇出丢掉，A-285）。
                    self.subscriptionRevision += 1
                }
                if s == .revoked { self.banner = "这台 Mac 的设备凭证已被吊销，请重新配对。" }
                // 一个端点连续三次连不上，就重新探测并换一个：日志里出现过选中的隧道地址
                // 一直挂着，而同一时刻直连只有 200ms —— 原来的实现在整个进程生命周期里
                // 都不会再选第二次。
                if s == .offline {
                    self.offlineStreak += 1
                    if self.offlineStreak >= 3 {
                        self.offlineStreak = 0
                        Task { await self.reconnect() }
                    }
                }
            }
        }
        l.onFrame = { [weak self] frame in
            Task { @MainActor in self?.handle(frame) }
        }
        l.onLog = { msg in Log.info("link", msg) }
        link = l
        frameTransport = l
        l.start()

        await refreshContacts()
        await refreshMiniApps()
        await refreshHandoffConfig()
        startHandoffReconcile()
    }

    // MARK: - 数据

    func refreshContacts() async {
        guard let api else { return }
        do {
            let rows = try await api.contacts()
            var merged = rows
            // 重装/换机后网关的 read_state 从 0 开始，本机缓存里的已读位才是真的。
            for i in merged.indices {
                let key = merged[i].id
                if let local = reads[key], local > merged[i].readSeq {
                    merged[i].readSeq = min(local, merged[i].lastSeq)
                    let p = merged[i].profile, s = merged[i].readSeq
                    Task { await self.reportRead(node: merged[i].node, profile: p, seq: s) }
                }
            }
            contacts = merged.sorted { $0.lastSeq > $1.lastSeq }
            // 交接状态以网关为准（它处理认领租约过期）；帧只是增量。
            handoff.applyContacts(contacts.map { ($0.id, $0.handoffState) })
            updateDockBadge()
            // 订阅必须在联系人到达后立刻推给网关：不带订阅 = 一条推送都收不到。
            if link?.updateSubscriptions(contacts.map { ($0.node, $0.profile) }) == true {
                // 订阅集合变了：开着的会话据此重问一次 runtime（A-285 自愈）。
                subscriptionRevision += 1
            }
            if selected == nil, let first = contacts.first {
                await open(first)
            }
            await fillGaps()
        } catch {
            banner = "读取会话失败：\(error.localizedDescription)"
        }
    }

    func refreshMiniApps() async {
        guard let api else { return }
        miniApps = (try? await api.miniApps()) ?? []
    }

    func loadDevices() async {
        guard let api else { return }
        if let r = try? await api.devices() {
            devices = r.rows
        }
    }

    /// 让某台设备下线（与 Android 的「退出该设备」同一个接口）。
    /// 只动网关上的那一行；本机凭据不受影响 —— 除非被退出的就是本机，而网关不允许这样做。
    func revokeDevice(_ id: String) async -> String? {
        guard let api else { return "未连接" }
        await api.revokeDevice(id)
        await loadDevices()
        return devices.contains(where: { $0.deviceId == id && !$0.revoked }) ? "网关没有接受这次撤销" : nil
    }

    // MARK: - 发送状态（存储属性只能留在类体里，方法在 AppState+Send.swift）

    /// 还在宽限窗口里、可以撤回的那些本地行（key = msgId）。
    @Published var withdrawable: Set<String> = []
    var sendTasks: [String: Task<Void, Never>] = [:]
    /// 发件箱的可见视图（本批只在内存里，重启即清空）。
    let outbox = OutboxCenter()
    /// 每个还在宽限窗内的 msgId 的到期时间（气泡上倒计时用）。与 `withdrawable` 同生共死：
    /// enqueue 时一起写，withdraw/fireNow/deliver 时一起清。不用 @Published —— 它的变化总伴随
    /// `withdrawable`（@Published）同一次事务，后者已触发重绘。
    var withdrawDeadline: [String: Date] = [:]

    // MARK: - 搜索

    func runSearch() async {
        let q = searchQuery.trimmingCharacters(in: .whitespacesAndNewlines)
        // 网关对 <2 字符直接 400：与其发一个注定失败的请求，不如在本地就说清楚。
        guard q.count >= 2 else { searchHits = []; return }
        searching = true
        defer { searching = false }
        do {
            searchHits = try await api?.search(query: q) ?? []
        } catch {
            banner = "搜索失败：\(error.localizedDescription)"
        }
    }

    /// 从搜索结果跳到那条消息：打开会话并把目标 seq 记下来，视图滚动过去。
    func jump(to hit: SearchHit) async {
        guard let c = contacts.first(where: { $0.node == hit.node && $0.profile == hit.profile }) else { return }
        showSearch = false
        await open(c)
        scrollTarget = hit.seq
    }

    /// 每帧的非关键副作用：合并成一次，150ms 内到达的帧只做一轮。
    /// 通知走独立线程 —— UNUserNotificationCenter 在部分状态下会阻塞调用方。
    private var sideEffectPending: Set<String> = []
    private var sideEffectTask: Task<Void, Never>?

    func enqueueSideEffects(key: String, node: String, profile: String, msg: Msg) {
        sideEffectPending.insert(key)
        guard sideEffectTask == nil else { return }
        sideEffectTask = Task { [weak self] in
            try? await Task.sleep(nanoseconds: 150_000_000)
            guard let self else { return }
            let keys = self.sideEffectPending
            self.sideEffectPending.removeAll()
            self.sideEffectTask = nil
            for key in keys {
                guard let rows = self.threads[key], let last = rows.last else { continue }
                let node = last.node, profile = last.profile
                if !last.isMine {
                    // 审批卡带「批准/拒绝」，其余带「回复」框；静音时段/免打扰在这里统一判定。
                    self.notifyIfAllowed(key: key, node: node, profile: profile, msg: last)
                    // 只有**用户此刻真的在看这个会话**才推进已读位。
                    //
                    // 这里原来对每一条到达的消息都 noteRead + 上报：网关的已读位是
                    // (node, profile) 全局一份，于是桌面端把每一句新消息都标成已读，手机上的
                    // 未读徽标被一起清掉（2026-11-03 实测：一个谁都没打开过的新会话，read_seq
                    // 直接等于它的最新一条，安卓侧徽标恒为 0/1，两道门禁因此必红）。
                    if self.isReading(key) {
                        self.noteRead(key, last.seq)
                        await self.reportRead(node: node, profile: profile, seq: last.seq)
                    }
                }
                self.typing[key] = false
                if let idx = self.contacts.firstIndex(where: { $0.id == key }) {
                    self.contacts[idx].preview = last.text
                    self.contacts[idx].lastSeq = max(self.contacts[idx].lastSeq, last.seq)
                    if !last.isMine, self.isReading(key) {
                        self.contacts[idx].readSeq = max(self.contacts[idx].readSeq, last.seq)
                    }
                    self.contacts.sort { $0.lastSeq > $1.lastSeq }
                    self.updateDockBadge()
                }
            }
        }
    }

}
