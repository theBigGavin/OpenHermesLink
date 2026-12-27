import AppKit
import SwiftUI

/// 把聊天界面渲染成 PNG。
///
/// 为什么需要它：这台机器没有屏幕录制权限（`screencapture` 被 TCC 拒绝），改完版式只能靠
/// "看着像改好了"来交付 —— 而版式问题恰恰是最不能靠猜的。用 ImageRenderer 把同一批视图离屏
/// 渲染出来，就能真的看到气泡宽度、间距、footer 位置，也能当回归证据留在仓库里。
enum RenderShot {
    @MainActor
    static func run(path: String, width: CGFloat = 820, height: CGFloat = 1000) {
        let view = ZStack {
            Color(nsColor: .windowBackgroundColor)
            VStack(spacing: 0) {
                sampleHeader
                Divider()
                ChatTranscript(rows: sampleRows, quoteFor: { m in
                    sampleRows.first { $0.msgId == m.replyTo }
                }, deliveredUpTo: 120, running: true, draft: "我先把日志里的三段串起来，", eager: true, unreadFrom: 120, selecting: true, selected: ["121:a4"])
                Divider()
                sampleComposer
            }
        }
        .frame(width: width, height: height)
        .environment(\.eagerRender, true)
        .environment(\.contentColumnWidth, width)

        let renderer = ImageRenderer(content: view)
        renderer.scale = 2
        guard let image = renderer.nsImage,
              let tiff = image.tiffRepresentation,
              let rep = NSBitmapImageRep(data: tiff),
              let png = rep.representation(using: .png, properties: [:]) else {
            Log.out("render-shot: 渲染失败")
            exit(1)
        }
        do {
            try png.write(to: URL(fileURLWithPath: path))
            Log.out("render-shot: \(path) \(rep.pixelsWide)x\(rep.pixelsHigh) \(png.count)B")
        } catch {
            Log.out("render-shot: 写入失败 \(error.localizedDescription)")
            exit(1)
        }
    }

    /// 把**真实缓存里的一个会话**渲染成 PNG。
    ///
    /// 为什么需要：用户报"聊天里很多重复的今天气泡、还有空白气泡"时，截图被 TCC 挡住，
    /// 靠文字描述只能猜。这个命令直接读 `ThreadCache` 的同一批行、走同一套视图渲染，
    /// 出来的就是用户在看的那个列表 —— 空白胶囊、重复日期立刻可见。
    ///
    ///     HermesLink --render-thread node-1/default /tmp/chat.png [最多 N 行]
    /// 离屏渲染用的空状态：附件视图需要 AppState 在环境里，否则一遇到图片气泡就崩。
    @MainActor static let scratchState = AppState()

    @MainActor
    static func runThread(key: String, path: String, limit: Int = 60,
                          width: CGFloat = 820, height: CGFloat = 1400) {
        let (_, threads, _) = ThreadCache.load()
        let all = threads[key] ?? threads.first(where: { $0.key == key })?.value ?? []
        let rows = Array(all.suffix(limit))
        let view = ZStack {
            Color(nsColor: .windowBackgroundColor)
            VStack(spacing: 0) {
                HStack(spacing: 8) {
                    Text(key).font(.system(size: 13, weight: .semibold))
                    Text("\(all.count) 条 · 渲染最后 \(rows.count) 条").font(.system(size: 11)).foregroundStyle(.secondary)
                    Spacer()
                }
                .padding(12)
                Divider()
                ChatTranscript(rows: rows, quoteFor: { m in rows.first { $0.msgId == m.replyTo } },
                               deliveredUpTo: rows.last?.seq ?? 0, running: false, draft: nil,
                               eager: true, unreadFrom: 0, selecting: false, selected: [])
                Divider()
            }
        }
        .frame(width: width, height: height)
        .environment(\.eagerRender, true)
        .environment(\.contentColumnWidth, width)
        .environmentObject(scratchState)

        let renderer = ImageRenderer(content: view)
        renderer.scale = 2
        guard let image = renderer.nsImage, let tiff = image.tiffRepresentation,
              let rep = NSBitmapImageRep(data: tiff),
              let png = rep.representation(using: .png, properties: [:]) else {
            Log.out("render-thread: 渲染失败（缓存里没有 \(key)？）")
            exit(1)
        }
        do {
            try png.write(to: URL(fileURLWithPath: path))
            Log.out("render-thread: \(key) \(rows.count)/\(all.count) 条 → \(path) \(rep.pixelsWide)x\(rep.pixelsHigh) \(png.count)B")
        } catch {
            Log.out("render-thread: 写入失败 \(error.localizedDescription)")
            exit(1)
        }
    }

    /// 会话列表的离屏渲染：状态点、未读数、待决胶囊、置顶/免打扰、已删除预览都在一行里。
    @MainActor
    static func runList(path: String, width: CGFloat = 380, height: CGFloat = 520) {
        let rows: [Contact] = [
            Contact(node: "node-1", profile: "default", preview: "mac 的对话列表和 android 对齐了吗？",
                    lastSeq: 29120, readSeq: 29118, lastMessageAt: ISO8601DateFormatter().string(from: Date()),
                    pending: 2, lastDeleted: false, nodeState: .online),
            Contact(node: "devbox", profile: "default", preview: "已完成三次构建",
                    lastSeq: 29100, readSeq: 29100, lastMessageAt: ISO8601DateFormatter().string(from: Date().addingTimeInterval(-90000)),
                    pending: 0, lastDeleted: false, nodeState: .offline,
                    lastActiveAt: ISO8601DateFormatter().string(from: Date().addingTimeInterval(-7200))),
            Contact(node: "m1", profile: "syslog", preview: "",
                    lastSeq: 28990, readSeq: 28990, lastMessageAt: ISO8601DateFormatter().string(from: Date().addingTimeInterval(-3 * 86400)),
                    pending: 0, lastDeleted: true, nodeState: .stale,
                    lastActiveAt: ISO8601DateFormatter().string(from: Date().addingTimeInterval(-180))),
        ]
        let view = VStack(alignment: .leading, spacing: 0) {
            SidebarNav(current: .chats, unread: 5) { _ in }
            Divider()
            ForEach(Array(rows.enumerated()), id: \.offset) { i, c in
                ContactRow(contact: c, pinned: i == 0, muted: i == 2)
                    .padding(.horizontal, 12)
                Divider().padding(.leading, 12)
            }
            Spacer()
        }
        .frame(width: width, height: height, alignment: .top)
        .background(Color(nsColor: .windowBackgroundColor))

        let renderer = ImageRenderer(content: view)
        renderer.scale = 2
        guard let img = renderer.nsImage, let tiff = img.tiffRepresentation,
              let rep = NSBitmapImageRep(data: tiff), let png = rep.representation(using: .png, properties: [:]) else {
            Log.out("render-list: 失败"); exit(1)
        }
        try? png.write(to: URL(fileURLWithPath: path))
        Log.out("render-list: \(path) \(rep.pixelsWide)x\(rep.pixelsHigh) \(png.count)B")
    }

    private static var sampleHeader: some View {
        HStack(spacing: 10) {
            Circle().fill(Color.green).frame(width: 8, height: 8)
            VStack(alignment: .leading, spacing: 1) {
                Text("node-1 · default").font(.system(size: 13, weight: .semibold))
                Text("online").font(.system(size: 10)).foregroundStyle(.secondary)
            }
            Spacer()
            Image(systemName: "magnifyingglass")
            Image(systemName: "ellipsis.circle")
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 8)
    }

    private static var sampleComposer: some View {
        HStack(spacing: 8) {
            Image(systemName: "paperclip").foregroundStyle(.secondary)
            Text("发消息…").font(.system(size: 13)).foregroundStyle(.secondary)
            Spacer()
            Image(systemName: "arrow.up.circle.fill").foregroundStyle(Color.accentColor)
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 10)
    }

    /// 覆盖最容易暴露版式问题的几种内容：长 Markdown、代码块、表格、引用、我方短句、未回执、审批卡。
    /// 字典 → JSON 字符串，供样例卡片使用（手写转义引号只会写错）。
    private static func json(_ dict: [String: Any]) -> String {
        guard let d = try? JSONSerialization.data(withJSONObject: dict),
              let s = String(data: d, encoding: .utf8) else { return "{}" }
        return s
    }

    private static var sampleRows: [Msg] {
        let now = ISO8601DateFormatter().string(from: Date())
        let yesterday = ISO8601DateFormatter().string(from: Date().addingTimeInterval(-86400))
        return [
            Msg(seq: 115, msgId: "c1", direction: "node", text: "准备执行清理命令",
                kind: "approval", at: yesterday, node: "node-1", profile: "default",
                mediaUrl: nil, metaJson: "{\"subkind\": \"exec\", \"command\": \"rm -rf ~/tmp/cache\", \"description\": \"清理临时目录\", \"actions\": [{\"choice\": \"once\", \"label\": \"仅本次\"}, {\"choice\": \"deny\", \"label\": \"拒绝\"}]}"),
            Msg(seq: 116, msgId: "c2", direction: "node", text: "选择要切换的模型",
                kind: "card", at: yesterday, node: "node-1", profile: "default",
                mediaUrl: nil, metaJson: "{\"subkind\": \"model\", \"payload\": {\"current_model\": \"deepseek-flash\", \"current_provider\": \"deepseek\", \"providers\": [{\"provider\": \"deepseek\", \"label\": \"DeepSeek\", \"total_models\": 3, \"models\": [{\"model\": \"deepseek-flash\", \"current\": true}, {\"model\": \"deepseek-pro\"}]}, {\"provider\": \"anthropic\", \"label\": \"Anthropic\", \"total_models\": 2, \"models\": [{\"model\": \"claude-sonnet-4\"}]}]}}"),
            Msg(seq: 117, msgId: "a0", direction: "app", text: "",
                kind: "message", at: yesterday, node: "node-1", profile: "default",
                mediaUrl: nil, deleted: true),
            Msg(seq: 118, msgId: "a1", direction: "node",
                text: """
                ## 日志分析

                三段独立缺陷串成同一个症状：

                1. `/api/v1/read` 每 2 秒返回 409
                2. 端点串行探测，最慢 21.7s
                3. 重连后 `since_seq` 没有回补

                ```bash
                grep -c "read report failed" app.log
                ```

                | 指标 | 修复前 | 修复后 |
                |---|---|---|
                | 重连 | 58 次/9h | 0 |
                """,
                kind: "message", at: yesterday, node: "node-1", profile: "default", mediaUrl: nil),
            Msg(seq: 119, msgId: "a2", direction: "app", text: "好，继续推进",
                kind: "message", at: yesterday, node: "node-1", profile: "default", mediaUrl: nil),
            Msg(seq: 120, msgId: "a3", direction: "app",
                text: "这条是被引用的那条消息，用来检查引用块的位置和换行。",
                kind: "message", at: now, node: "node-1", profile: "default", mediaUrl: nil),
            Msg(seq: 121, msgId: "a4", direction: "node",
                text: "收到。引用块应该在气泡顶部，时间在气泡右下角，气泡宽度不超过列宽的 82%。",
                kind: "message", at: now, node: "node-1", profile: "default", mediaUrl: nil,
                replyTo: "a3"),
            Msg(seq: -1, msgId: "tmp-1", direction: "app", text: "还没发出去的一条（本地乐观行）",
                kind: "message", at: now, node: "node-1", profile: "default", mediaUrl: nil),
        ]
    }

    /// 交接横幅的离屏渲染（`--render-handoff`）：四种状态的文案、按钮与换行一次看全。
    /// 没有屏幕录制权限时，这是唯一能证明"横幅长什么样"的手段。
    @MainActor
    static func runHandoff(path: String, width: CGFloat = 760) {
        var states: [(String, HandoffBanner)] = []
        if let b = HandoffBanner.make(step: nil, note: nil, state: "pending") { states.append(("待交接 · pending", b)) }
        if let b = HandoffBanner.make(step: .writing, note: HandoffStep.writing.note, state: "running") {
            states.append(("进行中 · writing", b))
        }
        if let b = HandoffBanner.make(step: nil, note: nil, state: "running") { states.append(("其他端处理 · running", b)) }
        if let b = HandoffBanner.make(step: nil, note: L10n.t("交接完成"), state: "resolved") {
            states.append(("完成 · resolved", b))
        }
        let view = VStack(alignment: .leading, spacing: 16) {
            ForEach(Array(states.enumerated()), id: \.offset) { _, item in
                VStack(alignment: .leading, spacing: 5) {
                    Text(item.0).font(.system(size: 10, weight: .medium)).foregroundStyle(.secondary)
                    HandoffBannerView(banner: item.1, preview: true)
                    Divider()
                }
            }
            Spacer()
        }
        .padding(16)
        .frame(width: width, height: 340, alignment: .top)

        let renderer = ImageRenderer(content: view)
        renderer.scale = 2
        guard let image = renderer.nsImage,
              let tiff = image.tiffRepresentation,
              let rep = NSBitmapImageRep(data: tiff),
              let png = rep.representation(using: .png, properties: [:]) else {
            Log.out("render-handoff: 渲染失败")
            exit(1)
        }
        do {
            try png.write(to: URL(fileURLWithPath: path))
            Log.out("render-handoff: \(path) \(rep.pixelsWide)x\(rep.pixelsHigh) \(png.count)B")
        } catch {
            Log.out("render-handoff: 写入失败 \(error.localizedDescription)")
            exit(1)
        }
    }

    /// 文本附件预览的离屏渲染（`--render-text <png> [md|code|csv]`）。
    @MainActor
    static func runText(path: String, sample: String = "md", width: CGFloat = 900) {
        let (name, kind, body): (String, TextKind, String) = {
            switch sample {
            case "code": return ("Link.kt", .code, Self.sampleCode)
            case "csv": return ("nodes.csv", .csv, Self.sampleCSV)
            default: return ("HANDOFF.md", .markdown, Self.sampleMarkdown)
            }
        }()
        let view = TextPreviewBody(name: name, kind: kind, text: body, failed: false, binary: false, truncated: false)
            .frame(width: width, height: 620)
            .environment(\.eagerRender, true)
        let renderer = ImageRenderer(content: view)
        renderer.scale = 2
        guard let image = renderer.nsImage, let tiff = image.tiffRepresentation,
              let rep = NSBitmapImageRep(data: tiff), let png = rep.representation(using: .png, properties: [:]) else {
            Log.out("render-text: 渲染失败")
            exit(1)
        }
        do {
            try png.write(to: URL(fileURLWithPath: path))
            Log.out("render-text: \(path) \(rep.pixelsWide)x\(rep.pixelsHigh) \(png.count)B")
        } catch {
            Log.out("render-text: 写入失败 \(error.localizedDescription)")
            exit(1)
        }
    }

    static let sampleMarkdown = """
    # 交接文档 · 2026-10-30

    **目标**：把 mac 端的文本附件预览补上，与 Android 行为一致。

    ## 下一步

    1. 分类表两端共用：`md / csv / 源码 / 纯文本`
    2. Markdown 走现有渲染器，代码带行号与高亮
    3. 二进制与未知类型交回系统默认应用

    > 行号在每一行左侧，横向滚动时跟着走 —— 换来的是长行能看全。
    """

    static let sampleCode = """
    package cd.hermes.hermeslink

    // 帧 → 状态镜像；执行在网关
    struct HandoffFrame { let op: String; let node: String }

    func bannerOf(step: String?, state: String?) -> String? {
        if step != nil { return "交接进行中…" }
        if state == "running" { return "交接已在其他端处理" }
        return nil
    }
    """

    static let sampleCSV = """
    node,profile,version,build,handoff_state
    node-1,default,0.6.1,284,pending
    node-3,default,0.6.1,284,running
    m1,default,0.6.1,284,resolved
    """

    /// 设备列表页的离屏渲染（`--render-devices`）：核对"字段齐全、有退出按钮、本机标记"。
    @MainActor
    static func runDevices(path: String, width: CGFloat = 760) {
        let rows: [DeviceRow] = [
            DeviceRow(deviceId: "d_1MWucjURVzIV", kind: "device", name: "gavin的MacBook Pro",
                      platform: "macos", osVersion: "26.6.2", model: "gavin的MacBook Pro",
                      appVersion: "0.6.0", lastSeen: ISO8601DateFormatter().string(from: Date()),
                      current: true, revocable: false, revoked: false),
            DeviceRow(deviceId: "d_GOqgC-t0mA8Y", kind: "device", name: "OnePlus8T",
                      platform: "android", osVersion: "Android 15", model: "KB2000",
                      appVersion: "0.6.0", lastSeen: ISO8601DateFormatter().string(from: Date().addingTimeInterval(-3600)),
                      current: false, revocable: true, revoked: false),
            DeviceRow(deviceId: "d_CHI9RnaNv8Rd", kind: "device", name: "nabu",
                      platform: "android", osVersion: "Android 14", model: "21051182C",
                      appVersion: "0.5.9", lastSeen: ISO8601DateFormatter().string(from: Date().addingTimeInterval(-86400 * 2)),
                      current: false, revocable: true, revoked: false),
        ]
        let view = VStack(alignment: .leading, spacing: SettingsMetrics.sectionGap) {
            DevicesPage(rows: rows, pending: .constant(nil), note: .constant(nil),
                        onSignOut: { _ in }, onRefresh: {})
        }
        .padding(SettingsMetrics.cardPadding)
        .frame(width: width, alignment: .topLeading)
        .background(Color(nsColor: .windowBackgroundColor))

        let renderer = ImageRenderer(content: view)
        renderer.scale = 2
        guard let image = renderer.nsImage, let tiff = image.tiffRepresentation,
              let rep = NSBitmapImageRep(data: tiff),
              let png = rep.representation(using: .png, properties: [:]) else {
            Log.out("render-devices: 渲染失败")
            exit(1)
        }
        do {
            try png.write(to: URL(fileURLWithPath: path))
            Log.out("render-devices: \(path) \(rep.pixelsWide)x\(rep.pixelsHigh) \(png.count)B")
        } catch {
            Log.out("render-devices: 写入失败 \(error.localizedDescription)")
            exit(1)
        }
    }

    /// 设置首页的一行。`key` 是 `SettingsView.Page.rawValue`，`title` 是真实设置页
    /// 使用的同一个 L10n key（`Page.title`），渲染器不另写中文。
    struct SettingsNavSpec: Equatable {
        let key: String
        let title: String
        let value: String
    }

    /// 设置首页的行：唯一来源是 `SettingsView.allPages`（即 `Page.allCases`），
    /// 增删页时离屏图自动跟随。值列留空 —— 离屏渲染没有运行时 store，
    /// `online` / `10 秒` 这类假值比空列更容易被误当成验收读数。
    @MainActor
    static var settingsNavSpecs: [SettingsNavSpec] {
        SettingsView.allPages.map { SettingsNavSpec(key: $0.key, title: $0.title, value: "") }
    }

    /// 设置页的离屏渲染：只验版式（行高 48、卡片内边距 16、组间距 16），不接 AppState。
    /// 行来自 `settingsNavSpecs`（真实页列表），高度由内容撑开 —— 不再写死行数。
    @MainActor
    static func runSettings(path: String, width: CGFloat = 760) {
        // 不包 ScrollView：ImageRenderer 对滚动容器只画可视区（离屏时可视区为空），
        // 上一次这么写渲染出来是一张纯灰底图。直接给内容定宽，高度由内容撑开。
        let specs = settingsNavSpecs
        let view = VStack(alignment: .leading, spacing: SettingsMetrics.sectionGap) {
            SettingsGroup(title: "设置") {
                ForEach(Array(specs.enumerated()), id: \.offset) { index, spec in
                    SettingsNavRow(title: spec.title,
                                   value: spec.value,
                                   showsDivider: index < specs.count - 1) {}
                }
            }
        }
        .padding(SettingsMetrics.cardPadding)
        .frame(width: width, alignment: .topLeading)
        .background(Color(nsColor: .windowBackgroundColor))

        let renderer = ImageRenderer(content: view)
        renderer.scale = 2
        guard let image = renderer.nsImage,
              let tiff = image.tiffRepresentation,
              let rep = NSBitmapImageRep(data: tiff),
              let png = rep.representation(using: .png, properties: [:]) else {
            Log.out("render-settings: 渲染失败")
            exit(1)
        }
        do {
            try png.write(to: URL(fileURLWithPath: path))
            Log.out("render-settings: \(path) \(rep.pixelsWide)x\(rep.pixelsHigh) \(png.count)B")
        } catch {
            Log.out("render-settings: 写入失败 \(error.localizedDescription)")
            exit(1)
        }
    }

    /// 外观页的离屏渲染：主题胶囊 + 五个色板。用固定选中态（深色 + brand），
    /// 因为渲染图要能和 Android 截图逐项对照，不能随本机偏好变。
    @MainActor
    static func runAppearance(path: String, width: CGFloat = 560) {
        let accents = AccentOption.all
        let modes = ThemeMode.allCases
        let view = VStack(alignment: .leading, spacing: SettingsMetrics.sectionGap) {
            SettingsGroup(title: "主题模式") {
                HStack(spacing: SettingsMetrics.rowGap) {
                    ForEach(modes) { mode in
                        let selected = mode == .dark
                        HStack(spacing: 4) {
                            if selected { Image(systemName: "checkmark").font(.system(size: 10, weight: .bold)) }
                            Text(L10n.t(mode.label)).font(.system(size: 12))
                        }
                        .padding(.horizontal, 12)
                        .frame(height: 30)
                        .background(selected ? AccentOption.all[0].color.opacity(0.22) : Color.secondary.opacity(0.10))
                        .clipShape(Capsule())
                    }
                    Spacer()
                }
                .frame(minHeight: SettingsMetrics.rowHeight)
            }
            SettingsGroup(title: "强调色", footnote: "与手机端同一组色板；改动立即生效并保留。") {
                HStack(spacing: SettingsMetrics.rowGap + 4) {
                    ForEach(accents) { option in
                        let selected = option.key == "brand"
                        ZStack {
                            Circle().fill(option.color).frame(width: 26, height: 26)
                            if selected {
                                Image(systemName: "checkmark")
                                    .font(.system(size: 11, weight: .bold))
                                    .foregroundStyle(option.checkTint)
                            }
                        }
                        .overlay(
                            Circle().strokeBorder(selected ? Color.primary : Color.secondary.opacity(0.35),
                                                  lineWidth: selected ? 2 : 1).frame(width: 30, height: 30)
                        )
                        .frame(width: 34, height: 34)
                    }
                    Spacer()
                }
                .frame(minHeight: SettingsMetrics.rowHeight)
            }
        }
        .padding(SettingsMetrics.cardPadding)
        .frame(width: width, alignment: .topLeading)
        .background(Color(nsColor: .windowBackgroundColor))

        let renderer = ImageRenderer(content: view)
        renderer.scale = 2
        guard let image = renderer.nsImage, let tiff = image.tiffRepresentation,
              let rep = NSBitmapImageRep(data: tiff),
              let png = rep.representation(using: .png, properties: [:]) else {
            Log.out("render-appearance: 渲染失败")
            exit(1)
        }
        try? png.write(to: URL(fileURLWithPath: path))
        Log.out("render-appearance: \(path) \(rep.pixelsWide)x\(rep.pixelsHigh) \(png.count)B")
    }

    /// 锁屏的离屏渲染（HO-9）：浅色 / 深色两张。
    ///
    /// 为什么要两张：锁屏盖住整个窗口，材质在两种主题下完全不同 —— 只截一张，
    /// 另一种主题下"文字看不清/输入框消失"这类问题永远发现不了。
    @MainActor
    static func runPin(dir: String, width: CGFloat = 760, height: CGFloat = 520) {
        for (name, scheme) in [("pin-lock-light", ColorScheme.light), ("pin-lock-dark", ColorScheme.dark)] {
            let view = ZStack {
                Color(nsColor: .windowBackgroundColor)
                PinLockView()
            }
            .frame(width: width, height: height)
            .environment(\.colorScheme, scheme)
            .environmentObject(scratchState)

            let path = (dir as NSString).appendingPathComponent("\(name).png")
            let renderer = ImageRenderer(content: view)
            renderer.scale = 2
            guard let image = renderer.nsImage, let tiff = image.tiffRepresentation,
                  let rep = NSBitmapImageRep(data: tiff),
                  let png = rep.representation(using: .png, properties: [:]) else {
                Log.out("render-pin: 渲染失败 (\(name))")
                exit(1)
            }
            try? png.write(to: URL(fileURLWithPath: path))
            Log.out("render-pin: \(path) \(rep.pixelsWide)x\(rep.pixelsHigh) \(png.count)B")
        }
    }
}
