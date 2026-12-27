import SwiftUI

/// 交互卡片（审批 / 模型选择 / 选择项），移植自 Android 的 `ApprovalCards.kt`。
///
/// 之前 Mac 上所有卡片都渲染成同一排四个按钮（once / session / always / deny）：
/// 模型选择卡和「选择」卡根本没有对应的选项，点了也是错的 value。这里按 `meta.subkind` 分四种：
///
///   exec          → 命令 + 描述 + 动作按钮（once / session / always / deny）
///   model         → 当前模型 + 按 provider 分组的模型列表
///   choice        → 一组自定义选项
///   slash_confirm → /new 这类命令的确认
///
/// 三条与 Android 一致的行为：**选定后按钮消失**（不是置灰，避免二次点击撞 409）；
/// 「已在别处处理」不是错误；失败信息就地显示在卡片里。
struct InteractiveCardView: View {
    let msg: Msg
    /// 会话当前模型的**实时**值（`op=runtime`，issue #21 / M-423）。有则优先于卡片 payload 里的
    /// `current_model` —— 后者是节点生成这张卡片那一刻写下的值，可能为空（截图里的「当前：—」）
    /// 或已被 `/model` 切换改过。
    var liveModel: (provider: String, model: String)? = nil
    /// 提交选择；失败时返回错误文案（nil = 成功）。
    var resolve: (String) async -> String?
    @Environment(\.colorScheme) private var scheme
    @Environment(\.contentColumnWidth) private var contentColumnWidth

    /// 审批卡 = 正文列宽 × 0.86（不是窗口、不是 420 固定值）。
    private var approvalMaxWidth: CGFloat {
        AdaptiveLayout.approvalMaxWidth(
            columnWidth: AdaptiveLayout.columnWidth(contentColumnWidth)
        )
    }

    @State private var submitting: String?
    @State private var submitted: String?
    @State private var failure: String?
    @State private var resolvedElsewhere = false
    @Environment(\.eagerRender) private var eagerRender

    private var meta: [String: Any]? { msg.meta }
    private var subkind: String {
        if let s = meta?["subkind"] as? String, !s.isEmpty { return s }
        return msg.kind == "approval" ? "exec" : "generic"
    }
    private var serverResolved: String? {
        (meta?["resolved_value"] as? String).flatMap { $0.isEmpty ? nil : $0 }
            ?? (meta?["resolved_choice"] as? String).flatMap { $0.isEmpty ? nil : $0 }
    }
    private var chosen: String? { serverResolved ?? submitted }
    private var resultText: String? { (meta?["result_text"] as? String).flatMap { $0.isEmpty ? nil : $0 } }

    var body: some View {
        VStack(alignment: .leading, spacing: Ux.spaceSm / 2) {
            switch subkind {
            case "model": modelBody
            case "choice": choiceBody
            case "slash_confirm": slashBody
            default: execBody
            }
            if let failure {
                Text("提交失败：\(failure)")
                    .font(.system(size: Ux.labelSp - 2)).foregroundStyle(Ux.danger(scheme))
            }
            if resolvedElsewhere, chosen == nil {
                Text("这张卡片已在别的设备上处理")
                    .font(.system(size: Ux.labelSp - 2)).foregroundStyle(.secondary)
            }
            if chosen != nil, failure == nil {
                Text("已交给网关处理")
                    .font(.system(size: Ux.labelSp - 2)).foregroundStyle(.secondary)
            }
        }
        .padding(Ux.spaceSm)
        .frame(maxWidth: approvalMaxWidth, alignment: .leading)
        .background(Ux.surfaceContainer(scheme))
        .overlay(
            RoundedRectangle(cornerRadius: Ux.radiusCard)
                .stroke(chosen != nil ? Color.accentColor.opacity(0.4) : Color.secondary.opacity(0.3),
                        lineWidth: Ux.hairline)
        )
        .clipShape(RoundedRectangle(cornerRadius: Ux.radiusCard, style: .continuous))
    }

    // MARK: - 命令审批

    private var execBody: some View {
        VStack(alignment: .leading, spacing: Ux.spaceSm / 2) {
            Text("需要你确认一条命令").font(.system(size: Ux.labelSp - 1, weight: .medium))
                .foregroundStyle(Color.accentColor)
            if let command = meta?["command"] as? String, !command.isEmpty {
                // 命令本身就是被批准的东西：只显示一句"格式化过的话"等于让人批准自己没看见的 shell。
                Text(command)
                    .font(.system(size: Ux.codeSp, design: .monospaced))
                    .textSelection(.enabled)
                    .lineLimit(8)
                    .padding(Ux.spaceXs)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .background(Ux.surface(scheme))
                    .clipShape(RoundedRectangle(cornerRadius: Ux.radiusField))
                HStack {
                    Spacer()
                    Button("复制命令") {
                        NSPasteboard.general.clearContents()
                        NSPasteboard.general.setString(command, forType: .string)
                    }
                    .buttonStyle(.plain).font(.system(size: Ux.labelSp - 2)).foregroundStyle(Color.accentColor)
                }
            }
            let description = (meta?["description"] as? String) ?? ""
            if !description.isEmpty {
                MarkdownText(source: description)
            } else if !msg.text.isEmpty, msg.text != (meta?["command"] as? String ?? "") {
                MarkdownText(source: msg.text)
            }
            if (meta?["smart_denied"] as? Bool) == true {
                Text("策略已自动拒绝这条命令").font(.system(size: Ux.labelSp - 2)).foregroundStyle(Ux.danger(scheme))
            }
            if chosen == nil {
                optionsRow
            } else {
                chosenLine(chosen ?? "")
            }
            if let resultText { Text(resultText).font(.system(size: Ux.labelSp - 2)) }
        }
    }

    private var optionsRow: some View {
        HStack(spacing: Ux.spaceSm / 2) {
            ForEach(actionItems, id: \.value) { item in
                Button(item.label) { tap(item.value) }
                    .buttonStyle(.bordered)
                    .controlSize(.small)
                    .disabled(submitting != nil)
            }
            if submitting != nil { ProgressView().controlSize(.mini) }
        }
    }

    private struct CardOption { let value: String; let label: String }

    private var actionItems: [CardOption] {
        if let actions = meta?["actions"] as? [[String: Any]], !actions.isEmpty {
            return actions.compactMap { a in
                guard let c = a["choice"] as? String, !c.isEmpty else { return nil }
                let label = (a["label"] as? String).flatMap { $0.isEmpty ? nil : $0 } ?? c
                return CardOption(value: c, label: label)
            }
        }
        // 没有 actions 时退回四个标准选项（老节点不下发 actions）。
        return ["once", "session", "always", "deny"].map {
            CardOption(value: $0, label: Self.defaultLabel($0))
        }
    }

    private static func defaultLabel(_ choice: String) -> String {
        switch choice {
        case "once": return "仅本次"
        case "session": return "本会话"
        case "always": return "总是"
        case "deny": return "拒绝"
        default: return choice
        }
    }

    // MARK: - 模型选择

    private var modelBody: some View {
        let payload = meta?["payload"] as? [String: Any]
        // runtime 实时值优先；没有就退回卡片自带的 current_model（`—` = 节点当时也没给）。
        let currentModel = liveModel?.model ?? (payload?["current_model"] as? String) ?? "—"
        let currentProvider = liveModel?.provider ?? (payload?["current_provider"] as? String) ?? "—"
        let providers = (payload?["providers"] as? [[String: Any]]) ?? []
        return VStack(alignment: .leading, spacing: Ux.spaceSm / 2) {
            Text("切换模型").font(.system(size: Ux.labelSp - 1, weight: .medium)).foregroundStyle(Color.accentColor)
            Text("当前：\(currentModel)（\(currentProvider)）")
                .font(.system(size: Ux.labelSp - 2)).foregroundStyle(.secondary)
            if eagerRender {
                VStack(alignment: .leading, spacing: Ux.spaceSm / 2) {
                    if providers.isEmpty { Text("没有可选的模型").font(.system(size: Ux.labelSp - 1)) }
                    ForEach(Array(providers.enumerated()), id: \.offset) { _, p in providerBlock(p) }
                }
            } else {
                ScrollView {
                    VStack(alignment: .leading, spacing: Ux.spaceSm / 2) {
                        if providers.isEmpty { Text("没有可选的模型").font(.system(size: Ux.labelSp - 1)) }
                        ForEach(Array(providers.enumerated()), id: \.offset) { _, p in providerBlock(p) }
                    }
                }
                .frame(maxHeight: 300)
            }
        }
    }

    private func providerBlock(_ p: [String: Any]) -> some View {
        let label = (p["label"] as? String).flatMap { $0.isEmpty ? nil : $0 }
            ?? (p["provider"] as? String) ?? "provider"
        let slug = (p["provider"] as? String) ?? ""
        let models = (p["models"] as? [[String: Any]]) ?? []
        let total = (p["total_models"] as? Int) ?? models.count
        return VStack(alignment: .leading, spacing: Ux.hairline * 2) {
            HStack {
                Text(label).font(.system(size: Ux.labelSp - 1, weight: .semibold)).lineLimit(1)
                Spacer()
                Text(total > models.count ? "\(models.count)/\(total)" : "\(models.count)")
                    .font(.system(size: Ux.labelSp - 3)).foregroundStyle(.secondary)
            }
            Divider()
            ForEach(Array(models.enumerated()), id: \.offset) { _, m in
                let model = (m["model"] as? String) ?? ""
                let isCurrent = (m["current"] as? Bool) == true
                let value = "\(slug)|\(model)"
                let isChosen = chosen == value
                Button {
                    tap(value)
                } label: {
                    HStack(spacing: Ux.spaceSm / 2) {
                        // 单选圆点用 SF Symbols：字符当图标在字重/对齐上不可控，
                        // 也是 G4 门禁明确禁止的（owner 的规矩：图标只用 SF Symbols）。
                        Image(systemName: (isChosen || isCurrent) ? "largecircle.fill.circle" : "circle")
                            .font(.system(size: Ux.labelSp - 2))
                            .foregroundStyle(isChosen || isCurrent ? Color.accentColor : .secondary)
                        Text(model)
                            .font(.system(size: Ux.codeSp, design: .monospaced))
                            .foregroundStyle(isChosen || isCurrent ? Color.accentColor : .primary)
                            .lineLimit(1)
                        Spacer()
                        if submitting == value { ProgressView().controlSize(.mini) }
                    }
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .disabled(chosen != nil || submitting != nil)
            }
        }
        .padding(Ux.spaceSm / 2)
        .background(Color.secondary.opacity(0.10))
        .clipShape(RoundedRectangle(cornerRadius: Ux.radiusCard - 2))
    }

    // MARK: - 自定义选择 / 斜杠确认

    private var choiceBody: some View {
        VStack(alignment: .leading, spacing: Ux.spaceSm / 2) {
            Text("请选择").font(.system(size: Ux.labelSp - 1, weight: .medium)).foregroundStyle(Color.accentColor)
            if !msg.text.isEmpty { MarkdownText(source: msg.text) }
            if chosen == nil {
                optionsRow
            } else {
                chosenLine(chosen ?? "")
            }
            if let resultText { Text(resultText).font(.system(size: Ux.labelSp - 2)) }
        }
    }

    private var slashBody: some View {
        VStack(alignment: .leading, spacing: Ux.spaceSm / 2) {
            Text("确认执行命令").font(.system(size: Ux.labelSp - 1, weight: .medium)).foregroundStyle(Color.accentColor)
            if !msg.text.isEmpty { MarkdownText(source: msg.text) }
            if chosen == nil { optionsRow } else { chosenLine(chosen ?? "") }
            if let resultText { Text(resultText).font(.system(size: Ux.labelSp - 2)) }
        }
    }

    private func chosenLine(_ chosen: String) -> some View {
        let label = actionItems.first { $0.value == chosen }?.label ?? chosen
        return HStack(spacing: Ux.spaceSm / 2) {
            Image(systemName: "checkmark.circle.fill").font(.system(size: Ux.labelSp - 1))
                .foregroundStyle(Color.accentColor)
            Text("已选择：\(label)").font(.system(size: Ux.labelSp - 1))
        }
    }

    private func tap(_ value: String) {
        guard submitting == nil, chosen == nil else { return }
        submitting = value
        failure = nil
        Task {
            let err = await resolve(value)
            if let err {
                // 竞态失败（别的设备已经答过）不是错误，按"已处理"显示。
                if err.lowercased().contains("already resolved") {
                    resolvedElsewhere = true
                } else {
                    failure = err
                }
            } else {
                submitted = value
            }
            submitting = nil
        }
    }
}


/// 卡片按钮的样式。
///
/// 不用系统 `.bordered`：离屏渲染（ImageRenderer）里它画成一堆占位图形，既看不清也没法核对；
/// 自己画一个圆角矩形按钮，渲染与真机一致，也顺带统一了卡片内的视觉。
struct CardButtonStyle: ButtonStyle {
    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(.system(size: Ux.labelSp - 1, weight: .medium))
            .padding(.horizontal, Ux.spaceSm - 2)
            .padding(.vertical, Ux.space2xs + 1)
            .background(Color.accentColor.opacity(configuration.isPressed ? 0.28 : 0.16))
            .foregroundStyle(Color.accentColor)
            .clipShape(RoundedRectangle(cornerRadius: Ux.radiusField, style: .continuous))
            .overlay(
                RoundedRectangle(cornerRadius: Ux.radiusField, style: .continuous)
                    .stroke(Color.accentColor.opacity(0.45), lineWidth: Ux.hairline)
            )
    }
}
