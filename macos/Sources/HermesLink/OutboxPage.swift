import SwiftUI

/// 设置 → 发送队列。与 Android `SettingsScreen.kt` 的 `OutboxSection` 同结构：
/// 文本摘要、`node/profile · 状态 · 尝试次数`、两个动作。区别只有一个：
/// 后面多一个「全部重试」，因为桌面端可以一次清掉整批失败项。
struct OutboxPage: View {
    @ObservedObject var outbox: OutboxCenter
    var onRetry: (String) -> Void
    var onDiscard: (String) -> Void
    var onRetryAll: () -> Void

    private var rows: [OutboxItem] {
        outbox.items.filter { $0.state.isPending }
    }

    private var hasFailed: Bool {
        rows.contains { $0.state == .failed }
    }

    var body: some View {
        SettingsGroup(
            title: "",
            footnote: "还没送达网关的消息：卡在哪一步、重试了几次，以及「立即发送 / 删除」。"
        ) {
            if rows.isEmpty {
                EmptyState(
                    title: L10n.t("队列是空的"),
                    reason: L10n.t("所有消息都已离开这台设备。")
                )
            } else {
                ForEach(Array(rows.enumerated()), id: \.element.id) { index, item in
                    row(item, showsDivider: index < rows.count - 1)
                }
                if hasFailed {
                    Divider().opacity(0.5)
                    HStack {
                        Spacer()
                        Button(L10n.t("全部重试")) { onRetryAll() }
                            .buttonStyle(.plain)
                            .foregroundStyle(.tint)
                            .font(.system(size: Ux.bodySmSp))
                    }
                    .frame(minHeight: SettingsMetrics.rowHeight)
                }
            }
        }
    }

    @ViewBuilder
    private func row(_ item: OutboxItem, showsDivider: Bool) -> some View {
        VStack(alignment: .leading, spacing: Ux.space2xs) {
            Text(summary(item))
                .font(.system(size: Ux.bodySp))
                .lineLimit(2)
                .frame(maxWidth: .infinity, alignment: .leading)
            HStack(spacing: Ux.spaceXs) {
                StateChip(text: stateLabel(item.state), tone: stateTone(item.state))
                Text(detail(item))
                    .font(.system(size: Ux.bodySmSp))
                    .foregroundStyle(.secondary)
                    .lineLimit(1)
                    .frame(maxWidth: .infinity, alignment: .leading)
            }
            HStack(spacing: Ux.spaceSm) {
                if item.state == .failed || item.state == .queued {
                    Button(L10n.t("立即发送")) { onRetry(item.id) }
                        .buttonStyle(.plain)
                        .foregroundStyle(.tint)
                        .font(.system(size: Ux.bodySmSp))
                    Button(L10n.t("删除")) { onDiscard(item.id) }
                        .buttonStyle(.plain)
                        .foregroundStyle(.red)
                        .font(.system(size: Ux.bodySmSp))
                }
                Spacer()
            }
            .frame(minHeight: Ux.spaceLg)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(.vertical, Ux.spaceXs)
        .overlay(alignment: .bottom) {
            if showsDivider { Divider().opacity(0.5) }
        }
    }

    private func summary(_ item: OutboxItem) -> String {
        let oneLine = item.text
            .replacingOccurrences(of: "\n", with: " ")
            .trimmingCharacters(in: .whitespacesAndNewlines)
        if oneLine.isEmpty { return L10n.t("（附件）") }
        return oneLine.count > 120 ? String(oneLine.prefix(120)) + "…" : oneLine
    }

    private func detail(_ item: OutboxItem) -> String {
        let attempts = String(format: L10n.t("尝试 %d 次"), item.attempts)
        let time = item.createdAt.formatted(date: .omitted, time: .shortened)
        var line = "\(item.node)/\(item.profile) · \(attempts) · \(time)"
        if let error = item.lastError?.trimmingCharacters(in: .whitespacesAndNewlines),
           !error.isEmpty {
            line += " · " + String(error.prefix(60))
        }
        return line
    }

    /// 发件箱状态 → StateChip 文案。`queued`/`sending` 是正常进行中（Primary），
    /// `failed` 才是需要人介入的失败（Danger）。
    private func stateLabel(_ state: OutboxState) -> String {
        switch state {
        case .queued: return L10n.t("等待发送")
        case .sending: return L10n.t("发送中")
        case .sent: return L10n.t("已发送")
        case .failed: return L10n.t("发送失败")
        case .removed: return L10n.t("已丢弃")
        }
    }

    private func stateTone(_ state: OutboxState) -> ChipTone {
        switch state {
        case .queued: return .attention
        case .sending: return .primary
        case .sent: return .live
        case .failed: return .danger
        case .removed: return .neutral
        }
    }
}
