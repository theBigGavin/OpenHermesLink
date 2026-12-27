import Foundation

// CLI 模式下 stdout 默认块缓冲：输出被 timeout/kill 打断时整段丢失，
// 调试"卡住"的问题时这条最要命。
setvbuf(stdout, nil, _IONBF, 0)

// 一个可执行文件多种模式：
//   HermesLink                → 正常启动 GUI
//   HermesLink --selftest     → 对着真实网关跑一遍协议（连接/订阅/收帧），打印读数后退出
//   HermesLink --check-update → 只问网关"Mac 版最新是哪版"，不下载
//   HermesLink --update-dry-run → 查 + 下载 + 验签 + 挂载，但不换包（换包会自杀重启）
//   HermesLink --notify-test  → 发一条样例通知，用来核对"通知里有没有 App 图标"
//   HermesLink --render-shot <png> → 离屏渲染聊天界面成 PNG（没有屏幕录制权限时核对版式）
// 为什么要有这些：Swift 端是协议的第三份实现，没有自测就只能"打开看看"，而
// "界面在线但收不到推送"这类问题恰恰看不出来（旧桌面端就是这么坏的）。
let args = CommandLine.arguments
// 复现用：`--open-chat node/profile` 启动后直接打开那个会话，不用手点。
// 配合 HERMESLINK_PROFILE=1 可以在无人操作时量"这一屏多久重算一次"。
if let i = args.firstIndex(of: "--open-chat"), args.count > i + 1 {
    LaunchArgs.openChat = args[i + 1]
}
if let i = args.firstIndex(of: "--bench-scroll") {
    // 滚动时效基准：`--bench-scroll <node/profile>`（可加 `--synthetic N` 与 `--rounds N`）
    let key = args.count > i + 1 ? args[i + 1] : ""
    let synth = args.firstIndex(of: "--synthetic").flatMap { args.count > $0 + 1 ? Int(args[$0 + 1]) : nil } ?? 0
    let rounds = args.firstIndex(of: "--rounds").flatMap { args.count > $0 + 1 ? Int(args[$0 + 1]) : nil } ?? 7
    // `--window N`：模拟 ChatView 的渲染窗口（数据全量、只渲染最近 N 行）。0 = 不设上界。
    let window = args.firstIndex(of: "--window").flatMap { args.count > $0 + 1 ? Int(args[$0 + 1]) : nil } ?? 0
    ScrollBench.runAndExit(key: key, synthetic: synth, rounds: rounds, windowCap: window)
} else if let i = args.firstIndex(of: "--update-states") {
    // 假包源下的四态回放：`--update-states <url> <sha256>`，不连网关、不换包。
    let url = args.count > i + 1 ? args[i + 1] : ""
    let sha = args.count > i + 2 ? args[i + 2] : ""
    SelfTest.updateStatesAndExit(url: url, sha: sha)
} else if let i = args.firstIndex(of: "--detail-probe") {
    // `--detail-probe node/profile`：连真网关跑一次会话详情（四块 + 四桶分页），打印读数后退出。
    let key = args.count > i + 1 ? args[i + 1] : ""
    SessionDetailProbe.runAndExit(key)
} else if let i = args.firstIndex(of: "--runtime-probe") {
    // `--runtime-probe node/profile`：连真网关订阅该会话、发 runtime.get，打印节点回的 model/provider。
    // 只读，不发消息；用于 owner 的多端一致性验收（M-423）。
    let key = args.count > i + 1 ? args[i + 1] : ""
    RuntimeProbe.runAndExit(key)
} else if let i = args.firstIndex(of: "--diagnostics-probe") {
    // 真链路发一条 chat.load 上报，打印网关状态码与响应体；再发缺 kind 的对照。
    Mac3Probes.run("diagnostics", Array(args[(i + 1)...]))
} else if let i = args.firstIndex(of: "--snapshot-probe") {
    // 在线读一次详情落快照，再把端点指到不可达读一次（命中快照）；`--offline-only` 跳过在线读取。
    Mac3Probes.run("snapshot", Array(args[(i + 1)...]))
} else if let i = args.firstIndex(of: "--hud-probe") {
    // 读一次会话，打印 HUD 的 raw 快照。
    Mac3Probes.run("hud", Array(args[(i + 1)...]))
} else if let i = args.firstIndex(of: "--decisions-probe") {
    // `--decisions-probe <profile> [create]`：连真网关读决策列表；带 create 时造一条临时决策、
    // 裁决、再读列表确认已决（跨端同步证据）。
    DecisionPanelProbe.runAndExit(Array(args[(i + 1)...]))
} else if let i = args.firstIndex(of: "--approval-probe") {
    // `--approval-probe node/profile`：用对齐后的身份三元组 POST 审批端点，打印状态码。
    let key = args.count > i + 1 ? args[i + 1] : ""
    DecisionPanelProbe.runApprovalAndExit(key)
} else if args.contains("--vnc-route-probe") {
    // VNC 直连择优真机读数：真分配（可达就选它）+ 合成不可达（回退结论，预算内）。
    VncRouteProbe.runAndExit(Array(args.dropFirst()))
} else if args.contains("--maintenance-probe") {
    // 维护面板真机读数：两张卡（电量趋势 / 连通性热力图）+ 空态。可选 --reset / --no-backfill。
    MaintenanceProbe.runAndExit(Array(args.dropFirst()))
} else if let i = args.firstIndex(of: "--sign-preflight") {
    // 打包脚本签名前调用：判 console 用户 + keychain 可用性，不满足给可执行提示（#58）。
    SignPreflight.runAndExit(identity: args.count > i + 1 ? args[i + 1] : "")
} else if args.contains("--selftest") {
    // `--selftest --pin`：只跑 PIN 门（临时 store，不碰真实 PIN）。
    if args.contains("--pin") { SelfTest.pinGateAndExit() }
    // `--selftest --trace`：只跑 trace 级日志（纯函数，不连网；判据 trace_logging_macos ①~④）。
    if args.contains("--trace") { SelfTest.traceLoggingAndExit() }
    SelfTest.runAndExit()
} else if args.contains("--check-update") {
    SelfTest.checkUpdateAndExit()
} else if args.contains("--update-dry-run") {
    SelfTest.updateDryRunAndExit()
} else if let i = args.firstIndex(of: "--render-list") {
    let out = args.count > i + 1 ? args[i + 1] : "/tmp/hermeslink-list.png"
    RenderShot.runList(path: out)
    exit(0)
} else if let i = args.firstIndex(of: "--render-shot") {
    let out = args.count > i + 1 ? args[i + 1] : "/tmp/hermeslink-chat.png"
    // ImageRenderer 必须在主线程跑；CLI 模式下没有 AppKit 事件循环，直接在主线程同步渲染即可。
    RenderShot.run(path: out)
    exit(0)
} else if let i = args.firstIndex(of: "--render-thread") {
    let key = args.count > i + 1 ? args[i + 1] : ""
    let out = args.count > i + 2 ? args[i + 2] : "/tmp/hermeslink-thread.png"
    let limit = args.count > i + 3 ? (Int(args[i + 3]) ?? 60) : 60
    RenderShot.runThread(key: key, path: out, limit: limit)
    exit(0)
} else if let i = args.firstIndex(of: "--render-pin") {
    // 锁屏两张（浅色/深色）：没有屏幕录制权限时核对版式的唯一办法。
    let dir = args.count > i + 1 ? args[i + 1] : "/tmp"
    RenderShot.runPin(dir: dir)
    exit(0)
} else if let i = args.firstIndex(of: "--render-text") {
    let out = args.count > i + 1 ? args[i + 1] : "/tmp/hermeslink-text.png"
    let sample = args.count > i + 2 ? args[i + 2] : "md"
    RenderShot.runText(path: out, sample: sample)
    exit(0)
} else if let i = args.firstIndex(of: "--render-handoff") {
    let out = args.count > i + 1 ? args[i + 1] : "/tmp/hermeslink-handoff.png"
    RenderShot.runHandoff(path: out)
    exit(0)
} else if let i = args.firstIndex(of: "--render-devices") {
    let out = args.count > i + 1 ? args[i + 1] : "/tmp/hermeslink-devices.png"
    RenderShot.runDevices(path: out)
    exit(0)
} else if let i = args.firstIndex(of: "--render-settings") {
    let out = args.count > i + 1 ? args[i + 1] : "/tmp/hermeslink-settings.png"
    RenderShot.runSettings(path: out)
    exit(0)
} else if let i = args.firstIndex(of: "--render-appearance") {
    let out = args.count > i + 1 ? args[i + 1] : "/tmp/hermeslink-appearance.png"
    RenderShot.runAppearance(path: out)
    exit(0)
} else if args.contains("--miniapp-sessions-probe") {
    // 多会话浮窗的 m1 读数：纯逻辑（上限/拒绝不丢/角标/扇形对称/(node,slug) 定位）+ 离屏 WebView 保活。
    MiniAppSessionsProbe.runAndExit()
} else if let i = args.firstIndex(of: "--miniapp-probe") {
    let url = args.count > i + 1 ? args[i + 1] : "https://gateway.example.com/miniapp/selftest"
    exit(MiniAppProbe.run(urlString: url))
} else if let i = args.firstIndex(of: "--notify-test") {
    // 从 .app 内部跑（/Applications/HermesLink.app/Contents/MacOS/HermesLink --notify-test [tag]）
    // 才拿得到 bundle，通知才会归属到这个 App 并带上图标。tag 会写进正文，便于区分连发的几条。
    let tag = args.count > i + 1 ? args[i + 1] : ""
    Log.out("bundle=\(Bundle.main.bundleURL.lastPathComponent) id=\(Bundle.main.bundleIdentifier ?? "-") tag=\(tag)")
    Notifier.notifySample(tag: tag)
    RunLoop.main.run(until: Date().addingTimeInterval(3))
    exit(0)
} else if args.contains("--perf") {
    PerfProbe.runCLIAndExit()
} else if args.contains("--update-install") {
    SelfTest.updateInstallAndExit()
} else {
    HermesLinkApp.main()
}
