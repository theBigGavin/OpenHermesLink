import AppKit
// `@preconcurrency`：UNNotificationRequest / UNMutableNotificationContent 都不是 Sendable，
// 而 `add(_:withCompletionHandler:)` 的回调是 `@Sendable` —— 不加这行每次编译都在
// Notifier 上留一条 Sendable 警告，真的警告就被淹掉了。语义没有变化，只是不当成错误。
@preconcurrency import UserNotifications

/// 系统通知：只在窗口不在前台时弹，避免"人正看着聊天还被弹一条"。
///
/// macOS 的通知不需要常驻进程（不像 Android 要前台服务）：App 开着就够，
/// 关掉之后不推送，这一点和 Android 的行为不同，属于平台差异而非缺陷。
@MainActor
enum Notifier {
    /// 没有 .app bundle 时**绝不能**碰 UNUserNotificationCenter：它内部会调
    /// `bundleProxyForCurrentProcess`，拿不到就抛 NSInternalInconsistencyException
    /// （未注册的启动上下文）-> SIGABRT，进程当场死。`swift run` / `.build/release/HermesLink`
    /// 裸跑都是这种情形，所以只要有一次取用就会崩 —— 踩过两次（#215）。
    ///
    /// 这是 Objective-C 异常，Swift 的 `try` **接不住**，唯一办法是**在碰它之前判掉**。
    /// 判定做成可注入的：测试把它设成 `false` 模拟未注册上下文，证明这条路径根本不去取用。
    static var contextReady: () -> Bool = { Notifier.defaultContextReady }

    /// `nonisolated`：只读 `Bundle.main`，不碰任何主线程状态；这样默认闭包（非 isolated
    /// 函数值）才能引用它，调用方（MainActor）也照常能调。
    nonisolated static var defaultContextReady: Bool {
        Bundle.main.bundleURL.pathExtension == "app" && Bundle.main.bundleIdentifier != nil
    }

    /// 兼容旧调用点：`available` 就是"当前进程能不能碰通知中心"。
    static var available: Bool { contextReady() }

    /// 通知中心的取用口。默认真的取；测试注入替身（计数/返回 nil），
    /// 用来证明未注册上下文里这条路径**根本没取用**。
    static var centerProvider: () -> UNUserNotificationCenter? = { UNUserNotificationCenter.current() }

    /// 取用系统通知中心：**唯一入口**。未就绪时返回 nil（退化为"通知不可用"），
    /// 绝不裸调 `UNUserNotificationCenter.current()`。
    static func usableCenter() -> UNUserNotificationCenter? {
        guard contextReady() else { return nil }
        return centerProvider()
    }

    /// 绑定通知回调代理。这段以前在 `AppDelegate.applicationDidFinishLaunching` 里
    /// **无条件**写 `UNUserNotificationCenter.current().delegate = self`（`HermesLinkApp.swift:45`），
    /// 未注册上下文里当场 SIGABRT；现在走同一道守卫。
    static func bindDelegate(_ delegate: UNUserNotificationCenterDelegate) {
        guard let center = usableCenter() else {
            Log.write("notify delegate skipped: 无合法启动上下文")
            return
        }
        center.delegate = delegate
    }

    // MARK: - 通知动作（直接回复 / 直接批准）

    /// 消息通知：右侧一个「回复」输入框（`UNTextInputNotificationAction`）。
    ///
    /// 分类必须**在 launch 时注册一次**（`registerCategories()`），且投递时 `content.categoryIdentifier`
    /// 要指到它；两者缺一，横幅上就是一个按钮都没有 —— 和"写错了"看起来一模一样。
    static func messageCategory() -> UNNotificationCategory {
        let reply = UNTextInputNotificationAction(
            identifier: NotificationActionID.reply,
            title: L10n.t("回复"),
            options: [],
            textInputButtonTitle: L10n.t("发送回复"),
            textInputPlaceholder: L10n.t("回复…"))
        return UNNotificationCategory(identifier: NotificationActionID.categoryMessage,
                                      actions: [reply],
                                      intentIdentifiers: [],
                                      options: [])
    }

    /// 审批通知（只读命令）：批准 + 拒绝。
    static func approvalCategory() -> UNNotificationCategory {
        UNNotificationCategory(identifier: NotificationActionID.categoryApproval,
                               actions: [approveAction(), denyAction()],
                               intentIdentifiers: [],
                               options: [])
    }

    /// 审批通知（非只读命令）：只给拒绝。
    ///
    /// 为什么不是一个 category 加两个 action：category 的 action 列表是**按类别**固定的，
    /// 做不到"这条通知只显示一个"。Android 是逐条 `addAction`，这里只能拆成两个类别。
    /// 边界与 Android 一致：能批准的前提是服务端 `meta.readonly`（默认拒绝），客户端不自己判。
    static func approvalDenyCategory() -> UNNotificationCategory {
        UNNotificationCategory(identifier: NotificationActionID.categoryApprovalDeny,
                               actions: [denyAction()],
                               intentIdentifiers: [],
                               options: [])
    }

    private static func approveAction() -> UNNotificationAction {
        UNNotificationAction(identifier: NotificationActionID.approve,
                             title: L10n.t("批准一次"),
                             options: [])
    }

    private static func denyAction() -> UNNotificationAction {
        // destructive：拒绝会让 agent 那一轮停下来，红字比灰字诚实。
        UNNotificationAction(identifier: NotificationActionID.deny,
                             title: L10n.t("拒绝"),
                             options: [.destructive])
    }

    /// 注册了的三类（消息 / 审批 / 只拒绝）。测试直接读它，不需要通知中心。
    static var categories: Set<UNNotificationCategory> {
        [messageCategory(), approvalCategory(), approvalDenyCategory()]
    }

    static func registerCategories() {
        guard let center = usableCenter() else { return }
        let set = categories
        center.setNotificationCategories(set)
        Log.write("notify categories: " + set.map(\.identifier).sorted().joined(separator: ","))
    }

    /// 一条审批通知该用哪个类别：能批准 → 批准+拒绝；只能拒绝 → 只拒绝；都不成立 → 消息类别。
    static func categoryIdentifier(for meta: [String: Any]?) -> String {
        if ApprovalNotice.mayApprove(meta: meta) { return NotificationActionID.categoryApproval }
        if ApprovalNotice.mayDeny(meta: meta) { return NotificationActionID.categoryApprovalDeny }
        return NotificationActionID.categoryMessage
    }


    // 这两个状态只被主线程读写（通知回调里用 Task { @MainActor }），
    // 但 Swift 6 不允许裸的可变全局，所以整个类型标 @MainActor。
    private static var authorized = false
    private static var asked = false

    /// 设置页「后台接收」的读数：当前通知授权状态。没有 .app bundle 时返回 nil
    /// （与 `requestPermissionIfNeeded` 同一道保护）。
    static func notificationsAllowed() async -> Bool? {
        guard let center = usableCenter() else { return nil }
        let settings = await center.notificationSettings()
        return settings.authorizationStatus == .authorized
            || settings.authorizationStatus == .provisional
    }

    static func requestPermissionIfNeeded() {
        guard !asked, let center = usableCenter() else { return }
        asked = true
        center.requestAuthorization(options: [.alert, .sound]) { ok, error in
            Task { @MainActor in
                authorized = ok
                if let error { Log.write("notify permission failed: \(error.localizedDescription)") }
            }
        }
    }


    /// 图标自检：系统横幅左上角取的是**提交通知的这个 bundle** 的 App Icon。
    /// 把发通知那一刻的真实身份与图标可解析性写进日志，免得只能靠"看横幅猜"。
    /// 判据：`icon_resolves=true` 说明 bundle 图标能被 AppKit 解析；若为 false，
    /// 说明 Info.plist/资源这一层就没接上，不必再去怀疑系统缓存或签名。
    static func logIdentity(_ tag: String) {
        let b = Bundle.main
        let named = NSImage(named: NSImage.applicationIconName)
        let appIcon = NSApplication.shared.applicationIconImage
        Log.write("notify \(tag): bundle=\(b.bundleURL.lastPathComponent) "
                  + "id=\(b.bundleIdentifier ?? "-") "
                  + "iconFile=\(b.infoDictionary?["CFBundleIconFile"] as? String ?? "-") "
                  + "iconName=\(b.infoDictionary?["CFBundleIconName"] as? String ?? "-") "
                  + "icon_resolves=\(named != nil) "
                  + "dockIcon=\(appIcon.map { "\(Int($0.size.width))x\(Int($0.size.height))" } ?? "nil")")
    }

    /// 前台不弹：窗口在前台时，用户已经能在聊天里看到这一句。
    /// 样例通知：用来核对"通知里有没有 App 图标"。不碰任何真实会话。
    static func notifySample(tag: String = "") {
        logIdentity("sample")
        // `--notify-test` 是文档里让人**直接** exec `Contents/MacOS/HermesLink` 的命令，
        // 那正是未注册的启动上下文：以前这里不判，`.current()` 一碰就 SIGABRT。
        guard let center = usableCenter() else {
            Log.out("跳过：无合法启动上下文（未注册），碰通知中心会崩")
            return
        }
        let c = UNMutableNotificationContent()
        c.title = "HermesLink"
        // tag 让 owner 能一眼认出"哪条是刚发的"（2026-11-06：没有时间戳时连发几条无法区分）
        let stamp = tag.isEmpty ? "" : "（\(tag)）"
        c.body = "通知预览\(stamp)：左侧方块是图标，不是图标就是 Info.plist/资产问题。"
        c.sound = .default
        let req = UNNotificationRequest(identifier: "sample-\(UUID().uuidString)", content: c, trigger: nil)
        center.requestAuthorization(options: [.alert, .sound]) { ok, err in
            Log.out("授权=\(ok) err=\(err?.localizedDescription ?? "-")")
            center.add(req) { e in
                Log.out("投递=\(e == nil ? "ok" : e!.localizedDescription)")
            }
        }
    }

    static func notifyIfBackground(title: String, body: String, key: String = "") {
        guard let center = usableCenter(), !NSApp.isActive else { return }
        requestPermissionIfNeeded()
        guard authorized else { return }

        let content = UNMutableNotificationContent()
        content.title = title
        // 一行足够，通知会被系统截断；这里先自己截，避免"看起来被截断"像 bug。
        content.body = body.count > 120 ? String(body.prefix(120)) + "…" : body
        content.sound = .default
        // 点通知要能跳回那个会话：把 (node, profile) 塞进 userInfo。
        content.userInfo = [NotificationUserInfoKey.chatKey: key]
        // 没有这一行就没有「回复」输入框：类别决定横幅上是哪几个按钮。
        content.categoryIdentifier = NotificationActionID.categoryMessage
        logIdentity("background")

        let request = UNNotificationRequest(
            identifier: UUID().uuidString, content: content, trigger: nil)
        center.add(request) { error in
            if let error { Log.write("notify failed: \(error.localizedDescription)") }
        }
    }

    /// 一条审批卡的横幅：带「批准一次 / 拒绝」（只读）或只带「拒绝」。
    ///
    /// 与 Android `Notify.approval` 同一条边界：只读判定在服务端（`meta.readonly`），
    /// 批准永远提交最低权限那个选项，绝不给「总是允许」留一键入口。
    static func notifyApproval(target: ChatTarget, meta: [String: Any]?, body: String) {
        guard let center = usableCenter(), !NSApp.isActive else { return }
        requestPermissionIfNeeded()
        guard authorized else { return }

        let content = UNMutableNotificationContent()
        content.title = target.node.isEmpty ? target.profile : "\(target.node) · \(target.profile)"
        let command = (meta?["command"] as? String) ?? ""
        let text = command.isEmpty ? body : command
        content.body = text.count > 120 ? String(text.prefix(120)) + "…" : text
        content.sound = .default
        content.userInfo = ApprovalNotice.userInfo(target: target, meta: meta)
        content.categoryIdentifier = categoryIdentifier(for: meta)
        logIdentity("approval")

        let request = UNNotificationRequest(
            identifier: UUID().uuidString, content: content, trigger: nil)
        // 闭包里只带值类型：`content`/`meta` 都不是 Sendable，捕进来就是一条编译警告。
        let key = target.key
        let category = content.categoryIdentifier
        let hasSession = ((meta?["session_key"] as? String) ?? "").isEmpty == false
        center.add(request) { error in
            if let error { Log.write("notify approval failed: \(error.localizedDescription)") }
            else { Log.write("notify approval key=\(key) category=\(category) session=\(hasSession)") }
        }
    }

    /// 一条新到的入站消息该弹哪种横幅：审批卡（带「批准/拒绝」）还是普通消息（带「回复」）。
    ///
    /// 分支放在这里而不是调用点：`AppState.swift` 有行数棘轮（`tools/check_file_sizes.py`
    /// 只许变小），而这属于通知的表现层决定。能不能「一键批准」仍由网关的 `meta.readonly`
    /// 判（服务端分类、默认拒绝），客户端只按结论选类别 —— 与 Android 同一条边界。
    static func notifyIncoming(kind: String, node: String, profile: String,
                               body: String, meta: [String: Any]?) {
        if kind == "approval" {
            notifyApproval(target: ChatTarget(node: node, profile: profile), meta: meta, body: body)
        } else {
            notifyIfBackground(title: "\(node) · \(profile)", body: body,
                               key: ChatTarget(node: node, profile: profile).key)
        }
    }

    /// 动作已经落地 → 那条横幅没有用途了。失败不报错：清不掉只是多留一条，不影响审批结果。
    static func clearDelivered(identifier: String) {
        guard !identifier.isEmpty, let center = usableCenter() else { return }
        center.removeDeliveredNotifications(withIdentifiers: [identifier])
    }
}
