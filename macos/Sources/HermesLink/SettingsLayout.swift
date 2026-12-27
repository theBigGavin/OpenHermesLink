import SwiftUI

/// 设置页的版式 token —— 与 Android 的 `Ux`/`Tokens` 同一套数值，不另起一套。
///
/// 为什么不用 `Form(.grouped)`：macOS 的分组表单自带 20pt 外边距、每行 28~32pt 高、
/// 段间距 20pt 以上，同一个产品在两端的密度差一倍。Android 侧已经按 48dp 行高、16dp
/// 卡片内边距收过一轮（`Tokens.ROW_COMPACT`），这里照抄那组数字。
enum SettingsMetrics {
    /// `Tokens.ROW_COMPACT`
    static let rowHeight: CGFloat = 48
    /// `Tokens.SPACE_MD`
    static let cardPadding: CGFloat = 16
    /// 组与组之间
    static let sectionGap: CGFloat = 16
    /// `Tokens.SPACE_XS`
    static let rowGap: CGFloat = 8
    /// `Tokens.RADIUS_CARD`
    static let radius: CGFloat = 12

    /// 设置页是一列阅读内容（一级目录 + 各级二级页），最宽 840pt 后居中。
    /// 与 Android 侧的设置页阅读列同值：`SettingsScreen.kt:78` 的私有常量
    /// `SETTINGS_READING_MAX_DP = 840`（`:193` 用 `.widthIn(max = SETTINGS_READING_MAX_DP.dp)`）；
    /// `shared/Layout.kt` 里已经没有 `ADAPTIVE_CONTENT_MAX_DP`（A-2f 删掉了）。改动需两端一起改。
    ///
    /// **不要**把这条规则顺手推广到聊天区：聊天区 owner 已明确取消上限（M-2f，`LayoutPlan.swift`），
    /// 设置页则相反——它是一段阅读文字，不应该在 1440pt 窗口里把开关推到屏幕另一头。
    static let readingMaxWidth: CGFloat = 840

    /// 阅读列宽：不超过 `readingMaxWidth`，但也不强制最小宽度（600pt 窗口就是 600pt）。
    static func readingWidth(total: CGFloat) -> CGFloat {
        min(max(total, 0), readingMaxWidth)
    }

    /// 居中时的左右留白；窗口比阅读列窄时为 0（没有负留白）。
    static func leadingInset(total: CGFloat) -> CGFloat {
        max(0, (total - readingWidth(total: total)) / 2)
    }
}

/// 一组设置：安静的小标题 + 一张卡片。标题位置与 Android 的 `SettingsSection` 一致。
struct SettingsGroup<Content: View>: View {
    let title: String
    var footnote: String?
    @ViewBuilder var content: Content

    var body: some View {
        VStack(alignment: .leading, spacing: SettingsMetrics.rowGap) {
            if !title.isEmpty {
                Text(L10n.t(title))
                    .font(.system(size: 12, weight: .medium))
                    .foregroundStyle(.secondary)
                    .padding(.leading, Ux.space2xs)
            }
            VStack(spacing: 0) { content }
                .padding(.horizontal, SettingsMetrics.cardPadding)
                .padding(.vertical, SettingsMetrics.cardPadding)
                .frame(maxWidth: .infinity, alignment: .leading)
                .background(Color(nsColor: .controlBackgroundColor).opacity(0.6))
                .clipShape(RoundedRectangle(cornerRadius: SettingsMetrics.radius))
            if let footnote {
                Text(L10n.t(footnote))
                    .font(.system(size: 11))
                    .foregroundStyle(.secondary)
                    .padding(.leading, Ux.space2xs)
            }
        }
    }
}

/// 一行：左标题（可带副标题），右侧值/控件，行高固定 48，行间一根发丝线。
struct SettingsRow<Trailing: View>: View {
    let title: String
    var subtitle: String?
    var showsDivider: Bool = false
    @ViewBuilder var trailing: Trailing

    var body: some View {
        VStack(spacing: 0) {
            HStack(alignment: .center, spacing: SettingsMetrics.rowGap) {
                VStack(alignment: .leading, spacing: Ux.space2xs / 2) {
                    Text(L10n.t(title)).font(.system(size: 13))
                    if let subtitle {
                        Text(L10n.t(subtitle))
                            .font(.system(size: 11))
                            .foregroundStyle(.secondary)
                    }
                }
                Spacer(minLength: SettingsMetrics.rowGap)
                trailing
            }
            .frame(minHeight: SettingsMetrics.rowHeight)
            if showsDivider {
                Divider().opacity(0.5)
            }
        }
    }
}

extension SettingsRow where Trailing == EmptyView {
    init(title: String, subtitle: String? = nil, showsDivider: Bool = false) {
        self.init(title: title, subtitle: subtitle, showsDivider: showsDivider) { EmptyView() }
    }
}

/// 目录行：标题 + 当前值 + 箭头。Android 设置首页就是这一行（`SettingsIndexRow`），
/// 二级页放细节；Mac 端原来一页铺到底，同一个产品在两端是两种信息架构。
struct SettingsNavRow: View {
    let title: String
    var value: String = ""
    var showsDivider: Bool = false
    let action: () -> Void

    var body: some View {
        Button(action: action) {
            HStack(spacing: SettingsMetrics.rowGap) {
                Text(L10n.t(title)).font(.system(size: 13))
                Spacer(minLength: SettingsMetrics.rowGap)
                if !value.isEmpty {
                    Text(value)
                        .font(.system(size: 12, design: .monospaced))
                        .foregroundStyle(.secondary)
                        .lineLimit(1)
                        .truncationMode(.middle)
                }
                Image(systemName: "chevron.right")
                    .font(.system(size: 10, weight: .semibold))
                    .foregroundStyle(.tertiary)
            }
            .frame(minHeight: SettingsMetrics.rowHeight)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .overlay(alignment: .bottom) {
            if showsDivider { Divider().opacity(0.5) }
        }
    }
}

/// 二级页的标题栏：返回箭头 + 标题，与 Android 的 top app bar 同高同序。
struct SettingsPageHeader: View {
    let title: String
    let onBack: () -> Void

    var body: some View {
        HStack(spacing: SettingsMetrics.rowGap) {
            Button(action: onBack) {
                Image(systemName: "chevron.left")
                    .font(.system(size: 12, weight: .semibold))
            }
            .buttonStyle(.plain)
            Text(L10n.t(title)).font(.system(size: 15, weight: .semibold))
            Spacer()
        }
        .frame(minHeight: 36)
    }
}

/// 只读的「标题 → 值」行，值和 Android 一样靠右、次要色。
struct SettingsValueRow: View {
    let title: String
    let value: String
    var showsDivider: Bool = false

    var body: some View {
        SettingsRow(title: title, showsDivider: showsDivider) {
            Text(value)
                .font(.system(size: 12, design: .monospaced))
                .foregroundStyle(.secondary)
                .textSelection(.enabled)
                .lineLimit(1)
                .truncationMode(.middle)
        }
    }
}
