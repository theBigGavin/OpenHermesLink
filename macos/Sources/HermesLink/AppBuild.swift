import Foundation

/// 构建号取值：从 bundle 的 `CFBundleVersion` 解析成 Int。
///
/// `helloFrame()` 里的 `app_build` 曾写死 `1`，导致自更新与诊断"装的是哪个包"判据失效。
/// 这里独立成一个可注入 `Bundle` 的函数，好写单测；取不到时回落 `0` 并记日志（不静默）。
enum AppBuild {
    static func current(bundle: Bundle) -> Int {
        guard let raw = bundle.infoDictionary?["CFBundleVersion"] as? String,
              let value = Int(raw) else {
            Log.write("app_build: CFBundleVersion 缺失或非数字，回落 0")
            return 0
        }
        return value
    }
}
