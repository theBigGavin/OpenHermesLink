import SwiftUI
import AppKit
import UserNotifications

struct HermesLinkApp: App {
    @StateObject private var state = AppState()
    @StateObject private var appearance = Appearance()
    @NSApplicationDelegateAdaptor(AppDelegate.self) private var delegate

    var body: some Scene {
        // 带 id 的 WindowGroup：`WindowReopener` 靠这个 id 调 `openWindow` 重建关掉的主窗口。
        WindowGroup(id: WindowReopener.sceneID) {
            RootView()
                .environmentObject(state)
                .environmentObject(appearance)
                // 主题与强调色在这里落地：Android 是 HermesLinkTheme 包住整棵树，Mac 用
                // preferredColorScheme + tint 达到同一效果（系统控件也跟着变色）。
                .preferredColorScheme(appearance.colorScheme)
                .tint(appearance.accent)
                .task { await state.boot() }
                // 下限取列表栏的最小值（320dp），窗口才能真的被拖进 compact 档；
                // 原来是 900，导致 <600dp 的单栏规则永远测不到。
                .frame(minWidth: CGFloat(AdaptiveLayout.listMinDp), minHeight: 560)
                // 关窗后要能重建：把 `openWindow` 装进 WindowReopener（#69）。
                .background(WindowReopenInstaller())
        }
        .commands {
            // 原来是 `CommandGroup(replacing: .newItem) {}`：把「新建窗口」连 ⌘N 一起抹掉（#69）。
            CommandGroup(replacing: .newItem) {
                Button(L10n.t("新建窗口")) {
                    Task { @MainActor in _ = WindowReopener.requestReopen() }
                }
                .keyboardShortcut("n")
            }
            CommandMenu("会话") {
                Button(L10n.t("刷新")) { Task { await state.refreshContacts() } }
                    .keyboardShortcut("r")
                Button(L10n.t("重新读取当前会话")) { Task { await state.reloadSelected() } }
                    .keyboardShortcut("r", modifiers: [.command, .shift])
            }
        }
    }
}

/// 通知点按要把窗口拉到前台并打开那条会话；SwiftUI 没有对应钩子，只能落到 AppDelegate。
///
/// 这里刻意**不加 @MainActor**：Swift 6 不允许 MainActor 隔离的类型去满足
/// UNUserNotificationCenterDelegate（它的回调协议本身不是隔离的）。
/// 因此静态引用用 nonisolated(unsafe)，回调里再显式跳回主 actor。
final class AppDelegate: NSObject, NSApplicationDelegate, UNUserNotificationCenterDelegate {
    nonisolated(unsafe) static weak var shared: AppState?

    func applicationDidFinishLaunching(_ notification: Notification) {
        // 这一句以前是**无条件**的 `UNUserNotificationCenter.current().delegate = self`：
        // 未注册的启动上下文（`swift run` / 裸 exec `.build/.../HermesLink`）里
        // `current()` 会断言 -> SIGABRT（#215）。改走 `Notifier.bindDelegate`，它内部先判
        // 合法上下文，拿不到就退化为"通知不可用"而不是崩，绝不裸调 `.current()`。
        Notifier.bindDelegate(self)
        // 通知动作的类别要在**第一次投递之前**注册：注册晚于投递时，横幅上就一个按钮都没有
        // （系统按"未知类别"渲染，看起来跟没写这段代码一模一样）。
        // `registerCategories()` 自己走同一道守卫：未注册上下文里碰通知中心会抛。
        Notifier.registerCategories()

        // 小程序宿主的端到端探针：在真实 GUI 会话里加载一页、把三块结果写文件后退出。
        // 没有这一步，Mac 端就只能靠肉眼；而屏幕上没有录制权限时，肉眼也没有。
        let args = CommandLine.arguments
        if let i = args.firstIndex(of: "--miniapp-probe-file"), args.count > i + 1 {
            let out = args[i + 1]
            // 立刻留一条"参数确实传进来了"的痕迹：否则分不清是没启动、没传参、还是页面失败。
            try? "started \(Date())".write(toFile: out + ".started", atomically: true, encoding: .utf8)
            var url = "https://gateway.example.com/miniapp/selftest"
            if let j = args.firstIndex(of: "--miniapp-probe-url"), args.count > j + 1 { url = args[j + 1] }
            Task { @MainActor in MiniAppProbe.runInApp(outputPath: out, urlString: url) }
        }
    }

    /// 点 Dock / 双击 / `open` 回到 App 时，主窗口关掉再也回不来（#69）：单个 `WindowGroup`
    /// 关掉后没有可见窗口，系统默认实现不重建。AppKit 固定在主线程回调，`WindowReopener`
    /// 是 MainActor 隔离，故走 `assumeIsolated` 在本次回调内同步重建。
    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        if ReopenDecision.shouldReopen(hasVisibleWindows: flag) {
            MainActor.assumeIsolated { _ = WindowReopener.requestReopen() }
        }
        return true
    }

    nonisolated func userNotificationCenter(_ center: UNUserNotificationCenter,
                                            didReceive response: UNNotificationResponse,
                                            withCompletionHandler completionHandler: @escaping () -> Void) {
        // 判定全在纯函数 `NotificationActionPlan.make` 里（可测），这里只提取三个事实：
        // 哪个 action、userInfo（会话键 + session_key + choice）、输入框里的文本。
        let userInfo = response.notification.request.content.userInfo
        let replyText = (response as? UNTextInputNotificationResponse)?.userText
        let plan = NotificationActionPlan.make(action: response.actionIdentifier,
                                               userInfo: userInfo,
                                               replyText: replyText)
        let identifier = response.notification.request.identifier
        Log.write("notify action=\(response.actionIdentifier) key=\(userInfo[NotificationUserInfoKey.chatKey] as? String ?? "-")")
        Task { @MainActor in
            // 只有"点横幅本体"才抢焦点；在横幅上回一句/批一次不该把人从别的窗口拽过来。
            if case .open = plan { NSApp.activate(ignoringOtherApps: true) }
            guard let state = AppDelegate.shared else {
                Log.write("notify action dropped: AppState 未就绪")
                return
            }
            let handled = await NotificationActionRouter(state).perform(plan)
            // 处理完就把这条横幅收掉（Android 的 Notify.clear 同一语义）；
            // 失败时**故意留着** —— 用户还能进 App 再回一次/再批一次。
            if handled { Notifier.clearDelivered(identifier: identifier) }
        }
        completionHandler()
    }
}

struct RootView: View {
    @EnvironmentObject private var state: AppState
    @EnvironmentObject private var appearance: Appearance

    var body: some View {
        if state.creds == nil {
            PairingView()
        } else {
            ContentView()
        }
    }
}

/// 配对：输入 6 位码，换回这台 Mac 自己的设备凭据。
///
/// 必须走隧道域名（公网 CA 证书）：直连地址是自签证书，配对阶段还没有 pin，
/// 用它会得到"连不上"（旧客户端踩过，这里直接不提供那个选项）。
struct PairingView: View {
    @EnvironmentObject private var state: AppState
    @State private var code = ""
    @State private var busy = false
    @State private var error: String?

    var body: some View {
        VStack(spacing: Ux.spaceMd) {
            Image(systemName: "bird")
                .font(.system(size: 44, weight: .light))
            Text("HermesLink").font(.title2).bold()
            Text(L10n.t("在这台 Mac 之外签发的 6 位配对码（10 分钟内有效、只能用一次）。"))
                .font(.callout)
                .foregroundStyle(.secondary)
                .multilineTextAlignment(.center)
                .frame(maxWidth: 380)

            TextField("配对码", text: $code)
                .textFieldStyle(.roundedBorder)
                .frame(width: WindowMetrics.pairingFieldWidth)
                .onSubmit { Task { await pair() } }

            Button(busy ? "配对中…" : "配对") { Task { await pair() } }
                .disabled(code.count < 6 || busy)
                .keyboardShortcut(.defaultAction)

            if let error {
                Text(error).font(.callout).foregroundStyle(.red)
                    .frame(maxWidth: 420).multilineTextAlignment(.center)
            }
        }
        .padding(Ux.spaceXl + Ux.spaceXs)
    }

    private func pair() async {
        busy = true
        error = nil
        defer { busy = false }
        do {
            let api = GatewayAPI(base: "https://gateway.example.com")
            let creds = try await api.redeemPairingCode(code, deviceName: Host.current().localizedName ?? "Mac")
            try CredentialsStore.save(creds)
            state.creds = creds
            await state.connect()
        } catch {
            self.error = "配对失败：\(error.localizedDescription)"
        }
    }
}
