import Foundation

/// iOS 端连网关所需的三样东西。与 macOS 端**同一口径**（见 macos/Sources/HermesLink/GatewayLink.swift）：
/// base = 网关 REST/WS 基址；deviceId = `d_...`（WS 握手只送它）；secret = 配对得到的设备密钥。
///
/// 骨架阶段不做配对 UI：值先看环境变量（给无头自测/门禁用 `simctl launch` 注入），
/// 再退回 UserDefaults（键名与 macOS 端保持一致，方便后续接同一套配对流程）。
/// 不落任何凭据到仓库。
struct AppConfig {
    static let baseKey = "cd.hermes.hermeslink.gateway.base"
    static let deviceIdKey = "cd.hermes.hermeslink.gateway.deviceId"
    static let secretKey = "cd.hermes.hermeslink.gateway.secret"

    var base: String
    var deviceId: String
    var secret: String

    static func load(_ defaults: UserDefaults = .standard) -> AppConfig {
        let env = ProcessInfo.processInfo.environment
        func pick(_ envKey: String, _ storeKey: String) -> String {
            if let v = env[envKey], !v.isEmpty { return v }
            return defaults.string(forKey: storeKey) ?? ""
        }
        return AppConfig(
            base: pick("HERMESLINK_GATEWAY_BASE", baseKey),
            deviceId: pick("HERMESLINK_DEVICE_ID", deviceIdKey),
            secret: pick("HERMESLINK_DEVICE_SECRET", secretKey)
        )
    }

    var isConfigured: Bool { !base.isEmpty && !deviceId.isEmpty && !secret.isEmpty }
}
