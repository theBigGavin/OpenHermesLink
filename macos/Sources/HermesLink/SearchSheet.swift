import SwiftUI

/// 跨会话搜索：会话名在本地列表里筛（即时），正文走服务端（`/messages/search`）。
///
/// 为什么要分开：正文搜索必须打在服务端（消息在网关库里，客户端只有当前会话的那一页），
/// 而"找某个会话"这件事本地就有数据，发一次网络请求毫无意义。
struct SearchSheet: View {
    @EnvironmentObject private var state: AppState
    @Environment(\.dismiss) private var dismiss

    private var localChats: [Contact] {
        let q = state.searchQuery.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !q.isEmpty else { return [] }
        return state.contacts.filter { $0.profile.localizedCaseInsensitiveContains(q) || $0.node.localizedCaseInsensitiveContains(q) }
    }

    var body: some View {
        VStack(spacing: 0) {
            HStack(spacing: Ux.spaceXs) {
                Image(systemName: "magnifyingglass").foregroundStyle(.secondary)
                TextField("搜索会话或消息…（至少 2 个字符）", text: $state.searchQuery)
                    .textFieldStyle(.plain)
                    .onSubmit { Task { await state.runSearch() } }
                if state.searching { ProgressView().controlSize(.small) }
                Button(L10n.t("关闭")) { dismiss() }.keyboardShortcut(.escape)
            }
            .padding(Ux.spaceSm)
            Divider()

            if localChats.isEmpty && state.searchHits.isEmpty {
                EmptyState(
                    title: state.searchQuery.isEmpty ? L10n.t("输入关键词开始搜索") : L10n.t("没有找到匹配的内容"),
                    reason: state.searchQuery.isEmpty
                        ? L10n.t("会话名在本地筛选，正文由网关搜索。")
                        : L10n.t("换个关键词，或检查网关连接后再试。")
                )
                .frame(maxHeight: .infinity)
            } else {
                List {
                    if !localChats.isEmpty {
                        Section(L10n.t("会话")) {
                            ForEach(localChats) { c in
                                Button {
                                    Task { await state.open(c); dismiss() }
                                } label: {
                                    HStack {
                                        Text(c.profile)
                                        Text(c.node).font(.caption).foregroundStyle(.secondary)
                                        Spacer()
                                    }
                                }
                                .buttonStyle(.plain)
                            }
                        }
                    }
                    if !state.searchHits.isEmpty {
                        Section("消息（\(state.searchHits.count)）") {
                            ForEach(state.searchHits) { hit in
                                Button {
                                    Task { await state.jump(to: hit); dismiss() }
                                } label: {
                                    VStack(alignment: .leading, spacing: Ux.space2xs / 2) {
                                        Text(hit.text.replacingOccurrences(of: "\n", with: " "))
                                            .lineLimit(2)
                                        HStack(spacing: Ux.spaceXs - 2) {
                                            Text("\(hit.node)/\(hit.profile)").font(.caption2).foregroundStyle(.secondary)
                                            Text("#\(hit.seq)").font(.caption2).foregroundStyle(.tertiary)
                                            if let at = hit.at { Text(at).font(.caption2).foregroundStyle(.tertiary) }
                                        }
                                    }
                                    .frame(maxWidth: .infinity, alignment: .leading)
                                }
                                .buttonStyle(.plain)
                            }
                        }
                    }
                }
                .listStyle(.inset)
            }
        }
        .frame(minWidth: 620, minHeight: 460)
    }
}
