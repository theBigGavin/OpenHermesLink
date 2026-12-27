// swift-tools-version: 6.0
import PackageDescription

// 原生 macOS 客户端。为什么是 Swift 而不是继续用 Compose Desktop：
//   - 那个实现体积 110 MB、冷启动秒级、通知只能靠 TrayIcon 绕路，而且和 Android 分叉严重；
//   - Mac 端要的是"原生存在感"，不是复用 Kotlin；
//   - 代价是协议层多一份实现 —— 所以这里把协议写成独立的、可自测的一层（GatewayAPI/GatewayLink），
//     并用 `--selftest` 对着真实网关跑一遍，避免"写完不知道对不对"。
let package = Package(
    name: "HermesLink",
    platforms: [.macOS(.v14)],
    dependencies: [
        // 终端模拟器：SSH 会话里跑 vim/top 这类全屏程序，自己写 ANSI 解析器是另一个项目。
        // SwiftTerm 是纯 Swift、无外部依赖、macOS/iOS 通用（以后 iOS 端能直接复用这个视图）。
        .package(url: "https://github.com/migueldeicaza/SwiftTerm.git", from: "1.2.0"),
    ],
    targets: [
        .executableTarget(
            name: "HermesLink",
            dependencies: [.product(name: "SwiftTerm", package: "SwiftTerm")],
            path: "Sources/HermesLink"
        ),
        .testTarget(
            name: "HermesLinkTests",
            dependencies: ["HermesLink"],
            path: "Tests/HermesLinkTests"
        ),
    ]
)
