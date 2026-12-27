import SwiftUI
import AppKit

// 调试 HUD（mac）：可复制的 raw 快照，默认关（开关在设置 → 维护）。与 Android DebugHud.kt 同目的。
// raw 快照是纯函数（同输入同输出、不读全局状态），单测卡住这条不变量。

/// HUD 的全部输入：收集交给 `AppState`，组装交给纯函数。
struct DebugHudInput: Equatable {
    var appVersion = "dev"
    var appBuild = 0
    var endpoint = ""
    var linkStatus = "offline"
    var node = ""
    var profile = ""
    var rows = 0
    var unread = 0
    var queue = 0
    var lastSeq: Int64?
    /// 最近一次成功读数（会话对账/详情读取成功）的时刻，epoch ms。
    var lastReadAtMs: Int64?
    var renderTotal = 0
    var renderUnchanged = 0
    /// 离线快照的年龄标签（没有快照时为空）。
    var snapshotLabel = ""
}

enum DebugHud {
    static func snapshot(_ s: DebugHudInput, nowMs: Int64) -> String {
        debugSnapshot(appVersion: s.appVersion, appBuild: s.appBuild, endpoint: s.endpoint,
                      linkStatus: s.linkStatus, node: s.node, profile: s.profile, rows: s.rows,
                      unread: s.unread, queue: s.queue, lastSeq: s.lastSeq, lastReadAtMs: s.lastReadAtMs,
                      renderTotal: s.renderTotal, renderUnchanged: s.renderUnchanged,
                      snapshotLabel: s.snapshotLabel, nowMs: nowMs)
    }
}

/// 与 Android `DebugHud.debugSnapshot` 对应的 raw 文本：**纯函数**。
internal func debugSnapshot(appVersion: String, appBuild: Int, endpoint: String, linkStatus: String,
                            node: String, profile: String, rows: Int, unread: Int, queue: Int,
                            lastSeq: Int64?, lastReadAtMs: Int64?, renderTotal: Int,
                            renderUnchanged: Int, snapshotLabel: String, nowMs: Int64) -> String {
    let chat = node.isEmpty && profile.isEmpty ? "-" : "\(node)/\(profile)"
    let lastRead = lastReadAtMs.map { "\(clockLabel(atMs: $0)) (\(ageLabel(nowMs - $0)))" } ?? "null"
    return [
        "HL \(appVersion) (\(appBuild)) · debugHud",
        "endpoint=\(endpoint.isEmpty ? "-" : endpoint) link=\(linkStatus)",
        "chat=\(chat) rows=\(rows) unread=\(unread) queue=\(queue) lastSeq=\(lastSeq.map(String.init) ?? "null")",
        "lastRead=\(lastRead)",
        "render=total \(renderTotal) unchanged \(renderUnchanged)",
        "snapshot=\(snapshotLabel.isEmpty ? "-" : snapshotLabel)",
    ].joined(separator: "\n")
}

/// epoch ms → "13:53"（本机时区）；未知返回 "--:--"（与 Android `clockLabel` 同口径）。
internal func clockLabel(atMs: Int64?) -> String {
    guard let atMs, atMs > 0 else { return "--:--" }
    let c = Calendar.current.dateComponents([.hour, .minute], from: Date(timeIntervalSince1970: Double(atMs) / 1000))
    return String(format: "%02d:%02d", c.hour ?? 0, c.minute ?? 0)
}

/// 粗粒度年龄：刚刚 / N 分钟前 / N 小时前（与 Android `ageFacts` 同口径）。
internal func ageLabel(_ ms: Int64) -> String {
    let mins = max(0, ms / 60_000)
    if mins < 1 { return "刚刚" }
    if mins < 60 { return "\(mins) 分钟前" }
    return "\(mins / 60) 小时前"
}

// MARK: - 视图

/// 主窗口右上角的 HUD 面板：raw 快照 + 一键复制。默认不显示。
struct DebugHudPanel: View {
    @EnvironmentObject private var state: AppState
    @Environment(\.colorScheme) private var scheme

    var body: some View {
        VStack(alignment: .leading, spacing: Ux.spaceXs) {
            HStack(spacing: Ux.spaceXs) {
                Text("Debug HUD").font(.system(size: 11, weight: .semibold))
                Spacer()
                Button(L10n.t("复制")) {
                    NSPasteboard.general.clearContents()
                    NSPasteboard.general.setString(state.debugHudText(), forType: .string)
                }.buttonStyle(.plain).foregroundStyle(.tint).font(.system(size: 11))
                Button { state.debugHudEnabled = false } label: { Image(systemName: "xmark.circle.fill") }
                    .buttonStyle(.plain).foregroundStyle(Ux.onSurfaceVariant(scheme))
            }
            Text(state.debugHudText())
                .font(.system(size: 10.5, design: .monospaced)).textSelection(.enabled)
                .foregroundStyle(Ux.onSurface(scheme)).frame(maxWidth: .infinity, alignment: .leading)
        }
        .padding(Ux.spaceSm).frame(maxWidth: 360)
        .background(Ux.surfaceContainer(scheme).opacity(0.96))
        .clipShape(RoundedRectangle(cornerRadius: Ux.radiusCard))
    }
}
