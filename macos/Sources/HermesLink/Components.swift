import SwiftUI

/// 产品实际区分的五种状态。颜色分离是规格规则，不是审美选择（对应 Android
/// `ui/Components.kt` 的 `enum class ChipTone { Neutral, Primary, Attention, Danger, Live }`）。
enum ChipTone: String, CaseIterable, Sendable {
    case neutral
    case primary
    case attention
    case danger
    case live
}

/// 胶囊底色 + 前景色，逐值与 Android `chipColors(tone, dark)`（`Components.kt:40`）一致。
/// 纯函数，便于单测；`dark` 由调用处按当前 `ColorScheme` 传入。
func chipColors(tone: ChipTone, dark: Bool) -> (bg: UInt32, fg: UInt32) {
    switch tone {
    case .neutral:
        return dark
            ? (Ux.surfaceRaisedDark, Ux.onSurfaceVariantDark)
            : (Ux.surfaceRaisedLight, Ux.onSurfaceVariantLight)
    case .primary:
        return dark
            ? (Ux.primaryContainerDark, Ux.onPrimaryDark)
            : (Ux.primaryContainerLight, Ux.onPrimaryLight)
    case .attention:
        return dark
            ? (Ux.attentionDark, Ux.onPrimaryDark)
            : (Ux.attentionLight, Ux.onPrimaryLight)
    case .danger:
        return dark
            ? (Ux.dangerDark, Ux.onPrimaryDark)
            : (Ux.dangerLight, Ux.onPrimaryLight)
    case .live:
        return dark
            ? (Ux.liveDark, Ux.onPrimaryDark)
            : (Ux.liveLight, Ux.onPrimaryLight)
    }
}

/// `StateChip` 的排版来源。测试直接断言它们取自 `Ux`，而不是在视图里写一遍数字。
enum ChipMetrics {
    static let horizontalPadding = Ux.spaceXs
    static let verticalPadding = Ux.space2xs
    static let fontSize = Ux.labelSp
}

/// 状态胶囊：「⏳ 3 项待决」「在线」「失败」。
///
/// 对应 Android `Components.kt:187 StateChip(text, tone, dark, modifier)`：五档 tone、
/// 8/4 内边距、12sp label、单行省略。`accessibilityLabel` 让设备门禁能读到同一句话。
struct StateChip: View {
    let text: String
    var tone: ChipTone = .neutral
    @Environment(\.colorScheme) private var scheme

    var body: some View {
        let colors = chipColors(tone: tone, dark: scheme == .dark)
        Text(text)
            .font(.system(size: ChipMetrics.fontSize, weight: Ux.label.weight))
            .foregroundStyle(Ux.color(raw: colors.fg))
            .lineLimit(1)
            .truncationMode(.tail)
            .padding(.horizontal, ChipMetrics.horizontalPadding)
            .padding(.vertical, ChipMetrics.verticalPadding)
            .background(Ux.color(raw: colors.bg))
            .clipShape(Capsule())
            .accessibilityLabel(text)
    }
}

/// `EmptyState` 的排版来源（对应 Android `Components.kt:217 EmptyState`）。
enum EmptyMetrics {
    static let padding = Ux.spaceLg
    static let spacing = Ux.spaceXs
    static let titleSize = Ux.titleSp
    static let reasonSize = Ux.bodySmSp
    static let actionSpacing = Ux.space2xs
}

/// 空状态：缺什么、为什么、以及唯一能修好它的动作。
///
/// `reason` 与 `title` 分开是刻意的：「还没有会话」和「连不上网关」不能读成同一种情况。
struct EmptyState: View {
    let title: String
    let reason: String
    var actionTitle: String? = nil
    var action: (() -> Void)? = nil
    @Environment(\.colorScheme) private var scheme

    var body: some View {
        VStack(spacing: EmptyMetrics.spacing) {
            Text(title)
                .font(.system(size: EmptyMetrics.titleSize, weight: Ux.title.weight))
                .foregroundStyle(Ux.onSurface(scheme))
                .multilineTextAlignment(.center)
            Text(reason)
                .font(.system(size: EmptyMetrics.reasonSize))
                .foregroundStyle(Ux.onSurfaceVariant(scheme))
                .multilineTextAlignment(.center)
            if let actionTitle, let action {
                Button(actionTitle, action: action)
                    .buttonStyle(.plain)
                    .foregroundStyle(.tint)
                    .padding(.top, EmptyMetrics.actionSpacing)
            }
        }
        .frame(maxWidth: .infinity)
        .padding(EmptyMetrics.padding)
        .accessibilityElement(children: .combine)
    }
}

/// `AppBubble` 的默认内边距：`Ux.spaceSm` × `Ux.spaceXs`，与 Android 签名默认值一致。
/// 唯一来源是 `ChatMetrics.bubblePadding`，聊天/流式草稿都直接用它，不再各自写四边 12。
enum BubbleMetrics {
    static let defaultContentPadding = ChatMetrics.bubblePadding
    /// 气泡容器的 AX identifier（`tools/parity/compare_layout.py` 按它取样内边距）。
    static let accessibilityIdentifier = "bubble"
}

/// 一条消息气泡：对齐、宽度上限、填充、圆角、内边距与四个槽位。
///
/// 对应 Android `Components.kt:118 AppBubble(fromMe, dark, modifier, bubbleModifier,
/// contentModifier, maxWidth, fill, selected, contentPadding, startSlot, endSlot, footer,
/// headerAbove, content)`。mac 侧不需要 Compose 的 modifier 注入，保留语义等价的：
/// `fromMe` / `maxWidth` / `fill` / `selected` / `contentPadding` / `startSlot` / `endSlot` /
/// `footer` / `headerAbove` / `content`。
struct AppBubble<Content: View, Footer: View>: View {
    let fromMe: Bool
    let maxWidth: CGFloat
    /// 内容自然宽度小于上限时用它，气泡就会收缩到文字宽度（不再画成满宽空盒）。
    var fixedWidth: CGFloat? = nil
    /// 显式填充，给 token 没有建模的状态（待发送、自己发但未回执）。
    var fill: Color? = nil
    /// 多选态：在 token 填充之上再加一层主色淡洗，而不是让调用方自己把气泡涂白。
    var selected = false
    var contentPadding: EdgeInsets = BubbleMetrics.defaultContentPadding
    /// 多选时画在气泡左侧的勾选框（Android 的 startSlot 同位置）。
    var startSlot: AnyView? = nil
    /// 多选时画在气泡右侧的勾选框（Android 的 endSlot 同位置）。
    var endSlot: AnyView? = nil
    /// 整行上方的一条内容（如日期分隔），画在气泡外、不沾气泡底色。
    var headerAbove: AnyView? = nil
    @ViewBuilder var content: () -> Content
    @ViewBuilder var footer: () -> Footer

    @Environment(\.colorScheme) private var scheme

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            if let headerAbove {
                headerAbove
                    .padding(.bottom, Ux.spaceXs)
                    .frame(maxWidth: .infinity, alignment: .center)
            }
            HStack(spacing: Ux.space2xs) {
                if !fromMe { startSlot }
                bubble
                if fromMe { endSlot }
            }
            .frame(maxWidth: .infinity, alignment: fromMe ? .trailing : .leading)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    private var bubble: some View {
        VStack(alignment: .leading, spacing: Ux.space2xs) {
            content()
            footer()
        }
        .padding(contentPadding)
        .frame(width: fixedWidth.map { min($0, maxWidth) }, alignment: .leading)
        .frame(maxWidth: fixedWidth == nil ? maxWidth : nil, alignment: .leading)
        .fixedSize(horizontal: false, vertical: true)
        .background {
            ZStack {
                baseFill
                if selected { Ux.primary(scheme).opacity(0.28) }
            }
        }
        .clipShape(RoundedRectangle(cornerRadius: ChatMetrics.radius, style: .continuous))
        // 真机对照工具按这个固定 identifier 取气泡框，再和内部文字求左边距。
        // 没有它时 AX 只暴露文字节点（面板起点 + 24），量到的是 0 而不是真实的 12。
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier(BubbleMetrics.accessibilityIdentifier)
    }

    /// 与 Android 的 `bubbleSurface` 同一组 token：我方 = PRIMARY_CONTAINER，对方 = OUTLINE_VARIANT。
    private var baseFill: Color {
        if let fill { return fill }
        return fromMe ? Ux.primaryContainer(scheme) : Ux.outlineVariant(scheme)
    }
}
