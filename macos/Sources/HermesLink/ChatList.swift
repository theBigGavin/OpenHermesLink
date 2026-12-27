import SwiftUI
import Combine

/// 多选状态单独一个对象：它只影响气泡上的勾选框，不该让整个 ChatView 重算。
final class ChatSelection: ObservableObject {
    @Published var selecting = false
    @Published var selected: Set<String> = []

    /// 进入多选模式（气泡长按/右键菜单里的「多选」）。入口以前不存在，`selecting` 只在
    /// 离屏渲染样例里被写 true —— 工具条因此是死代码。
    func begin() { selecting = true }
    func toggle(_ id: String) {
        if selected.contains(id) { selected.remove(id) } else { selected.insert(id) }
    }
    func clear() { selecting = false; selected = [] }
}

/// 消息列表：**只负责渲染**。
///
/// 2026-11 起是**逆序模型**（M-1c-1）：数据最新在前，`ScrollView` 整体垂直翻转、每一行再翻回来，
/// 于是内容偏移 0 就是视觉底部。贴底 = offset 归零；新消息插在内容坐标 0，视口不需要被"追"。
/// 每行把自己在**内容坐标**里的 frame 报给 `ChatScroller`（纯滚动不变），保存位置时再换算屏顶行。
struct ChatList: View {
    @EnvironmentObject private var state: AppState
    @Environment(\.contentColumnWidth) private var contentColumnWidth
    @ObservedObject var scroll: ChatScroller
    @ObservedObject var selection: ChatSelection

    let contact: Contact
    /// 已准备好的渲染行（时间戳位、日期分隔、未读起点都算好），顺序仍是**时间正序**。
    /// 视图在这里翻成最新在前；这样 `ChatGrouping` 的组末时间戳语义不用跟着反。
    let prepared: [ChatListRow]
    /// 点「加载更早的消息」时把渲染窗口放大一页（数据由 AppState.loadOlder 取）。
    var onLoadOlder: () -> Void = {}

    /// 变化侦测仍按原始行算（`prepared` 是派生值）。
    private var rows: [Msg] { prepared.map(\.msg) }   // 只给 onChange 侦测用（prepared 变了才用）

    private var session: ChatScroller.Session {
        .init(key: contact.id, node: contact.node, profile: contact.profile)
    }
    private var running: Bool { state.typing[contact.id] == true }

    var body: some View {
        // 气泡上限从布局层注入的**聊天栏宽度**取（`LocalContentWidthDp` 的同一语义），
        // 不再自己量窗口：同一份几何只算一次，第二处量法会跟它打架。
        let maxWidth = ChatMetrics.bubbleMaxWidth(
            columnWidth: AdaptiveLayout.columnWidth(contentColumnWidth)
        )
        let visual = ChatListModel.visualOrder(prepared)   // 最新 → 最旧
        // A-383：整段会话的图片附件（跨消息，时间顺序），点开大图后在这串里左右切换。
        // 每帧只算一次，别在 ForEach 闭包里逐行重算。
        let gallery = SessionImagePager.images(in: state.threads[contact.id] ?? [])
        ScrollViewReader { proxy in
                ScrollView {
                    LazyVStack(alignment: .leading, spacing: ChatMetrics.rowSpacing) {
                        // --- 视觉底部（内容坐标 0）---
                        // 真正的底：最后一个元素之后。滚到最后一条**消息**会停在它身上 ——
                        // 下面还有流式草稿与「正在输入…」，看起来就是"发了消息却没到底"
                        //（owner 2026-10-30）。反序模型里它是最先渲染的一项。
                        Color.clear.frame(height: 1).id("tail")
                        // 流式草稿是"还没落库的最新回复"，位置在最新消息之下、底哨兵之上。
                        if let draft = state.streamDraft[contact.id], !draft.isEmpty {
                            AppBubble(fromMe: false, maxWidth: maxWidth,
                                      fixedWidth: TextMeasure.width(draft, size: Ux.bodySmSp) + ChatMetrics.bubbleHorizontalPadding + 2,
                                      contentPadding: ChatMetrics.bubblePadding) {
                                MarkdownText(source: draft).opacity(0.8)
                            } footer: { EmptyView() }
                                .scaleEffect(x: 1, y: -1)       // 抵消 ScrollView 的翻转
                                .id("draft")
                        }

                        // --- 消息：最新 → 最旧 ---
                        ForEach(visual) { row in
                            MessageRow(msg: row.msg, quote: state.quote(for: row.msg),
                                       delivered: (state.delivered[contact.id] ?? 0) >= row.msg.seq && row.msg.seq > 0,
                                       maxWidth: maxWidth,
                                       imageGroup: gallery,
                                       selecting: selection.selecting,
                                       isSelected: selection.selected.contains(row.msg.id),
                                       showsStamp: row.showsStamp,
                                       withdrawDeadline: state.withdrawDeadline[row.msg.msgId],
                                       liveModel: state.runtimeModels[contact.id].map { (provider: $0.provider, model: $0.model) },
                                       onToggleSelect: { selection.toggle(row.msg.id) },
                                       onAnswer: { choice in
                                Task { await state.answerCard(row.msg, choice: choice) }
                            }, onResolveCard: { m, value in await state.resolveCard(m, value: value) })
                            // 位置记忆用内容坐标 frame：纯滚动时这个值不变，不用每帧写锚点。
                            .background(RowFrameProbe(id: row.id))
                            .scaleEffect(x: 1, y: -1)
                            .contextMenu {
                                if !selection.selecting {
                                    Button(L10n.t("多选")) { selection.begin() }
                                }
                                Button("回复") { state.replyingTo = row.msg }
                                if row.msg.isMine, !row.msg.deleted, !row.msg.msgId.isEmpty {
                                    if state.withdrawable.contains(row.msg.msgId) {
                                        Button(L10n.t("撤回")) { state.withdraw(row.msg) }
                                        Button(L10n.t("立即发送")) { state.fireNow(row.msg) }
                                    }
                                    Button(L10n.t("删除"), role: .destructive) { Task { await state.delete(row.msg) } }
                                }
                                Button(L10n.t("复制文字")) {
                                    NSPasteboard.general.clearContents()
                                    NSPasteboard.general.setString(row.msg.text, forType: .string)
                                }
                            }
                            .id(row.msg.id)

                            // 反序模型里"行的上方"= LazyVStack 里排在这一行之后。
                            // 所以日期/未读分隔要写在 MessageRow **后面**，视觉上才会落在它上面。
                            if let label = row.dayLabel {
                                DayDivider(label: label)
                                    .padding(.vertical, Ux.space2xs)
                                    .scaleEffect(x: 1, y: -1)
                            }
                            if row.startsUnread {
                                HStack(spacing: Ux.spaceXs) {
                                    Rectangle().fill(Color.accentColor.opacity(0.5)).frame(height: 1)
                                    Text("未读消息").font(.system(size: 10, weight: .medium))
                                        .foregroundStyle(Color.accentColor)
                                    Rectangle().fill(Color.accentColor.opacity(0.5)).frame(height: 1)
                                }
                                .padding(.vertical, Ux.space2xs)
                                .scaleEffect(x: 1, y: -1)
                            }
                        }

                        // --- 视觉顶部：加载更早（按 Android：点了才加载）---
                        // 这里原来有个「顶部哨兵」自动续页，查过 Android 源码并不是这样：
                        // 它只有一个「加载更早的消息」按钮。自动续页会把上方内容顶高、再被拉回底部。
                        HStack {
                            Spacer()
                            Button {
                                onLoadOlder()
                                Task { await state.loadOlder() }
                            } label: { Label(L10n.t("加载更早的消息"), systemImage: "arrow.up.circle") }
                                .buttonStyle(.plain)
                                .font(.caption)
                                .foregroundStyle(.secondary)
                            Spacer()
                        }
                        .padding(.vertical, Ux.space2xs)
                        .scaleEffect(x: 1, y: -1)
                    }
                    .padding(ChatMetrics.listPadding)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    // 名字挂在**带内边距的内容**上：行的 frame 包含了 padding，
                    // 与 NSScrollView 的文档坐标同一原点（保存位置时直接比较）。
                    .coordinateSpace(name: "chatContent")
                    .background(ScrollProbe(handle: scroll.handle).frame(width: 0, height: 0))
                }
                // 逆序布局的核心：把整个滚动视口翻过来。行再各自翻回去（上面每项都有
                // `.scaleEffect(x: 1, y: -1)`），于是文本是正的、内容坐标 0 在视觉底部。
                .scaleEffect(x: 1, y: -1)
                // 翻转后系统滚动条的位置也是反的（贴底时滑块在顶部），干脆不画。
                .scrollIndicators(.hidden)
                .onPreferenceChange(ChatRowFramesKey.self) { scroll.noteRowFrames($0) }
                .overlay(alignment: .bottomTrailing) {
                    if !scroll.pinned {
                        Button { scroll.jumpToTail(session, proxy: proxy) } label: {
                            Image(systemName: "chevron.down")
                                .font(.system(size: 12, weight: .semibold))
                                .padding(Ux.spaceXs)
                                .background(.regularMaterial, in: Circle())
                                .overlay(Circle().stroke(Color.secondary.opacity(0.25)))
                        }
                        .buttonStyle(.plain)
                        .padding(.trailing, Ux.spaceMd)
                        .padding(.bottom, Ux.spaceSm)
                        .help("回到最新")
                    }
                }
                .clipped()
                // 新消息：自己发的必跟；别人的只在自己贴底时跟（判据在 ChatScroller 里）。
                // 变化侦测直接从已算好的 `prepared` 读，不再 `map(\.msg)` 出整表 —— 那个
                // 计算属性只为拿 last id / count 会每帧多分配一次 n 元数组（400 行 × 每次 body）。
                .onChange(of: prepared.last?.msg.id) { _, _ in
                    scroll.lastRowChanged(session, rows: rows, proxy: proxy)
                }
                .onChange(of: running) { _, now in
                    scroll.runningChanged(session, active: now, rows: rows, proxy: proxy)
                }
                .onChange(of: state.streamDraft[contact.id]?.count ?? 0) { _, _ in
                    scroll.draftChanged(session, rows: rows)
                }
                .onChange(of: state.scrollTarget) { _, target in
                    guard let target else { return }
                    scroll.jump(to: target, rows: rows, proxy: proxy)
                    state.scrollTarget = nil
                }
                .onAppear {
                    scroll.loadOlder = { await state.loadOlder() }
                    scroll.open(session, rows: rows, proxy: proxy)
                }
                .onChange(of: prepared.count) { _, _ in
                    scroll.rowsChanged(session, rows: rows, proxy: proxy)
                }
                .onDisappear {
                    scroll.saveNow(session, rows: rows)
                    scroll.cancelAll()
                }
            }
    }
}
