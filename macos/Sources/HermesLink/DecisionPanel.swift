import Foundation
import SwiftUI

// 决策面板（mac）：与 Android `DecisionPanel.kt` 同一份数据口径 —— 列表按 profile 读
// `GET /api/v1/decisions`（`status` 服务端筛选），裁决 `/decisions/{id}/decide`、顺延 `/defer`；
// 已决/未决以服务端返回为准（mac 不另维护状态）。审批/交互卡请求体统一带身份三元组
// `(node, profile, card_id)`：网关按 `card_id` 定位卡片行，`session_key` 只是同一行的老式别名。

// MARK: - 数据

struct DecisionItem: Identifiable, Equatable {
    var id: String
    var title: String
    var status: String
    var recommendation: String?
    var waitingMs: Int64
    var decidedOption: String?
    var options: [String]
    var sessionId: String?
    var messageSeq: Int64?
    /// 这一行是**活的审批/选择卡**（不是服务端 decisions 表的真实决策）时的卡片类型：approval | card。
    /// `nil` = 真实决策。卡在自己的聊天里回答，面板里不给 决策/延期（否则 POST 到不存在的端点）。
    var cardKind: String? = nil
}

/// 列表顶部的筛选切片，参数语义与 Android `DecisionFilter` 相同。
enum DecisionFilter: String, CaseIterable, Equatable {
    case waiting
    case all

    var status: String? { self == .waiting ? "pending" : nil }
    var label: String { self == .waiting ? "待决策" : "全部" }
}

/// 解析层（纯函数）：直接喂网关载荷，单测离线断言。
enum DecisionPanelParser {
    static func list(from o: [String: Any], now: Date = Date()) -> [DecisionItem] {
        ((o["decisions"] as? [[String: Any]]) ?? []).map { item(from: $0, now: now) }
    }

    static func item(from o: [String: Any], now: Date = Date()) -> DecisionItem {
        let created = WireDate.parse(o["created_at"] as? String)
        let waiting = created.map { max(0, Int64(now.timeIntervalSince($0) * 1000)) } ?? 0
        return DecisionItem(
            id: (o["id"] as? String) ?? "",
            title: (o["title"] as? String) ?? "",
            status: (o["status"] as? String) ?? "",
            recommendation: nonEmpty(o["recommendation"] as? String),
            waitingMs: waiting,
            decidedOption: nonEmpty(o["decided_option"] as? String),
            options: options(from: o["options"]),
            sessionId: nonEmpty(o["session_id"] as? String),
            messageSeq: o["message_seq"] as? Int64
                ?? (o["message_seq"] as? NSNumber)?.int64Value
                ?? (o["message_seq"] as? Int).map(Int64.init))
    }

    /// `options` 既可能是字符串数组，也可能是 `{label: …}` 对象数组（与 Android 同一读取）。
    static func options(from raw: Any?) -> [String] {
        guard let arr = raw as? [Any] else { return [] }
        return arr.compactMap { v -> String? in
            if let s = v as? String { return s.isEmpty ? nil : s }
            if let row = v as? [String: Any] { return nonEmpty(row["label"] as? String) }
            return nil
        }
    }

    private static func nonEmpty(_ s: String?) -> String? { (s?.isEmpty == false) ? s : nil }
}

/// 一个状态显示成的一行标签（与 Android `decisionActionLabel` 同字面）；未知状态原样返回。
func decisionActionLabel(status: String, option: String?) -> String {
    switch status {
    case "pending": return "待决策"
    case "decided": return "已决策：" + (option ?? "")
    case "deferred": return "已延期"
    default: return status
    }
}

/// 这一行是否能在面板里就地裁决（决策/延期）：只有真实服务端决策才行。
///
/// 活的审批/选择卡在它自己的聊天里回答（命令输出和上下文都在那儿），在面板里决策会 POST 到
/// 不存在的 `/decisions/<card id>/decide` → 404（与 Android `decisionRowTakesAction` 同口径）。
func decisionRowTakesAction(_ item: DecisionItem) -> Bool {
    item.status == "pending" && item.cardKind == nil
}

/// 行状态标签：卡读「待审批/待选择」，真实决策按 `decisionActionLabel`（与 Android `decisionRowLabel` 同口径）。
func decisionRowLabel(_ item: DecisionItem) -> String {
    switch item.cardKind {
    case "approval": return "待审批"
    case "card": return "待选择"
    default: return decisionActionLabel(status: item.status, option: item.decidedOption)
    }
}

/// 读取失败翻成一句可操作的话（旧网关对 `/decisions` 回 404）。
func decisionLoadErrorText(statusCode: Int) -> String {
    statusCode == 404 ? "这个服务端还没有决策接口（版本旧）" : "读取失败，点这里重试"
}

/// 等待时长的紧凑标签：向下取整（6h01 不许说 7h）；解析不出时间戳时按「刚刚」。
func formatWaiting(waitingMs: Int64) -> String {
    let minutes = max(0, waitingMs) / 60_000
    if minutes < 1 { return "刚刚" }
    if minutes < 60 { return "已等 \(minutes)m" }
    if minutes < 60 * 24 { return "已等 \(minutes / 60)h" }
    return "已等 \(minutes / (60 * 24))d"
}

// MARK: - 待决策气泡（M-385）：与面板「待决」同一合并口径

/// 本地已知的一条待决审批/选择卡（与 Android `Link.pendingCards` 同形）。
///
/// 服务端 `decisions` 表只有显式 `POST /api/v1/decisions` 才写；owner 真正在等的是聊天里到达的
/// 审批/选择卡。面板与把手上的气泡都必须把它算进「待决」，否则数字会漏（A-363 / A-368 同一口径）。
struct PendingCard: Equatable {
    var seq: Int64
    var profile: String
    var kind: String        // approval | card
    var title: String
    var labels: [String]

    /// 从聊天行取本地已知的待决卡：只留**没被答过**的审批/选择卡。
    ///
    /// 「答过」有两个来源：实时帧/本地提交写的 `resolvedChoice`，以及网关回写的
    /// `meta.resolved_value` / `meta.resolved_choice`（别的设备答的）。任一命中就不再是待决。
    static func from(_ rows: [Msg]) -> [PendingCard] {
        rows.compactMap { m in
            guard m.isCard else { return nil }
            let meta = m.meta
            let resolved = m.resolvedChoice != nil
                || (meta?["resolved_value"] as? String)?.isEmpty == false
                || (meta?["resolved_choice"] as? String)?.isEmpty == false
            guard !resolved else { return nil }
            let title = (meta?["title"] as? String).flatMap { $0.isEmpty ? nil : $0 }
                ?? (meta?["description"] as? String).flatMap { $0.isEmpty ? nil : $0 }
                ?? m.text
            return PendingCard(seq: m.seq, profile: m.profile, kind: m.kind,
                               title: title, labels: labels(from: meta))
        }
    }

    /// 候选项：`meta.options` 既可能是字符串数组，也可能是 `{label: …}` 对象数组（与决策项同一读取）。
    private static func labels(from meta: [String: Any]?) -> [String] {
        guard let raw = meta?["options"] as? [Any] else { return [] }
        return raw.compactMap { v -> String? in
            if let s = v as? String { return s.isEmpty ? nil : s }
            if let row = v as? [String: Any] { return (row["label"] as? String).flatMap { $0.isEmpty ? nil : $0 } }
            return nil
        }
    }
}

/// 面板「待决」列表与把手气泡**共用**的合并口径（Android `decisionPanelRows` / `overrideResolvedRows`）。
/// 数字与列表在这里同源，避免"各算各的"。
enum DecisionPanelMerge {
    /// 服务端 decisions + 本 profile 的每个本地待决卡各补一行。
    static func rows(decisions: [DecisionItem], cards: [PendingCard], profile: String) -> [DecisionItem] {
        decisions + cards.filter { $0.profile == profile }.map { card in
            DecisionItem(
                id: "card-" + String(card.seq),
                title: card.title,
                status: "pending",
                recommendation: nil,
                waitingMs: 0,
                decidedOption: nil,
                options: card.labels,
                sessionId: nil,
                messageSeq: card.seq,
                cardKind: card.kind
            )
        }
    }

    /// 面板要渲染的行：待决页签只留 pending，全部页签保留所有（含本地卡）。
    static func visible(decisions: [DecisionItem], cards: [PendingCard], profile: String,
                        filter: DecisionFilter) -> [DecisionItem] {
        let merged = rows(decisions: decisions, cards: cards, profile: profile)
        return filter == .waiting ? merged.filter { $0.status == "pending" } : merged
    }

    /// 待决条数 = 面板「待决」页签的行数（与 `visible(..., filter: .waiting)` 同一处）。
    static func pendingCount(decisions: [DecisionItem], cards: [PendingCard], profile: String) -> Int {
        visible(decisions: decisions, cards: cards, profile: profile, filter: .waiting).count
    }

    /// 气泡文字：0 条隐藏（nil，不显示 "0"）；>99 显示 "99+"（与联系人列表的小胶囊同口径）。
    static func badgeText(_ count: Int) -> String? {
        guard count > 0 else { return nil }
        return count > 99 ? "99+" : "\(count)"
    }
}

/// 把手（标题栏 checklist 按钮）上的「待决策气泡」。
///
/// 文字由 `DecisionPanelMerge.badgeText` 给出；nil（= 0 条）时调用处不渲染 —— 数字为 0 不显示。
struct DecisionBadge: View {
    let text: String
    @Environment(\.colorScheme) private var scheme

    var body: some View {
        // 与联系人列表的待决胶囊同一个 tone（attention=橙，不是失败色）：待决是正常运营。
        let colors = chipColors(tone: .attention, dark: scheme == .dark)
        Text(text)
            .font(.system(size: ChipMetrics.fontSize, weight: Ux.label.weight))
            .foregroundStyle(Ux.color(raw: colors.fg))
            .padding(.horizontal, Ux.space2xs)
            .padding(.vertical, Ux.space2xs / 2)
            .background(Ux.color(raw: colors.bg))
            .clipShape(Capsule())
            .accessibilityLabel(L10n.t("待决策") + " " + text)
    }
}

// MARK: - 身份三元组

struct CardIdentity: Equatable {
    var node: String
    var profile: String
    var cardId: String

    /// 审批卡请求体：网关按 `card_id` 定位；`session_key` 是同一行的老式别名（旧卡兜底）。
    func approvalBody(sessionKey: String, choice: String) -> [String: Any] {
        ["node": node, "profile": profile, "card_id": cardId,
         "session_key": sessionKey, "choice": choice]
    }

    /// 交互卡请求体：`card_id/value` 再加身份三元组。
    func interactiveBody(value: String) -> [String: Any] {
        ["node": node, "profile": profile, "card_id": cardId, "value": value]
    }
}

// MARK: - 决策读写的路径 / 请求体（纯函数，单测卡住身份键）

enum DecisionRequest {
    static func decidePath(id: String) -> String { "/api/v1/decisions/" + id + "/decide" }
    static func deferPath(id: String) -> String { "/api/v1/decisions/" + id + "/defer" }
    static func decideBody(option: String, note: String) -> [String: Any] { ["option": option, "note": note] }
    static func deferBody(until: String?) -> [String: Any] {
        guard let until, !until.isEmpty else { return [:] }
        return ["until": until]
    }
}

// MARK: - 二次确认不变量

enum DecisionAction: Equatable {
    case decide(id: String, option: String, note: String)
    case deferDecision(id: String)
}

struct DecisionActionGate {
    private(set) var pending: DecisionAction?
    private(set) var performed: [DecisionAction] = []

    mutating func request(_ action: DecisionAction) { pending = action }
    mutating func cancel() { pending = nil }

    @discardableResult
    mutating func confirm() -> DecisionAction? {
        guard let action = pending else { return nil }
        pending = nil
        performed.append(action)
        return action
    }
}

// MARK: - 状态模型

@MainActor
final class DecisionPanelModel: ObservableObject {
    @Published var items: [DecisionItem] = []
    @Published var filter: DecisionFilter = .waiting
    @Published var loading = false
    @Published var loadError: String?
    @Published var actionError: String?
    @Published var busyId: String?

    let profile: String
    init(profile: String) { self.profile = profile }

    func load(api: GatewayAPI?) async {
        loading = true
        loadError = nil
        defer { loading = false }
        guard let api else { loadError = decisionLoadErrorText(statusCode: 0); items = []; return }
        do {
            items = try await api.decisions(profile: profile, status: filter.status)
        } catch let e as GatewayError {
            loadError = decisionLoadErrorText(statusCode: e.status); items = []
        } catch {
            loadError = decisionLoadErrorText(statusCode: 0); items = []
        }
    }

    func select(_ f: DecisionFilter, api: GatewayAPI?) async {
        filter = f
        await load(api: api)
    }

    func decide(id: String, option: String, note: String, api: GatewayAPI?) async {
        guard busyId == nil, let api else { return }
        busyId = id
        actionError = nil
        defer { busyId = nil }
        do {
            if let updated = try await api.decideDecision(id: id, option: option, note: note) { apply(updated) }
        } catch {
            actionError = "操作失败，请重试"
        }
    }

    func deferDecision(id: String, api: GatewayAPI?) async {
        guard busyId == nil, let api else { return }
        busyId = id
        actionError = nil
        defer { busyId = nil }
        do {
            if let updated = try await api.deferDecision(id: id) { apply(updated) }
        } catch {
            actionError = "操作失败，请重试"
        }
    }

    /// 把服务端回传的行就地折叠；待决策页签里非 pending 的行立刻消失（不整页重载）。
    private func apply(_ updated: DecisionItem) {
        items = items.map { $0.id == updated.id ? updated : $0 }
        if filter == .waiting && updated.status != "pending" {
            items = items.filter { $0.id != updated.id }
        }
    }
}

// MARK: - 视图

/// 决策面板（mac）。从聊天标题栏进入，与 Android 的右侧面板同一入口语义。
struct DecisionPanelView: View {
    @EnvironmentObject private var state: AppState
    @Environment(\.colorScheme) private var scheme
    @Environment(\.dismiss) private var dismiss

    @StateObject private var model: DecisionPanelModel
    /// 本地已知的待决审批/选择卡（由会话消息喂入），与把手气泡同一合并口径。
    var cards: [PendingCard] = []
    /// 三栏模式下由布局层关闭本栏（点标题的「关闭」）；nil 时是弹层（`完成` 走 `dismiss`）。
    var onClose: (() -> Void)?
    @State private var gate = DecisionActionGate()
    @State private var expandedId: String?
    @State private var choice = ""
    @State private var freeOption = ""
    @State private var note = ""

    init(profile: String, cards: [PendingCard] = [], onClose: (() -> Void)? = nil) {
        _model = StateObject(wrappedValue: DecisionPanelModel(profile: profile))
        self.cards = cards
        self.onClose = onClose
    }

    /// 面板真正渲染的行：服务端 decisions + 本地待决卡，按当前页签过滤（与气泡取数同一处）。
    private var visibleRows: [DecisionItem] {
        DecisionPanelMerge.visible(decisions: model.items, cards: cards,
                                   profile: model.profile, filter: model.filter)
    }

    var body: some View {
        VStack(spacing: 0) {
            header
            Divider()
            filterRow
            Divider()
            content
        }
        .frame(minWidth: Ux.rowMin * 5, minHeight: Ux.rowMin * 5)
        // 三栏模式下这一栏要铺满高度（否则是居中一个 320pt 的方块，栏底露出窗口底色）。
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        // M-386：面板底色与对话页同一套主题 surface（`ContentBackground.decisionPanel` ==
        // `ContentBackground.chat`），不再是被 macOS 弹层默认材质染深的那层。
        // 三栏模式下它也是这一栏自己的底色（栏宽由布局层给）。
        .background(ContentBackground.decisionPanel(scheme))
        .task { await model.load(api: state.gateway) }
        .confirmationDialog(Text(confirmTitle), isPresented: confirmPresented,
                            titleVisibility: .visible) {
            Button(L10n.t("确认")) { Task { await runConfirmed() } }
            Button(L10n.t("取消"), role: .cancel) { gate.cancel() }
        } message: { Text(confirmMessage) }
    }

    private var header: some View {
        HStack(spacing: Ux.spaceSm) {
            Text(L10n.t("决策面板")).font(Ux.title.font)
            Spacer()
            // 三栏模式：本栏是常驻的，用「关闭」收起它；弹层：用「完成」收起。
            if let onClose {
                Button(L10n.t("关闭")) { onClose() }.keyboardShortcut(.escape)
            } else {
                Button(L10n.t("完成")) { dismiss() }.keyboardShortcut(.escape)
            }
        }
        .padding(.horizontal, Ux.spaceMd).padding(.vertical, Ux.spaceSm)
    }

    private var filterRow: some View {
        HStack(spacing: Ux.spaceXs) {
            ForEach(DecisionFilter.allCases, id: \.self) { f in
                Button { Task { await model.select(f, api: state.gateway) } } label: {
                    Text(f.label).font(Ux.label.font)
                        .foregroundStyle(model.filter == f ? Ux.primary(scheme) : Ux.onSurfaceVariant(scheme))
                        .padding(.horizontal, Ux.spaceSm).padding(.vertical, Ux.space2xs)
                }
                .buttonStyle(.plain)
            }
            Spacer()
        }
        .padding(.horizontal, Ux.spaceMd).padding(.vertical, Ux.spaceXs)
    }

    @ViewBuilder
    private var content: some View {
        if model.loading && visibleRows.isEmpty {
            ProgressView().frame(maxWidth: .infinity, maxHeight: .infinity)
        } else if let e = model.loadError, visibleRows.isEmpty {
            VStack(spacing: Ux.spaceXs) {
                Text(e).font(Ux.bodySm.font).foregroundStyle(Ux.danger(scheme))
                Button(L10n.t("重试")) { Task { await model.load(api: state.gateway) } }
                    .buttonStyle(.plain).foregroundStyle(.tint)
            }.frame(maxWidth: .infinity, maxHeight: .infinity)
        } else if visibleRows.isEmpty {
            Text(L10n.t("没有待办")).font(Ux.body.font)
                .foregroundStyle(Ux.onSurfaceVariant(scheme))
                .frame(maxWidth: .infinity, maxHeight: .infinity)
        } else {
            ScrollView {
                VStack(alignment: .leading, spacing: Ux.spaceXs) {
                    if let e = model.actionError {
                        Text(e).font(Ux.label.font).foregroundStyle(Ux.danger(scheme))
                            .padding(.horizontal, Ux.spaceMd)
                    }
                    ForEach(Array(visibleRows.enumerated()), id: \.element.id) { index, d in
                        row(d, number: index + 1)
                        Divider()
                    }
                }
                .padding(.vertical, Ux.spaceXs)
            }
        }
    }

    private func row(_ item: DecisionItem, number: Int) -> some View {
        let pending = item.status == "pending"
        // 卡行不给 决策/延期（在它的聊天里回答）；真实决策才可操作。
        let takesAction = decisionRowTakesAction(item)
        return VStack(alignment: .leading, spacing: Ux.space2xs) {
            HStack(alignment: .firstTextBaseline, spacing: Ux.spaceXs) {
                Text("\(number)").font(Ux.label.font).foregroundStyle(Ux.onSurfaceVariant(scheme))
                Text(item.title.isEmpty ? item.id : item.title)
                    .font(Ux.body.font).lineLimit(2)
                Spacer()
                Text(decisionRowLabel(item))
                    .font(Ux.label.font)
                    .foregroundStyle(pending ? Ux.primary(scheme) : Ux.onSurfaceVariant(scheme))
            }
            // 卡的期限由节点管（在聊天/队列里强制），面板不给它编一个等待时钟：⏰ 行只给真实决策。
            if pending && item.cardKind == nil {
                Text(formatWaiting(waitingMs: item.waitingMs))
                    .font(Ux.label.font).foregroundStyle(Ux.onSurfaceVariant(scheme))
            }
            if let rec = item.recommendation, !rec.isEmpty {
                Text("建议 " + rec).font(Ux.bodySm.font)
                    .foregroundStyle(Ux.onSurfaceVariant(scheme)).lineLimit(1)
            }
            if takesAction {
                actionRow(item)
                if expandedId == item.id { decideForm(item) }
            }
        }
        .padding(.horizontal, Ux.spaceMd).padding(.vertical, Ux.spaceXs)
    }

    private func actionRow(_ item: DecisionItem) -> some View {
        HStack(spacing: Ux.spaceXs) {
            Button(expandedId == item.id ? L10n.t("收起") : L10n.t("决策")) {
                expandedId = expandedId == item.id ? nil : item.id
                choice = ""; freeOption = ""; note = ""
            }
            .buttonStyle(.plain).foregroundStyle(.tint)
            .disabled(model.busyId != nil)
            Button(L10n.t("延期")) { gate.request(.deferDecision(id: item.id)) }
                .buttonStyle(.plain).foregroundStyle(.tint)
                .disabled(model.busyId != nil)
            Spacer()
        }
    }

    private func decideForm(_ item: DecisionItem) -> some View {
        VStack(alignment: .leading, spacing: Ux.space2xs) {
            if item.options.isEmpty {
                TextField(L10n.t("决定"), text: $freeOption).textFieldStyle(.roundedBorder)
            } else {
                ForEach(item.options, id: \.self) { opt in
                    Button { choice = opt } label: {
                        HStack(spacing: Ux.space2xs) {
                            Image(systemName: choice == opt ? "largecircle.fill.circle" : "circle")
                            Text(opt)
                        }.contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                    .foregroundStyle(choice == opt ? Ux.primary(scheme) : Ux.onSurface(scheme))
                }
            }
            TextField(L10n.t("备注（可选）"), text: $note).textFieldStyle(.roundedBorder)
            Button(model.busyId == item.id ? L10n.t("提交中…") : L10n.t("提交")) {
                let chosen = item.options.isEmpty ? freeOption.trimmingCharacters(in: .whitespaces) : choice
                guard !chosen.isEmpty else { return }
                gate.request(.decide(id: item.id, option: chosen, note: note.trimmingCharacters(in: .whitespaces)))
            }
            .buttonStyle(.plain).foregroundStyle(.tint)
            .disabled(model.busyId != nil || chosenValue(item).isEmpty)
        }
    }

    private func chosenValue(_ item: DecisionItem) -> String {
        item.options.isEmpty ? freeOption.trimmingCharacters(in: .whitespaces) : choice
    }

    private var confirmPresented: Binding<Bool> {
        Binding(get: { gate.pending != nil }, set: { if !$0 { gate.cancel() } })
    }

    private var confirmTitle: String {
        switch gate.pending {
        case .decide: return L10n.t("裁决这条决策？")
        case .deferDecision: return L10n.t("顺延这条决策？")
        case nil: return ""
        }
    }

    private var confirmMessage: String {
        switch gate.pending {
        case .decide(_, let option, _): return String(format: L10n.t("将记录选择「%@」，网关确认后变为已决策。"), option)
        case .deferDecision: return L10n.t("将把这条决策延后，保持服务端已有的到期时间。")
        case nil: return ""
        }
    }

    private func runConfirmed() async {
        guard let action = gate.confirm() else { return }
        switch action {
        case .decide(let id, let option, let note):
            await model.decide(id: id, option: option, note: note, api: state.gateway)
            expandedId = nil; choice = ""; freeOption = ""; self.note = ""
        case .deferDecision(let id):
            await model.deferDecision(id: id, api: state.gateway)
        }
    }
}

// MARK: - CLI 探针

enum DecisionPanelProbe {
    /// 真链路探针：`--decisions-probe <profile> [create]`（造临时决策 → 裁决 → 再读列表确认已决）。
    static func runAndExit(_ args: [String]) -> Never {
        Task { @MainActor in
            func bad(_ why: String) -> Never { Log.out("decisions-probe FAILED: \(why)"); exit(1) }
            let profile = args.first ?? ""
            guard !profile.isEmpty else { bad("用法 --decisions-probe <profile> [create]") }
            let create = args.contains("create")
            guard let stored = CredentialsStore.load() else { bad("没有凭据") }
            let creds = await CredentialsStore.refresh(stored)
            CertPin.configure(pins: creds.allPins)
            let base = await Endpoints.resolve(creds)
            let api = GatewayAPI(base: base, deviceId: creds.deviceId, secret: creds.secret)
            Log.out("endpoint: \(base) profile: \(profile)")
            do {
                let all = try await api.decisions(profile: profile, status: nil)
                Log.out("decisions all=\(all.count) pending=\(all.filter { $0.status == "pending" }.count)")
                if let first = all.first {
                    Log.out("first: id=\(first.id) status=\(first.status) session_id=\(first.sessionId ?? "-") "
                          + "message_seq=\(first.messageSeq.map(String.init) ?? "-") title=\(first.title)")
                }
                if create {
                    guard let made = try await api.createDecision(
                        profile: profile, title: "mac-M2-probe-\(Int(Date().timeIntervalSince1970))",
                        options: ["批准", "拒绝"]) else { bad("create 没有返回 decision") }
                    Log.out("created: id=\(made.id) status=\(made.status)")
                    guard let decided = try await api.decideDecision(id: made.id, option: "批准", note: "M-2 probe") else {
                        bad("decide 没有返回 decision")
                    }
                    Log.out("decided(returned): id=\(decided.id) status=\(decided.status) option=\(decided.decidedOption ?? "-")")
                    let after = try await api.decisions(profile: profile, status: nil)
                    guard let row = after.first(where: { $0.id == made.id }) else { bad("relist 里找不到 \(made.id)") }
                    Log.out("relisted: id=\(row.id) status=\(row.status) option=\(row.decidedOption ?? "-")")
                }
                Log.out("decisions-probe ok")
                exit(0)
            } catch {
                bad(error.localizedDescription)
            }
        }
        dispatchMain()
    }

    /// 审批卡探针：`--approval-probe <node/profile>`。用对齐身份 POST `/api/v1/approval` 打印状态码；
    /// 只对**已 resolved** 的卡发（409，不转发），否则发合成 id（404），绝不点活的审批。
    static func runApprovalAndExit(_ key: String) -> Never {
        Task { @MainActor in
            func bad(_ why: String) -> Never { Log.out("approval-probe FAILED: \(why)"); exit(1) }
            let parts = key.split(separator: "/", maxSplits: 1).map(String.init)
            guard parts.count == 2, let stored = CredentialsStore.load() else { bad("用法 --approval-probe <node/profile>") }
            let creds = await CredentialsStore.refresh(stored)
            CertPin.configure(pins: creds.allPins)
            let api = GatewayAPI(base: await Endpoints.resolve(creds), deviceId: creds.deviceId, secret: creds.secret)
            func post(_ id: CardIdentity, _ session: String, _ choice: String) async throws {
                let body = id.approvalBody(sessionKey: session, choice: choice)
                let json = String(data: try JSONSerialization.data(withJSONObject: body), encoding: .utf8) ?? "{}"
                let (code, text) = try await api.bridgeRequest(path: "/api/v1/approval", method: "POST", body: json)
                Log.out("POST /api/v1/approval identity=(\(id.node),\(id.profile),\(id.cardId.isEmpty ? "-" : id.cardId)) -> status=\(code) body=\(text.prefix(160))")
            }
            do {
                let rows = try await api.messages(node: parts[0], profile: parts[1], sinceSeq: 0, limit: 500)
                let resolved = rows.last { $0.kind == "approval" && ($0.resolvedChoice != nil || ($0.meta?["resolved_choice"] as? String)?.isEmpty == false) }
                if resolved != nil {
                    try await post(CardIdentity(node: parts[0], profile: parts[1], cardId: (resolved?.meta?["card_id"] as? String) ?? ""),
                                   (resolved?.meta?["session_key"] as? String) ?? "", "once")
                } else {
                    Log.out("no resolved approval card; synthetic id (safe) + missing-identity contrast")
                    try await post(CardIdentity(node: parts[0], profile: parts[1], cardId: "M2-none-\(Int(Date().timeIntervalSince1970))"), "M2-none", "once")
                    try await post(CardIdentity(node: parts[0], profile: parts[1], cardId: ""), "", "once")
                }
                Log.out("approval-probe ok")
                exit(0)
            } catch {
                bad(error.localizedDescription)
            }
        }
        dispatchMain()
    }
}
