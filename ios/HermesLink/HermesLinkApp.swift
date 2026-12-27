import SwiftUI

/// iOS 客户端入口（SwiftUI）。与 Android/macOS 同一个网关、同一套协议；
/// 协议帧在 `GatewayLink.swift` 里与 macOS 端逐字同源，这里只负责把它挂到窗口上。
///
/// 无头自测：带 `--link-selftest` 启动参数或 `HERMESLINK_IOS_SELFTEST=1` 环境变量时，
/// 不进 UI，直接跑 `LinkSelftest`（连网关/认证/hello/收帧）并打印读数后退出 ——
/// 门禁 `ios_app_builds_and_runs` 靠 `simctl launch --console` 读这段输出。
@main
struct HermesLinkApp: App {
    init() {
        let args = CommandLine.arguments
        let env = ProcessInfo.processInfo.environment
        if args.contains("--link-selftest") || env["HERMESLINK_IOS_SELFTEST"] == "1" {
            LinkSelftest.runAndExit()
        }
    }

    var body: some Scene {
        WindowGroup {
            ContentView()
        }
    }
}
