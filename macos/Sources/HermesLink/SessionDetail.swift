import SwiftUI

// 会话详情页（mac）：身份 / 状态 / 动作 / 附件四桶 + 分页。
//
// 判据与 Android 同源同口径：四块字段全部来自网关**唯一**的聚合端点
// `GET /api/v1/chats/{node}/{profile}`（见 gw/tests/chat_detail_test.py），分页来自
// `GET …/attachments?bucket=&cursor=`。mac 端不另写分类 / 身份键：桶只显示服务端给的
// 四桶，翻页只按网关给的 `next` 游标走。
//
// 动作（切换模型 / 交接 / 取证）复用已有机制，且**都必须二次确认**——第一次点击只挂起，
// 确认后才执行（`SessionActionGate`，单测卡住这条不变量）。

// MARK: - 数据

/// 一个会话的聚合读数（网关 `/api/v1/chats/{node}/{profile}` 的载荷）。
struct SessionDetailData: Equatable {
    var node: String
    var profile: String
    var online: Bool
    var lastSeen: String?
    var lastSeq: Int64
    var readSeq: Int64
    var handoffState: String?
    var providers: [ModelProvider]
    /// 节点最后一次上报模型目录的时间（epoch 秒）；nil = 从未上报。
    var modelFetchedAt: Int64?
    var versions: ComponentVersions
    /// 服务端算的附件四桶（image / video / document / archive）。
    var attachmentCounts: [String: Int]

    func count(_ bucket: String) -> Int { attachmentCounts[bucket] ?? 0 }
    var attachmentTotal: Int { attachmentCounts.values.reduce(0, +) }
}

/// 节点上报的一个 model provider：`slug` 是发给节点的身份，`label` 是展示名。
struct ModelProvider: Equatable {
    var slug: String
    var label: String
    var models: [String]
    var display: String { label.isEmpty ? slug : label }
}

/// 组件版本：节点跑的 Hermes 核心与 HermesLink 插件，以及"仓库这一份插件"该报的版本。
struct ComponentVersions: Equatable {
    var hermes = ""
    var plugin = ""
    var pluginExpected = ""
    /// 上报了插件版本且与仓库那份不同（空值不算"落后"，那是"没上报"）。
    var pluginBehind: Bool { !plugin.isEmpty && !pluginExpected.isEmpty && plugin != pluginExpected }
    var hermesDirty: Bool { hermes.contains(".dirty") }
}

/// 一条附件。一条消息可带多个附件，身份是 `(seq, index)` 而不是裸 seq。
struct AttachmentItem: Equatable, Identifiable {
    var seq: Int64
    var index: Int
    var at: String?
    var name: String
    var mime: String
    var size: Int64?
    var sha256: String
    var uri: String
    var bucket: String
    var id: String { "\(seq):\(index)" }

    /// 裸 media_id：网关这一页的 `uri` 是**完整签名 URL**（`…/m/<id>?exp=…&sig=…`），
    /// 而 `/api/v1/media/url` 只认裸 id。所有取字节/取直链的调用都必须用它（M-422），
    /// 直接把 `uri` 当 media_id 传会 400 `bad media_id`。
    var mediaId: String { GatewayAPI.bareMediaId(uri) }
}

/// 一页附件；`next` 为空表示到底了。
struct AttachmentPage: Equatable {
    var items: [AttachmentItem]
    var next: String?
}

// MARK: - 解析（纯函数，单测直接喂网关载荷）

enum SessionDetailParser {
    /// 四桶的顺序与名字（与网关 `ATTACH_BUCKET_NAMES` 一致，客户端不另造）。
    static let buckets = ["image", "video", "document", "archive"]

    static func detail(from o: [String: Any]) -> SessionDetailData {
        let model = (o["model"] as? [String: Any]) ?? [:]
        let providers: [ModelProvider] = ((model["providers"] as? [[String: Any]]) ?? []).compactMap { row in
            let models = ((row["models"] as? [Any]) ?? []).compactMap { $0 as? String }.filter { !$0.isEmpty }
            guard !models.isEmpty else { return nil }
            return ModelProvider(slug: (row["slug"] as? String) ?? "",
                                 label: (row["label"] as? String) ?? "", models: models)
        }
        let raw = ((o["counts"] as? [String: Any])?["attachments"] as? [String: Any]) ?? [:]
        var counts: [String: Int] = [:]
        for b in buckets { counts[b] = intValue(raw[b]) ?? 0 }
        let ver = (o["versions"] as? [String: Any]) ?? [:]
        return SessionDetailData(
            node: (o["node"] as? String) ?? "", profile: (o["profile"] as? String) ?? "",
            online: (o["online"] as? Bool) ?? false, lastSeen: nonEmpty(o["last_seen"] as? String),
            lastSeq: int64Value(o["last_seq"]) ?? 0, readSeq: int64Value(o["read_seq"]) ?? 0,
            handoffState: nonEmpty(o["handoff_state"] as? String), providers: providers,
            modelFetchedAt: int64Value(model["fetched_at"]),
            versions: ComponentVersions(hermes: (ver["hermes"] as? String) ?? "",
                                        plugin: (ver["plugin"] as? String) ?? "",
                                        pluginExpected: (ver["plugin_expected"] as? String) ?? ""),
            attachmentCounts: counts)
    }

    static func attachmentPage(from o: [String: Any]) -> AttachmentPage {
        let items = ((o["items"] as? [[String: Any]]) ?? []).map { r in
            AttachmentItem(seq: int64Value(r["seq"]) ?? 0, index: intValue(r["index"]) ?? 0,
                           at: nonEmpty(r["at"] as? String), name: (r["name"] as? String) ?? "",
                           mime: (r["mime"] as? String) ?? "", size: int64Value(r["size"]),
                           sha256: (r["sha256"] as? String) ?? "", uri: (r["uri"] as? String) ?? "",
                           bucket: (r["bucket"] as? String) ?? "")
        }
        return AttachmentPage(items: items, next: nonEmpty(o["next"] as? String))
    }

    private static func nonEmpty(_ s: String?) -> String? { (s?.isEmpty == false) ? s : nil }

    /// 网关（JSONSerialization）给的是 NSNumber；单测里直接写 Swift Int 也要能读。
    private static func intValue(_ v: Any?) -> Int? {
        if let n = v as? NSNumber { return n.intValue }
        return v as? Int
    }
    private static func int64Value(_ v: Any?) -> Int64? {
        if let n = v as? NSNumber { return n.int64Value }
        if let i = v as? Int { return Int64(i) }
        return nil
    }
}

// MARK: - 分页累加器

/// 附件分页：按 `(seq, index)` 去重、跟着网关给的游标走。
///
/// 为什么不按裸 seq 去重：一条消息带多个附件时只按 seq 会在页边界上漏或重（网关侧游标
/// 就是 `seq:index`）。翻完 `itemCount` 必须等于该桶计数——两个数字同源，对不上就是 bug。
struct AttachmentPager {
    private(set) var items: [AttachmentItem] = []
    private(set) var cursor: String?
    private(set) var pages = 0
    private(set) var done = false
    private var seen: Set<String> = []

    var itemCount: Int { items.count }
    var isComplete: Bool { done }

    mutating func reset() { items = []; cursor = nil; pages = 0; done = false; seen = [] }

    mutating func append(_ page: AttachmentPage) {
        pages += 1
        for it in page.items where seen.insert(it.id).inserted { items.append(it) }
        cursor = page.next
        if page.next == nil { done = true }
    }
}

// MARK: - 二次确认不变量

/// 一个动作的身份（含参数）。二次确认的判据是"未确认不执行"，与动作种类无关。
enum SessionActionKind: Equatable {
    case switchModel(model: String, provider: String)
    case handoff
    case diagnostics
}

/// 动作门：第一次点击只挂起（`request`），确认后才交出要执行的动作（`confirm`）。
///
/// 单测断言：`request` 之后没有执行任何请求；只有 `confirm()` 返回非 nil 时调用点才发请求。
struct SessionActionGate {
    private(set) var pending: SessionActionKind?
    private(set) var performed: [SessionActionKind] = []

    mutating func request(_ kind: SessionActionKind) { pending = kind }
    mutating func cancel() { pending = nil }

    /// 执行待确认的动作：返回要执行的动作（调用方据此发请求），没有待确认项时返回 nil。
    @discardableResult
    mutating func confirm() -> SessionActionKind? {
        guard let kind = pending else { return nil }
        pending = nil
        performed.append(kind)
        return kind
    }
}

// MARK: - 格式化（纯函数）

enum SessionDetailFormat {
    /// 会话当前模型：只认节点给的 `/model` 卡片（`payload.current_model`）。
    /// 没有就说"未知"，不拿节点配置的默认模型冒充会话当前模型。
    static func currentModel(rows: [Msg]) -> (provider: String, model: String)? {
        for row in rows.reversed() where row.kind == "card" {
            guard let payload = row.meta?["payload"] as? [String: Any] else { continue }
            let model = (payload["current_model"] as? String) ?? ""
            if !model.isEmpty { return ((payload["current_provider"] as? String) ?? "", model) }
        }
        return nil
    }

    /// 换模型 = 发一条 `/model <id> --provider <provider>`（provider 为空时退回只发 `/model <id>`）。
    static func modelSwitchCommand(model: String, provider: String) -> String {
        provider.isEmpty ? "/model \(model)" : "/model \(model) --provider \(provider)"
    }

    /// 模型目录"多久以前上报的"。目录过期时列表可能已与节点不符，必须写清。
    static func reportedAge(seconds: Int64?, now: Date = Date()) -> String {
        guard let seconds, seconds > 0 else { return L10n.t("从未上报") }
        let ageMin = (Int64(now.timeIntervalSince1970) - seconds) / 60
        if ageMin < 1 { return L10n.t("刚刚上报") }
        if ageMin < 60 { return String(format: L10n.t("最后上报 %d 分钟前"), Int(ageMin)) }
        return String(format: L10n.t("最后上报 %d 小时前"), Int(ageMin / 60))
    }
}

// MARK: - 状态模型

/// 会话详情页的状态。视图与 CLI 探针（`SessionDetailProbe`）共用同一条读取路径。
@MainActor
final class SessionDetailModel: ObservableObject {
    @Published var detail: SessionDetailData?
    @Published var missing = false
    @Published var error: String?
    /// 最近一次成功读数的离线快照（仅当 `detail == nil` 时才用于显示）。
    @Published var snapshot: (detail: SessionDetailData, savedAtMs: Int64)?
    @Published var bucket = "image"
    @Published var attachments: [AttachmentItem] = []
    @Published var attachmentsLoading = false
    @Published var attachmentsLoadedOnce = false
    @Published var attachmentsError: String?
    @Published var canLoadMore = false

    private var pager = AttachmentPager()
    let node: String
    let profile: String

    init(node: String, profile: String) { self.node = node; self.profile = profile }

    func load(api: GatewayAPI?) async {
        guard let api else {
            // 没连上：同样退回快照（不能把上一次的内存读数当现状）。
            detail = nil
            error = "未连接"
            snapshot = ProfileSnapshot.load(node: node, profile: profile)
            return
        }
        error = nil
        do {
            if let d = try await api.chatDetail(node: node, profile: profile) {
                detail = d; missing = false; error = nil; snapshot = nil
                // 每次成功读到现在详情后落一份「显示字段」快照：下次断网/请求失败时显示它。
                ProfileSnapshot.save(d)
            } else {
                detail = nil; missing = true
            }
        } catch {
            // 读不到不是"没有这个会话"，而是"没连上"：用快照把上一次的事实摊开，并明标年龄。
            // 同时清掉内存里的旧读数：否则重试失败会继续把上一次的现状画在屏幕上（那正是快照要防的）。
            self.detail = nil
            self.error = error.localizedDescription
            snapshot = ProfileSnapshot.load(node: node, profile: profile)
        }
    }

    /// 切桶：清空累加器并从第一页重来。
    func select(_ b: String, api: GatewayAPI?) async {
        bucket = b
        pager.reset()
        attachments = []
        attachmentsError = nil
        attachmentsLoadedOnce = false
        canLoadMore = false
        await loadNext(api: api)
    }

    /// 拉下一页；到底之后不再发请求。
    func loadNext(api: GatewayAPI?) async {
        guard let api, !attachmentsLoading else { return }
        if attachmentsLoadedOnce && !canLoadMore { return }
        attachmentsLoading = true
        defer { attachmentsLoading = false }
        do {
            let page = try await api.chatAttachments(node: node, profile: profile,
                                                     bucket: bucket, cursor: pager.cursor)
            pager.append(page)
            attachments = pager.items
            canLoadMore = !pager.isComplete
            attachmentsLoadedOnce = true
            attachmentsError = nil
        } catch {
            attachmentsError = error.localizedDescription
            attachmentsLoadedOnce = true
        }
    }
}

// MARK: - 视图

/// 会话详情页。从聊天标题栏进入（与 Android 同一入口语义）。
struct SessionDetailView: View {
    @EnvironmentObject private var state: AppState
    @Environment(\.colorScheme) private var scheme
    @Environment(\.dismiss) private var dismiss
    let contact: Contact

    @StateObject private var model: SessionDetailModel
    @State private var gate = SessionActionGate()
    @State private var showModelPicker = false
    @State private var largeImage: AttachmentItem?

    init(contact: Contact) {
        self.contact = contact
        _model = StateObject(wrappedValue: SessionDetailModel(node: contact.node, profile: contact.profile))
    }

    private var key: String { contact.id }
    /// 页面显示的数据：现在读到的优先，否则退到离线快照（且只用于显示，见 `showingSnapshot`）。
    private var displayed: SessionDetailData? { model.detail ?? model.snapshot?.detail }
    private var showingSnapshot: Bool { model.detail == nil && model.snapshot != nil }
    /// "快照 · N 分钟前"：每次渲染按当前时间重算，年龄不会停在打开那一刻。
    private var snapshotText: String? {
        guard showingSnapshot, let s = model.snapshot else { return nil }
        return ProfileSnapshot.ageLabel(savedAtMs: s.savedAtMs)
    }
    private var current: (provider: String, model: String)? {
        // issue #21：节点实时上报的 `runtime` 是主源；`/model` 卡片只是冷启动兜底。
        // 两条都没有 → nil → 界面说「未知」，绝不拿节点配置默认模型冒充当前。
        CurrentModelResolver.resolve(runtime: state.runtimeModels[key],
                                     rows: state.threads[key] ?? [])
    }
    private var running: Bool { state.typing[key] == true }
    private var queued: Int {
        state.outbox.items.filter { $0.node == contact.node && $0.profile == contact.profile
            && $0.state.isPending }.count
    }
    private var handoffState: String? { state.handoff.state(key) ?? model.detail?.handoffState }
    private var handoffRunning: Bool { state.handoff.step(key) != nil || handoffState == "running" }

    var body: some View {
        VStack(spacing: 0) {
            header
            Divider()
            ScrollView {
                VStack(alignment: .leading, spacing: Ux.spaceMd) {
                    identityCard
                    stateCard
                    actionsCard
                    attachmentsCard
                }
                .padding(Ux.spaceMd)
                .frame(maxWidth: .infinity, alignment: .leading)
            }
        }
        .frame(minWidth: Ux.rowMin * 6, minHeight: Ux.rowMin * 6)
        .task {
            // 进入详情也问一次当前模型（与打开会话同规）；答案异步回填充「当前模型」行。
            state.requestRuntime(node: contact.node, profile: contact.profile)
            await model.load(api: state.gateway)
            await model.select(SessionDetailParser.buckets[0], api: state.gateway)
        }
        // 链路上线 / 订阅集合变化：重问一次，让「当前模型」行自愈（A-285）。
        .onChange(of: state.subscriptionRevision) { _, _ in
            state.requestRuntime(node: contact.node, profile: contact.profile)
        }
        .sheet(isPresented: $showModelPicker) { modelPicker }
        .sheet(item: $largeImage) { item in
            // A-383：整组图（跨消息）= 图片桶里已翻到的全部图片；点开任意一张都能在这组里左右切换。
            // 大图字节走 `state.imageBytes`（本地缓存优先，#369）——与聊天页同一条路。
            let group = DetailImagePager.list(bucket: model.bucket, items: model.attachments)
            let list = group.isEmpty ? [Attachment(mediaId: item.mediaId, name: item.name)] : group
            LargeImageView(items: list, startIndex: DetailImagePager.start(list, tappedId: item.mediaId))
                .environmentObject(state)
        }
        .confirmationDialog(Text(confirmTitle), isPresented: confirmPresented,
                            titleVisibility: .visible) {
            Button(L10n.t("确认")) { Task { await runConfirmed() } }
            Button(L10n.t("取消"), role: .cancel) { gate.cancel() }
        } message: { Text(confirmMessage) }
    }

    private var confirmPresented: Binding<Bool> {
        Binding(get: { gate.pending != nil }, set: { if !$0 { gate.cancel() } })
    }
    private var confirmTitle: String {
        switch gate.pending {
        case .switchModel: return L10n.t("切换模型？")
        case .handoff: return L10n.t("立即交接？")
        case .diagnostics: return L10n.t("发送诊断日志？")
        case nil: return ""
        }
    }
    private var confirmMessage: String {
        switch gate.pending {
        case .switchModel(let m, let p):
            return p.isEmpty
                ? String(format: L10n.t("将发送 /model %@ 到这条会话。"), m)
                : String(format: L10n.t("将发送 /model %@ --provider %@ 到这条会话。"), m, p)
        case .handoff: return L10n.t("交接会先停掉当前回合、写文档、开新会话并接着做。")
        case .diagnostics: return L10n.t("把本机诊断日志上传到网关，供维护者排查。")
        case nil: return ""
        }
    }
    private func runConfirmed() async {
        guard let kind = gate.confirm() else { return }
        switch kind {
        case .switchModel(let m, let p):
            await state.enqueue(text: SessionDetailFormat.modelSwitchCommand(model: m, provider: p),
                                attachments: [], replyTo: nil, to: contact)
        case .handoff: await state.startHandoff(node: contact.node, profile: contact.profile)
        case .diagnostics: _ = await state.uploadLog()
        }
    }

    private var header: some View {
        HStack(spacing: Ux.spaceSm) {
            VStack(alignment: .leading, spacing: Ux.hairline) {
                Text(contact.profile).font(Ux.title.font)
                Text(contact.node).font(Ux.label.font).foregroundStyle(Ux.onSurfaceVariant(scheme))
            }
            Spacer()
            Button(L10n.t("完成")) { dismiss() }.keyboardShortcut(.escape)
        }
        .padding(.horizontal, Ux.spaceMd).padding(.vertical, Ux.spaceSm)
    }

    // 身份（只读）：profile 作标题、node 作副行；同名 default 在五台节点上都有。
    private var identityCard: some View {
        card(L10n.t("身份")) {
            Text(contact.profile).font(Ux.titleLg.font)
            HStack(spacing: Ux.spaceXs) {
                Text(contact.node).font(Ux.label.font).foregroundStyle(Ux.onSurfaceVariant(scheme))
                StateChip(text: ContactStatus.label(contact.nodeState,
                                                     lastActiveAt: contact.lastActiveAt,
                                                     localize: L10n.t),
                          tone: ContactStatus.tone(contact.nodeState))
                if let snap = snapshotText {
                    StateChip(text: snap, tone: .neutral)
                }
                Spacer()
                Text(ListTime.relative(displayed?.lastSeen) ?? L10n.t("没有记录"))
                    .font(Ux.label.font).foregroundStyle(Ux.onSurfaceVariant(scheme))
            }
        }
    }

    // 状态（只读）：当前模型 + 提供商 + 上报时间；运行状态与未读/队列取实时帧。
    private var stateCard: some View {
        card(L10n.t("状态")) {
            if model.missing {
                errorLine(L10n.t("没有这个会话"), retry: false)
            } else if let e = model.error {
                errorLine(String(format: L10n.t("读取失败：%@"), e), retry: true)
            }
            if let snap = snapshotText {   // 断网：明标快照年龄，绝不假装是现状
                HStack(spacing: Ux.spaceXs) {
                    StateChip(text: snap, tone: .neutral)
                    Text(L10n.t("当前未连上，下面是最近一次成功读数。"))
                        .font(Ux.label.font).foregroundStyle(Ux.onSurfaceVariant(scheme))
                    Spacer()
                }
            }
            statusLine(L10n.t("当前模型"), current?.model ?? L10n.t("未知（发 /model 查看）"))
            if let c = current, !c.provider.isEmpty { statusLine(L10n.t("提供商"), c.provider) }
            statusLine(L10n.t("目录上报"),
                       SessionDetailFormat.reportedAge(seconds: displayed?.modelFetchedAt))
            statusLine(L10n.t("运行状态"), running ? L10n.t("正在工作…") : L10n.t("空闲"))
            statusLine(L10n.t("未读 / 队列"), "\(contact.unread) / \(queued)")
            let v = displayed?.versions ?? ComponentVersions()
            statusLine("Hermes", v.hermes.isEmpty ? L10n.t("未上报") : v.hermes)
            statusLine("HermesLink", v.plugin.isEmpty ? L10n.t("未上报") : v.plugin)
            if v.pluginBehind {
                Text(String(format: L10n.t("可升级——网关上是 %@"), v.pluginExpected))
                    .font(Ux.label.font).foregroundStyle(Ux.primary(scheme))
            }
        }
    }

    // 动作：一行一个，整行可点；每个动作都要二次确认。
    private var actionsCard: some View {
        card(L10n.t("动作")) {
            actionRow(L10n.t("切换模型"), value: current?.model ?? L10n.t("未知（发 /model 查看）"),
                      enabled: model.detail != nil) { showModelPicker = true }
            Divider()
            actionRow(L10n.t("取证"), value: L10n.t("发送诊断日志"), enabled: true) {
                gate.request(.diagnostics)
            }
            Divider()
            actionRow(L10n.t("立即交接"), value: handoffValue, enabled: !handoffRunning, danger: true) {
                gate.request(.handoff)
            }
        }
    }

    private var handoffValue: String {
        if let note = state.handoff.note(key), !note.isEmpty { return note }
        if handoffRunning { return L10n.t("交接进行中…") }
        if running { return L10n.t("会先停掉助手当前这一轮") }
        return L10n.t("交接会先写文档，再开新会话并接着做。")
    }

    // 附件：四个 tab 各带服务端计数，每页跟着网关游标翻。
    private var attachmentsCard: some View {
        card(L10n.t("附件")) {
            HStack(spacing: Ux.spaceXs) {
                ForEach(SessionDetailParser.buckets, id: \.self) { b in
                    Button { Task { await model.select(b, api: state.gateway) } } label: {
                        StateChip(text: "\(bucketLabel(b)) \(displayed?.count(b) ?? 0)",
                                  tone: model.bucket == b ? .primary : .neutral)
                    }.buttonStyle(.plain)
                    .disabled(showingSnapshot)
                }
            }
            if showingSnapshot {
                // 快照只存计数，不存明细：离线时明确说清"列表需要连上网关"。
                Text(L10n.t("离线快照只有四桶计数，附件列表需要连上网关。"))
                    .font(Ux.bodySm.font).foregroundStyle(Ux.onSurfaceVariant(scheme))
            } else if model.detail == nil {
                Text(L10n.t("附件计数来自服务端，未连上时不显示。"))
                    .font(Ux.bodySm.font).foregroundStyle(Ux.onSurfaceVariant(scheme))
            } else if let e = model.attachmentsError, model.attachments.isEmpty {
                errorLine(String(format: L10n.t("读取失败：%@"), e), retry: true)
            } else if !model.attachmentsLoadedOnce && model.attachmentsLoading {
                Text(L10n.t("读取中…")).font(Ux.bodySm.font).foregroundStyle(Ux.onSurfaceVariant(scheme))
            } else if model.attachments.isEmpty {
                Text(L10n.t("这个桶里没有附件")).font(Ux.bodySm.font)
                    .foregroundStyle(Ux.onSurfaceVariant(scheme))
            } else {
                attachmentList
                if model.canLoadMore {
                    Button(L10n.t("加载更多")) { Task { await model.loadNext(api: state.gateway) } }
                        .buttonStyle(.plain).foregroundStyle(.tint)
                }
            }
        }
    }

    @ViewBuilder
    private var attachmentList: some View {
        if model.bucket == "image" {
            LazyVGrid(columns: [GridItem(.adaptive(minimum: Ux.rowMin), spacing: Ux.space2xs)],
                      spacing: Ux.space2xs) {
                ForEach(model.attachments) { imageCell($0) }
            }
        } else {
            ForEach(model.attachments) { item in
                Button {
                    if !item.uri.isEmpty {
                        state.openExternally(Attachment(mediaId: item.mediaId, name: item.name))
                    }
                } label: {
                    HStack(spacing: Ux.spaceXs) {
                        Text(item.name.isEmpty ? item.uri : item.name)
                            .font(Ux.bodySm.font).lineLimit(1)
                            .frame(maxWidth: .infinity, alignment: .leading)
                        Text(item.size.map(formatSize) ?? "")
                            .font(Ux.label.font).foregroundStyle(Ux.onSurfaceVariant(scheme))
                    }.contentShape(Rectangle())
                }.buttonStyle(.plain)
            }
        }
    }

    private func imageCell(_ item: AttachmentItem) -> some View {
        // 缩略图走本地缓存（#369）：命中不打网关、滚动/重开不重下；未命中走后台下载（#374）。
        // 传裸 media_id（`item.mediaId`），不是完整 `uri`（M-422）。
        MediaThumbnail(mediaId: item.mediaId, mode: .fill)
            .frame(height: Ux.rowMin)
            .clipped()
            .contentShape(Rectangle())
            .onTapGesture { largeImage = item }
            .clipShape(RoundedRectangle(cornerRadius: Ux.radiusField))
    }

    private var modelPicker: some View {
        VStack(spacing: 0) {
            HStack {
                Text(L10n.t("切换模型")).font(Ux.title.font)
                Spacer()
                Button(L10n.t("取消")) { showModelPicker = false }
            }.padding(Ux.spaceMd)
            Divider()
            ScrollView {
                VStack(alignment: .leading, spacing: Ux.spaceSm) {
                    let providers = model.detail?.providers ?? []
                    if providers.isEmpty {
                        Text(L10n.t("该节点还没有上报模型。")).font(Ux.body.font)
                            .foregroundStyle(Ux.onSurfaceVariant(scheme))
                    }
                    ForEach(Array(providers.enumerated()), id: \.offset) { _, p in
                        Text(p.display).font(Ux.label.font).foregroundStyle(Ux.primary(scheme))
                        ForEach(p.models, id: \.self) { m in
                            Button {
                                showModelPicker = false
                                gate.request(.switchModel(model: m, provider: p.slug))
                            } label: {
                                Text(m).font(Ux.code.font)
                                    .frame(maxWidth: .infinity, alignment: .leading)
                                    .contentShape(Rectangle())
                            }.buttonStyle(.plain)
                        }
                    }
                }.padding(Ux.spaceMd)
            }
        }
        .frame(minWidth: Ux.rowMin * 6, minHeight: Ux.rowMin * 5)
    }

    // MARK: 构件

    private func card<Content: View>(_ title: String, @ViewBuilder content: () -> Content) -> some View {
        VStack(alignment: .leading, spacing: Ux.spaceXs) {
            Text(title).font(Ux.label.font).foregroundStyle(Ux.primary(scheme))
            content()
        }
        .padding(Ux.spaceMd)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Ux.surfaceContainer(scheme))
        .clipShape(RoundedRectangle(cornerRadius: Ux.radiusCard))
    }

    private func statusLine(_ label: String, _ value: String) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: Ux.spaceXs) {
            Text(label).font(Ux.body.font).foregroundStyle(Ux.onSurfaceVariant(scheme))
            Spacer()
            Text(value).font(Ux.body.font).foregroundStyle(Ux.onSurface(scheme))
                .lineLimit(1).truncationMode(.middle)
        }
    }

    private func errorLine(_ text: String, retry: Bool) -> some View {
        HStack(spacing: Ux.spaceXs) {
            Text(text).font(Ux.bodySm.font).foregroundStyle(Ux.danger(scheme))
            if retry {
                Button(L10n.t("重试")) { Task { await model.load(api: state.gateway) } }
                    .buttonStyle(.plain).foregroundStyle(.tint)
            }
            Spacer()
        }
    }

    private func actionRow(_ label: String, value: String, enabled: Bool, danger: Bool = false,
                           action: @escaping () -> Void) -> some View {
        Button(action: action) {
            HStack(spacing: Ux.spaceXs) {
                Text(label).font(Ux.body.font)
                    .foregroundStyle(danger ? Ux.danger(scheme) : Ux.onSurface(scheme))
                Spacer()
                Text(value).font(Ux.bodySm.font).foregroundStyle(Ux.onSurfaceVariant(scheme))
                    .lineLimit(2).multilineTextAlignment(.trailing)
            }.contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .disabled(!enabled)
        .opacity(enabled ? 1 : 0.5)
    }

    private func bucketLabel(_ bucket: String) -> String {
        switch bucket {
        case "image": return L10n.t("图片")
        case "video": return L10n.t("视频")
        case "archive": return L10n.t("压缩包")
        default: return L10n.t("文档")
        }
    }

    private func formatSize(_ bytes: Int64) -> String {
        if bytes >= 1_048_576 { return String(format: "%.1f MB", Double(bytes) / 1_048_576) }
        if bytes >= 1024 { return String(format: "%.0f KB", Double(bytes) / 1024) }
        return "\(bytes) B"
    }
}

// MARK: - CLI 探针

/// 真链路探针：`HermesLink --detail-probe <node/profile>`。走**与视图同一份**
/// `SessionDetailModel`：读聚合端点、打印四块读数，再把四个桶翻完，打印
/// 每桶 `items/count` 与是否有重复。用于在 m1 上留下可复跑的真读数。
enum SessionDetailProbe {
    static func runAndExit(_ key: String) -> Never {
        Task { @MainActor in
            func bad(_ why: String) -> Never { Log.out("detail-probe FAILED: \(why)"); exit(1) }
            let parts = key.split(separator: "/", maxSplits: 1).map { String($0) }
            guard parts.count == 2 else { bad("用法 --detail-probe <node/profile>") }
            let node = parts[0], profile = parts[1]
            guard let stored = CredentialsStore.load() else { bad("没有凭据") }
            let creds = await CredentialsStore.refresh(stored)
            CertPin.configure(pins: creds.allPins)
            let base = await Endpoints.resolve(creds)
            let api = GatewayAPI(base: base, deviceId: creds.deviceId, secret: creds.secret)
            Log.out("endpoint: \(base)")
            let model = SessionDetailModel(node: node, profile: profile)
            await model.load(api: api)
            if model.missing { Log.out("missing: 网关不认识 \(node)/\(profile)"); exit(2) }
            if let e = model.error { bad(e) }
            guard let d = model.detail else { bad("没有读数") }
            Log.out("identity: \(d.profile) node=\(d.node) online=\(d.online) last_seen=\(d.lastSeen ?? "-")")
            Log.out("handoff_state: \(d.handoffState ?? "-") read_seq=\(d.readSeq)/last_seq=\(d.lastSeq)")
            Log.out("model: providers=\(d.providers.count) fetched_at=\(d.modelFetchedAt.map(String.init) ?? "-") reported=\(SessionDetailFormat.reportedAge(seconds: d.modelFetchedAt))")
            Log.out("versions: hermes=\(d.versions.hermes) plugin=\(d.versions.plugin) expected=\(d.versions.pluginExpected)")
            Log.out("counts: image=\(d.count("image")) video=\(d.count("video")) document=\(d.count("document")) archive=\(d.count("archive"))")
            var ok = true
            for b in SessionDetailParser.buckets {
                await model.select(b, api: api)
                while model.canLoadMore { await model.loadNext(api: api) }
                let items = model.attachments
                let unique = Set(items.map(\.id)).count
                let good = items.count == d.count(b) && unique == items.count
                ok = ok && good
                Log.out("bucket \(b): items=\(items.count)/count=\(d.count(b)) unique=\(unique) ok=\(good)")
            }
            Log.out(ok ? "detail-probe ok" : "detail-probe MISMATCH")
            exit(ok ? 0 : 3)
        }
        dispatchMain()
    }
}
