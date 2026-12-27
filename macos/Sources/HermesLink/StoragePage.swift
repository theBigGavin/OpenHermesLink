import SwiftUI

/// 设置 → 存储与清理。Android 的存储页先给合计、再逐桶给「大小 · 文件数 + 清理」，
/// 这里保持同一顺序；多出来的是「保留最新 N」，桌面端一次清掉旧缓存更方便。
struct StoragePage: View {
    @State private var report: StorageReport?
    @State private var keepNewest = 20
    @State private var note: String?

    private let keepOptions = [5, 10, 20, 50, 100]

    var body: some View {
        SettingsGroup(
            title: "",
            footnote: "附件、待发送文件、已下载安装包与诊断文件。这里的清理不会动聊天数据库。"
        ) {
            SettingsValueRow(
                title: "缓存合计",
                value: StorageAdmin.humanBytes(report?.totalBytes ?? 0),
                showsDivider: true
            )
            ForEach(report?.rows ?? []) { stat in
                SettingsRow(
                    title: stat.bucket.title,
                    subtitle: subtitle(stat),
                    showsDivider: true
                ) {
                    Button(L10n.t("清理")) { clear(stat.bucket) }
                        .buttonStyle(.plain)
                        .foregroundStyle(.tint)
                        .font(.system(size: Ux.bodySmSp))
                }
            }
            SettingsRow(
                title: "保留最新",
                subtitle: "超出数量的旧缓存按修改时间删除，最旧的先删。",
                showsDivider: true
            ) {
                HStack(spacing: Ux.spaceSm) {
                    Picker("", selection: $keepNewest) {
                        ForEach(keepOptions, id: \.self) { value in
                            Text("\(value)").tag(value)
                        }
                    }
                    .labelsHidden()
                    .pickerStyle(.menu)
                    Button(L10n.t("清理旧文件")) { prune() }
                        .buttonStyle(.plain)
                        .foregroundStyle(.tint)
                        .font(.system(size: Ux.bodySmSp))
                }
            }
            Button(L10n.t("清理全部缓存")) { clearAll() }
                .buttonStyle(.bordered)
                .frame(maxWidth: .infinity)
                .frame(minHeight: SettingsMetrics.rowHeight)
            if let note {
                Text(note)
                    .font(.system(size: Ux.labelSp))
                    .foregroundStyle(.tint)
                    .frame(maxWidth: .infinity, alignment: .leading)
            }
        }
        .task { report = StorageAdmin.scan() }
    }

    private func subtitle(_ stat: StorageBucketStat) -> String {
        "\(StorageAdmin.humanBytes(stat.bytes)) · \(stat.files) \(L10n.t("个文件"))"
    }

    private func clear(_ bucket: StorageBucket) {
        let freed = StorageAdmin.clear(bucket: bucket, roots: StorageAdmin.defaultRoots)
        report = StorageAdmin.scan()
        note = freed > 0
            ? "\(L10n.t("已释放")) \(StorageAdmin.humanBytes(freed))"
            : L10n.t("没有可清理的内容")
    }

    private func clearAll() {
        let roots = StorageAdmin.defaultRoots
        let freed = StorageBucket.allCases.reduce(Int64(0)) { total, bucket in
            total + StorageAdmin.clear(bucket: bucket, roots: roots)
        }
        report = StorageAdmin.scan()
        note = freed > 0
            ? "\(L10n.t("已释放")) \(StorageAdmin.humanBytes(freed))"
            : L10n.t("没有可清理的内容")
    }

    private func prune() {
        let result = StorageAdmin.prune(roots: StorageAdmin.defaultRoots,
                                        keepingNewest: keepNewest)
        report = StorageAdmin.scan()
        note = result.freed > 0
            ? "\(L10n.t("已释放")) \(StorageAdmin.humanBytes(result.freed))"
            : L10n.t("没有可清理的内容")
    }
}
