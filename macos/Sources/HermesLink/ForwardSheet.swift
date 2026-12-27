import SwiftUI

/// 转发目标选择：列出所有会话，排除来源会话本身。
///
/// 排除是必须的：转发到同一个会话看起来和"发送失败"没有区别，而来源会话一定在列表里。
struct ForwardSheet: View {
    let contacts: [Contact]
    let source: String
    var onPick: (Contact) -> Void
    @Environment(\.dismiss) private var dismiss
    @State private var query = ""

    private var rows: [Contact] {
        let base = contacts.filter { $0.id != source }
        guard !query.isEmpty else { return base }
        let q = query.lowercased()
        return base.filter { $0.id.lowercased().contains(q) || $0.preview.lowercased().contains(q) }
    }

    var body: some View {
        VStack(spacing: 0) {
            HStack {
                Text(L10n.t("转发到")).font(.system(size: 13, weight: .semibold))
                Spacer()
                Button(L10n.t("取消")) { dismiss() }.buttonStyle(.plain).font(.caption)
            }
            .padding(Ux.spaceSm)
            Divider()
            TextField(L10n.t("搜索会话"), text: $query)
                .textFieldStyle(.roundedBorder)
                .padding(.horizontal, Ux.spaceSm).padding(.vertical, Ux.spaceXs)
            List(rows) { c in
                Button {
                    onPick(c)
                    dismiss()
                } label: {
                    VStack(alignment: .leading, spacing: Ux.space2xs / 2) {
                        Text(c.id).font(.system(size: 13, weight: .medium))
                        if !c.preview.isEmpty {
                            Text(c.preview).font(.system(size: 11)).foregroundStyle(.secondary).lineLimit(1)
                        }
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
            }
        }
        .frame(width: WindowMetrics.formSheetWidth, height: 420)
    }
}
