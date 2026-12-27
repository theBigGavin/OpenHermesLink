import SwiftUI

/// 聊天区的版式，逐条对齐 Android 的 `ui/Components.kt` + `ChatScreen.kt`。
///
/// 这里单独成文件的原因有两个：Mac 的 ChatView 之前把版式散在 body 里（时间戳在气泡外、
/// 宽度写死 620、没有 footer 槽），既对不上设计 token 也没法单独渲染检查；
/// 而 Android 那套已经是用户用了几个月、反复调过的。所以这层是**移植**，不是重新设计：
///
///   * 气泡最大宽度 = 列宽 × 0.82 − 24（`bubbleMaxWidthDp`）；
///   * 气泡内边距水平 12 / 垂直 8（`ChatMetrics.bubblePadding`），圆角 12（`Ux.radiusCard`）；
///   * 时间与状态在**气泡内**右下角（`footer` 槽），不在气泡下方另起一行；
///   * 气泡之间 8，列表四周 12；
///   * 日期分隔整行居中，下方留 8。
enum ChatMetrics {
    /// 比例与 24pt 沟槽的唯一来源是 `AdaptiveLayout`（M-2d 起与 Android 共用一条规则）。
    static let bubbleWidthFraction = AdaptiveLayout.bubbleWidthFraction
    static let bubbleGutter = AdaptiveLayout.bubbleGutterDp
    /// 与 Android `AppBubble` 的签名默认值同源：
    /// `PaddingValues(horizontal = Ux.spaceSm, vertical = Ux.spaceXs)`。
    static let bubblePadding = EdgeInsets(top: Ux.spaceXs, leading: Ux.spaceSm,
                                          bottom: Ux.spaceXs, trailing: Ux.spaceSm)
    /// 宽度公式只关心水平内边距（正文自然宽 + 左右留白）。
    static var bubbleHorizontalPadding: CGFloat {
        bubblePadding.leading + bubblePadding.trailing
    }
    static let rowSpacing: CGFloat = Ux.spaceXs
    static let listPadding: CGFloat = Ux.spaceSm
    static let radius: CGFloat = Ux.radiusCard
    /// 附件下载进度条宽（M-457）：与右侧百分比读数并排的一小段。
    /// 取 token 组合而非裸 30（G8 禁裸尺寸），值仍是 30pt（XL 32 − 2XS 的一半）。
    static let attachmentProgressWidth: CGFloat = Ux.spaceXl - Ux.space2xs / 2

    /// 纯函数，能单测：列宽 → 气泡上限。
    static func bubbleMaxWidth(columnWidth: CGFloat) -> CGFloat {
        AdaptiveLayout.bubbleMaxWidth(columnWidth: columnWidth)
    }
}

/// 文本自然宽度（不折行时有多宽）。
///
/// SwiftUI 的 `Text` 会填满给它的宽度，所以"最大宽度 + 靠左"画出来的短消息仍然是满宽的
/// 大空盒（渲染截图里"好，继续推进"占了 82% 列宽就是这个原因）。气泡要按内容收缩，
/// 就得先知道这段文字本身多宽。
enum TextMeasure {
    // 实测一次 `boundingRect` 对 600 字符要 6.3ms（性能测试里量到的）：气泡宽度的自然宽度
    // 每行都要问一次，长文本 + 频繁重绘就是几百毫秒。文本不变 → 结果可缓存。
    nonisolated(unsafe) private static var cache: [String: CGFloat] = [:]
    nonisolated(unsafe) private static var order: [String] = []
    private static let limit = 1200
    private static let lock = NSLock()

    static func width(_ text: String, size: CGFloat, weight: NSFont.Weight = .regular) -> CGFloat {
        guard !text.isEmpty else { return 0 }
        let key = "\(Double(size))|\(weight.rawValue)|\(text)"
        lock.lock()
        if let hit = cache[key] { lock.unlock(); return hit }
        lock.unlock()
        let font = NSFont.systemFont(ofSize: size, weight: weight)
        let attr = NSAttributedString(string: text, attributes: [.font: font])
        let box = attr.boundingRect(with: CGSize(width: CGFloat.greatestFiniteMagnitude,
                                                height: CGFloat.greatestFiniteMagnitude),
                                   options: [.usesLineFragmentOrigin, .usesFontLeading])
        let value = ceil(box.width)
        lock.lock()
        if cache[key] == nil {
            cache[key] = value
            order.append(key)
            if order.count > limit { cache.removeValue(forKey: order.removeFirst()) }
        }
        lock.unlock()
        return value
    }
}

/// 气泡自然宽度：正文、时间戳、footer（撤回倒计时 + 送达状态）三者取最宽，再统一加内边距。
///
/// 曾经的缺陷：只量了正文与时间戳，footer 却按"独立一套"的宽度算 —— 文本很短（「好的」）时
/// footer 的固有宽度大于钉死的气泡宽度，撤回倒计时被挤没。现在 footer 的尺寸常量、间距与
/// `TextMeasure` 都集中在这里，`ChatView` 的 footer 渲染也引用同一组常量，不再有两套。
enum BubbleWidth {
    /// footer 内各项目之间的间距（与 `ChatView` 的 HStack spacing 一致）。
    static let footerSpacing = Ux.space2xs - 1
    /// 撤回芯片内部：图标与秒数之间的间距。
    static let withdrawSpacing = Ux.hairline * 2
    /// 时间戳字号（与 `ChatView` footer 一致）。
    static let stampSize = Ux.labelSp - 2
    /// 撤回倒计时秒数字号。
    static let withdrawSize = Ux.labelSp - 2
    /// 送达状态图标字号。
    static let statusIconSize = Ux.labelSp - 3
    /// 撤回时钟图标字号。
    static let withdrawIconSize = Ux.labelSp - 3

    /// SF Symbol 的固定占位：`TextMeasure` 只量文字，图标按字号留位（略放宽，宁可多留）。
    static func iconWidth(_ size: CGFloat) -> CGFloat { ceil(size * 1.4) }

    /// footer 的固有宽度（不折行时）。`withdrawSeconds` 为 nil 表示没有撤回芯片。
    static func footerWidth(showsStamp: Bool, stamp: String?, isMine: Bool, withdrawSeconds: Int?) -> CGFloat {
        var items: [CGFloat] = []
        if let withdrawSeconds {
            items.append(iconWidth(withdrawIconSize) + withdrawSpacing
                         + TextMeasure.width("\(withdrawSeconds)s", size: withdrawSize, weight: .medium))
        }
        if showsStamp, let stamp, !stamp.isEmpty {
            items.append(TextMeasure.width(stamp, size: stampSize))
        }
        if isMine {
            items.append(iconWidth(statusIconSize))
        }
        guard !items.isEmpty else { return 0 }
        return items.reduce(0, +) + footerSpacing * CGFloat(items.count - 1)
    }

    /// 纯文本消息的自然宽度；nil = 交给 `maxWidth` 填满（卡片 / 块级结构 / 超长文本）。
    static func naturalWidth(rawText: String,
                             deleted: Bool,
                             isCard: Bool,
                             hasBlockMarkup: Bool,
                             showsStamp: Bool,
                             stamp: String?,
                             isMine: Bool,
                             withdrawSeconds: Int?,
                             maxWidth: CGFloat) -> CGFloat? {
        // 卡片一律用满宽：按文字量宽度会把它挤成一条窄带（组名/模型名全被省略号截断）。
        if isCard { return nil }
        let footer = footerWidth(showsStamp: showsStamp, stamp: stamp,
                                 isMine: isMine, withdrawSeconds: withdrawSeconds)
        if deleted {
            let body = TextMeasure.width("消息已删除", size: Ux.labelSp)
            return max(body, footer) + ChatMetrics.bubbleHorizontalPadding + 2
        }
        let plain = MarkdownParser.plain(rawText)
        guard !plain.isEmpty, !rawText.contains("```"), !rawText.contains("|"), !hasBlockMarkup else { return nil }
        // 只要判断"会不会撞到上限"：超过上限就用满宽，没必要把整段（可能几千字）量一遍。
        if plain.count > 240 {
            let head = TextMeasure.width(String(plain.prefix(240)), size: Ux.bodySmSp) + ChatMetrics.bubbleHorizontalPadding + 2
            if head >= maxWidth { return nil }
        }
        let body = TextMeasure.width(plain, size: Ux.bodySmSp)
        return max(body, footer) + ChatMetrics.bubbleHorizontalPadding + 2
    }
}

/// 离屏渲染开关：ImageRenderer 不会渲染 ScrollView 的内容，截图里那段就是空白。
/// 真机界面用 ScrollView（内容可能很长），渲染时换成普通 VStack。
private struct EagerRenderKey: EnvironmentKey {
    static let defaultValue = false
}

extension EnvironmentValues {
    var eagerRender: Bool {
        get { self[EagerRenderKey.self] }
        set { self[EagerRenderKey.self] = newValue }
    }
}

extension Color {
    /// 设计 token 里存的是 0xAARRGGBB 的字面量（Android 侧是 Long），这里按同一个数值还原。
    init(hex: UInt32) {
        self.init(.sRGB,
                  red: Double((hex >> 16) & 0xFF) / 255,
                  green: Double((hex >> 8) & 0xFF) / 255,
                  blue: Double(hex & 0xFF) / 255,
                  opacity: 1)
    }
}

/// 日期分隔的文案与样式，逐条对齐 Android 的 `ChatGrouping.dayLabel` + `DayDivider`。
///
/// Android 的规则：今天→「今天」，昨天→「昨天」，更早→「星期三 · 10月26日」（跨年才带年份），
/// 而且它是一枚**胶囊**（surfaceVariant 底、8 圆角、12/4 内边距），不是一行灰字。
enum DayLabel {
    static func text(_ raw: String?, now: Date = Date(), calendar: Calendar = .current) -> String {
        guard let date = MessageRow.date(raw) else { return "" }
        if calendar.isDateInToday(date) { return "今天" }
        if calendar.isDateInYesterday(date) { return "昨天" }
        let zh = Locale(identifier: "zh_Hans_CN")
        let weekday = DateFormatter()
        weekday.locale = zh
        weekday.dateFormat = "EEEE"
        let sameYear = calendar.component(.year, from: date) == calendar.component(.year, from: now)
        let day = DateFormatter()
        day.locale = zh
        day.dateFormat = sameYear ? "M月d日" : "yyyy年M月d日"
        return "\(weekday.string(from: date)) · \(day.string(from: date))"
    }
}

/// 居中的日期胶囊。
struct DayDivider: View {
    let label: String
    @Environment(\.colorScheme) private var scheme

    var body: some View {
        Text(label)
            .font(Ux.label.font)
            .foregroundStyle(.secondary)
            .padding(.horizontal, Ux.spaceSm)
            .padding(.vertical, Ux.space2xs)
            .background(Ux.surfaceContainer(scheme))
            .clipShape(RoundedRectangle(cornerRadius: Ux.radiusField, style: .continuous))
            .frame(maxWidth: .infinity, alignment: .center)
    }
}

/// 会话正文：日期分隔 + 气泡 + 流式草稿 + “正在输入”。
///
/// 只依赖传进来的数据（不碰 AppState），所以既给真界面用，也能被 `--render-shot` 渲染成 PNG
/// —— 这台机器没有屏幕录制权限，靠截图核对布局是唯一可靠的办法。
struct ChatTranscript: View {
    let rows: [Msg]
    let quoteFor: (Msg) -> Msg?
    let deliveredUpTo: Int64
    let running: Bool
    let draft: String?
    @Environment(\.colorScheme) private var scheme
    var onAnswer: (Msg, String) -> Void = { _, _ in }
    /// true = 不用 ScrollView/LazyVStack。ImageRenderer 离屏渲染不会触发懒加载，
    /// 用它截图时必须走这条路，否则渲染出来是一片空白（第一次就踩了）。
    var eager: Bool = false
    /// 未读起点（打开会话时的已读位）。>0 时在第一条未读前画分隔线。
    var unreadFrom: Int64 = 0
    var selecting = false
    var selected: Set<String> = []
    @Environment(\.contentColumnWidth) private var contentColumnWidth
    private var stamps: [Bool] { ChatGrouping.stamps(for: rows) }

    var body: some View {
        let maxWidth = ChatMetrics.bubbleMaxWidth(
            columnWidth: AdaptiveLayout.columnWidth(contentColumnWidth)
        )
        if eager {
            VStack(alignment: .leading, spacing: ChatMetrics.rowSpacing) { rowsAndDraft(maxWidth: maxWidth) }
                .padding(ChatMetrics.listPadding)
                .frame(maxWidth: .infinity, alignment: .leading)
        } else {
            ScrollView {
                LazyVStack(alignment: .leading, spacing: ChatMetrics.rowSpacing) { rowsAndDraft(maxWidth: maxWidth) }
                    .padding(ChatMetrics.listPadding)
                    .frame(maxWidth: .infinity, alignment: .leading)
            }
        }
    }

    @ViewBuilder
    private func rowsAndDraft(maxWidth: CGFloat) -> some View {
        ForEach(Array(rows.enumerated()), id: \.element.id) { idx, m in
            // 先日期（新的一天开始），再未读线：顺序反了会让人以为"未读属于前一天"。
            if idx == 0 || !MessageRow.sameDay(rows[idx - 1].at, m.at) {
                DayDivider(label: DayLabel.text(m.at))
                    .padding(.top, idx == 0 ? 0 : Ux.spaceSm / 2)
                    .padding(.bottom, Ux.space2xs)
            }
            if unreadFrom > 0, m.seq >= unreadFrom, idx == 0 || rows[idx - 1].seq < unreadFrom {
                HStack(spacing: Ux.spaceXs) {
                    Rectangle().fill(Color.accentColor.opacity(0.5)).frame(height: 1)
                    Text("未读消息").font(.system(size: Ux.labelSp - 2, weight: .medium))
                        .foregroundStyle(Color.accentColor)
                    Rectangle().fill(Color.accentColor.opacity(0.5)).frame(height: 1)
                }
                .padding(.vertical, Ux.space2xs)
            }
            MessageRow(msg: m, quote: quoteFor(m),
                       delivered: m.seq > 0 && m.seq <= deliveredUpTo,
                       maxWidth: maxWidth,
                       selecting: selecting,
                       isSelected: selected.contains(m.id),
                       showsStamp: stamps.indices.contains(idx) ? stamps[idx] : true,
                       onToggleSelect: nil,
                       onAnswer: { choice in onAnswer(m, choice) },
                       onResolveCard: { _, _ in nil })
                .id(m.id)
        }
        if let draft, !draft.isEmpty {
            AppBubble(fromMe: false, maxWidth: maxWidth,
                      fixedWidth: TextMeasure.width(draft, size: Ux.bodySmSp) + ChatMetrics.bubbleHorizontalPadding + 2,
                      contentPadding: ChatMetrics.bubblePadding) {
                MarkdownText(source: draft).opacity(0.75)
            } footer: { EmptyView() }
        }
        if running {
            HStack(spacing: Ux.space2xs + 1) {
                ProgressView().controlSize(.mini)
                Text("正在输入…").font(.system(size: Ux.labelSp - 1)).foregroundStyle(.secondary)
            }
            .padding(.horizontal, Ux.spaceSm - 2).padding(.vertical, Ux.space2xs + 1)
            .background(Ux.surfaceContainer(scheme))
            .clipShape(Capsule())
            .padding(.top, Ux.hairline * 2)
        }
    }
}
