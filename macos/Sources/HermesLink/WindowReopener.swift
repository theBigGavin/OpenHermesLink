import AppKit
import SwiftUI

/// M-3（#69）：主窗口关掉后，⌘N 与 reopen 都要能把主窗口拉回来。
///
/// 改前两处导致回不来：`HermesLinkApp.swift:25` 的 `CommandGroup(replacing: .newItem) {}`
/// 把「新建窗口」整组替换成空（⌘N 被清空）；`AppDelegate` 没实现 reopen 回调，单
/// `WindowGroup` 关掉后没有可见窗口，默认实现不重建。修法：唯一入口 + 可注入工厂。
@MainActor
enum WindowReopener {
    /// 一次重开的窗口句柄替身：同一对象 = 没重建，新对象 = 新建了窗口。
    final class Handle { let id = UUID() }

    /// 主窗口所在的 `WindowGroup(id:)`。
    static let sceneID = "main"

    /// 新建主窗口的工厂；`WindowReopenInstaller` 出现时替换成真实 `openWindow`。
    static var makeMainWindow: @MainActor () -> Handle = defaultFactory

    /// 最近一次请求重开得到的句柄；从未请求过是 nil。
    private(set) static var current: Handle?

    /// 关窗后请求重开：⌘N 菜单命令与 `applicationShouldHandleReopen` 共用此口。
    @discardableResult
    static func requestReopen() -> Handle {
        let handle = makeMainWindow()
        current = handle
        Log.write("window reopen: 派发重建主窗口")
        return handle
    }

    /// 测试用：还原工厂与状态，避免静态状态串台。
    static func resetForTesting() {
        makeMainWindow = defaultFactory
        current = nil
    }

    private static func defaultFactory() -> Handle {
        Log.write("window reopen: openWindow 未安装（应只在离屏/测试上下文）")
        return Handle()
    }
}

/// reopen 决策：没有任何可见窗口才需要重建。纯函数，测试不依赖 `NSApplication`。
enum ReopenDecision {
    static func shouldReopen(hasVisibleWindows: Bool) -> Bool { !hasVisibleWindows }
}

/// 把 `openWindow` 装进 `WindowReopener`：挂在窗口存在时，关窗后闭包仍在，reopen 才能重建。
struct WindowReopenInstaller: View {
    @Environment(\.openWindow) private var openWindow

    var body: some View {
        Color.clear
            .frame(width: 0, height: 0)
            .onAppear {
                WindowReopener.makeMainWindow = {
                    openWindow(id: WindowReopener.sceneID)
                    return WindowReopener.Handle()
                }
            }
    }
}
