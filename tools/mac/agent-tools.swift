// HermesLink 远程取证工具（macOS）
//
// 为什么要有它：mac 上截屏与模拟按键都受 TCC 管，授权是**按"请求方二进制"**记的。
// 从 ssh 里临时调 `screencapture` / `osascript`，每次落到不同的 responsible process，
// 于是每次都被拦；而随手重编一个 helper，cdhash 变了同样失效。
//
// 规则：**这一个文件只编译一次**，装到固定路径 `/Users/gavin/bin/hermeslink-agent-tools`，
// 之后所有远程取证都走这个绝对路径。重编 = 换了一个二进制 = 之前给的授权作废。
//
// 用法：
//   hermeslink-agent-tools shot   <png 路径>        # 截当前主屏（ScreenCaptureKit，需要 屏幕录制）
//   hermeslink-agent-tools keys   <文本>            # 往当前焦点输入文本（需要 辅助功能）
//   hermeslink-agent-tools key    <键码>            # 例如 36 = Return（需要 辅助功能）
//   hermeslink-agent-tools click  <x> <y>           # 点一下（需要 辅助功能）
//   hermeslink-agent-tools scroll <dx> <dy>         # 滚轮（负 dy = 向上）
//   hermeslink-agent-tools drag   <x1> <y1> <x2> <y2>  # 拖动（滚动区抓取）
//   hermeslink-agent-tools prompt                    # 弹系统授权窗（屏幕录制）
//   hermeslink-agent-tools trust                     # 打印当前是否已拿到两项权限
//
// 编译（只做一次）：
//   swiftc -O -o /Users/gavin/bin/hermeslink-agent-tools tools/mac/agent-tools.swift
//
// 授权位置（系统设置 → 隐私与安全性）：
//   屏幕录制      → 添加 /Users/gavin/bin/hermeslink-agent-tools
//   辅助功能      → 添加 /Users/gavin/bin/hermeslink-agent-tools

import AppKit
import ApplicationServices
import CoreGraphics
import ScreenCaptureKit

func fail(_ message: String, _ code: Int32 = 1) -> Never {
    FileHandle.standardError.write((message + "\n").data(using: .utf8)!)
    exit(code)
}

func screenTrusted() -> Bool {
    CGPreflightScreenCaptureAccess()
}

func accessibilityTrusted() -> Bool {
    AXIsProcessTrusted()
}

func shot(_ path: String) -> Never {
    guard screenTrusted() else {
        fail("no-screen-recording-permission: 在 系统设置 → 隐私与安全性 → 屏幕录制 里添加 /Users/gavin/bin/hermeslink-agent-tools", 3)
    }
    // macOS 15 起 CGDisplayCreateImage 被移除，正路是 ScreenCaptureKit。
    // 用信号量把异步 API 变成同步 CLI：这个工具只需要"截一张、退出"。
    let sem = DispatchSemaphore(value: 0)
    var exitCode: Int32 = 0
    Task {
        defer { sem.signal() }
        do {
            let content = try await SCShareableContent.excludingDesktopWindows(false, onScreenWindowsOnly: true)
            guard let display = content.displays.first else {
                FileHandle.standardError.write("capture-failed: no display\n".data(using: .utf8)!)
                exitCode = 4
                return
            }
            let filter = SCContentFilter(display: display, excludingWindows: [])
            let config = SCStreamConfiguration()
            config.width = display.width
            config.height = display.height
            config.showsCursor = false
            let image = try await SCScreenshotManager.captureImage(contentFilter: filter, configuration: config)
            let rep = NSBitmapImageRep(cgImage: image)
            guard let png = rep.representation(using: .png, properties: [:]) else {
                FileHandle.standardError.write("encode-failed\n".data(using: .utf8)!)
                exitCode = 5
                return
            }
            try png.write(to: URL(fileURLWithPath: path))
            print("shot \(path) \(rep.pixelsWide)x\(rep.pixelsHigh) \(png.count)B")
        } catch {
            FileHandle.standardError.write("capture-failed: \(error.localizedDescription)\n".data(using: .utf8)!)
            exitCode = 4
        }
    }
    sem.wait()
    exit(exitCode)
}

func requireAccessibility() {
    guard accessibilityTrusted() else {
        fail("no-accessibility-permission: 在 系统设置 → 隐私与安全性 → 辅助功能 里添加 /Users/gavin/bin/hermeslink-agent-tools", 7)
    }
}

func typeText(_ text: String) -> Never {
    requireAccessibility()
    let source = CGEventSource(stateID: .hidSystemState)
    for scalar in text.unicodeScalars {
        var unit = UniChar(scalar.value)
        guard let down = CGEvent(keyboardEventSource: source, virtualKey: 0, keyDown: true),
              let up = CGEvent(keyboardEventSource: source, virtualKey: 0, keyDown: false) else { continue }
        down.keyboardSetUnicodeString(stringLength: 1, unicodeString: &unit)
        up.keyboardSetUnicodeString(stringLength: 1, unicodeString: &unit)
        down.post(tap: .cghidEventTap)
        up.post(tap: .cghidEventTap)
        usleep(8_000)
    }
    print("typed \(text.count) chars")
    exit(0)
}

func pressKey(_ code: CGKeyCode) -> Never {
    requireAccessibility()
    let source = CGEventSource(stateID: .hidSystemState)
    CGEvent(keyboardEventSource: source, virtualKey: code, keyDown: true)?.post(tap: .cghidEventTap)
    usleep(30_000)
    CGEvent(keyboardEventSource: source, virtualKey: code, keyDown: false)?.post(tap: .cghidEventTap)
    print("key \(code)")
    exit(0)
}

/// 滚轮：dy 为负数向上、正数向下（macOS 的 wheel1 方向）。一次发 5 个 tick 更像"滚一屏"。
func scroll(_ dx: Int32, _ dy: Int32) -> Never {
    requireAccessibility()
    let source = CGEventSource(stateID: .hidSystemState)
    for _ in 0..<5 {
        if let event = CGEvent(scrollWheelEvent2Source: source, units: .line,
                               wheelCount: 2, wheel1: dy, wheel2: dx, wheel3: 0) {
            event.post(tap: .cghidEventTap)
        }
        usleep(20_000)
    }
    print("scroll \(dx),\(dy)")
    exit(0)
}

/// 拖动：从 (x1,y1) 拖到 (x2,y2)。滚动区的"抓住内容往上拉"用它，
/// 比 AXScrollUpByPage 可靠（后者在 SwiftUI 的 ScrollView 上返回 -25204）。
func drag(_ x1: CGFloat, _ y1: CGFloat, _ x2: CGFloat, _ y2: CGFloat) -> Never {
    requireAccessibility()
    let start = CGPoint(x: x1, y: y1)
    let end = CGPoint(x: x2, y: y2)
    CGEvent(mouseEventSource: nil, mouseType: .leftMouseDown, mouseCursorPosition: start, mouseButton: .left)?.post(tap: .cghidEventTap)
    usleep(60_000)
    let steps = 12
    for i in 1...steps {
        let t = CGFloat(i) / CGFloat(steps)
        let point = CGPoint(x: start.x + (end.x - start.x) * t, y: start.y + (end.y - start.y) * t)
        CGEvent(mouseEventSource: nil, mouseType: .leftMouseDragged, mouseCursorPosition: point, mouseButton: .left)?.post(tap: .cghidEventTap)
        usleep(12_000)
    }
    CGEvent(mouseEventSource: nil, mouseType: .leftMouseUp, mouseCursorPosition: end, mouseButton: .left)?.post(tap: .cghidEventTap)
    print("drag \(Int(x1)),\(Int(y1)) → \(Int(x2)),\(Int(y2))")
    exit(0)
}

func click(_ x: CGFloat, _ y: CGFloat) -> Never {
    requireAccessibility()
    let point = CGPoint(x: x, y: y)
    CGEvent(mouseEventSource: nil, mouseType: .leftMouseDown, mouseCursorPosition: point, mouseButton: .left)?.post(tap: .cghidEventTap)
    usleep(40_000)
    CGEvent(mouseEventSource: nil, mouseType: .leftMouseUp, mouseCursorPosition: point, mouseButton: .left)?.post(tap: .cghidEventTap)
    print("click \(Int(x)),\(Int(y))")
    exit(0)
}

let args = Array(CommandLine.arguments.dropFirst())
guard let command = args.first else {
    fail("usage: shot <png> | keys <text> | key <code> | click <x> <y> | trust")
}

switch command {
case "shot":
    guard args.count > 1 else { fail("usage: shot <png>") }
    shot(args[1])
case "keys":
    guard args.count > 1 else { fail("usage: keys <text>") }
    typeText(args[1])
case "key":
    guard args.count > 1, let code = UInt16(args[1]) else { fail("usage: key <code>") }
    pressKey(CGKeyCode(code))
case "click":
    guard args.count > 2, let x = Double(args[1]), let y = Double(args[2]) else { fail("usage: click <x> <y>") }
    click(CGFloat(x), CGFloat(y))
case "scroll":
    guard args.count > 2, let dx = Int32(args[1]), let dy = Int32(args[2]) else { fail("usage: scroll <dx> <dy>") }
    scroll(dx, dy)
case "drag":
    guard args.count > 4, let x1 = Double(args[1]), let y1 = Double(args[2]),
          let x2 = Double(args[3]), let y2 = Double(args[4]) else { fail("usage: drag <x1> <y1> <x2> <y2>") }
    drag(CGFloat(x1), CGFloat(y1), CGFloat(x2), CGFloat(y2))
case "prompt":
    // 触发系统授权弹窗（弹窗归属于本 App）。从 ssh 里跑也能让本人在图形界面点「允许」。
    let granted = CGRequestScreenCaptureAccess()
    print("requested screen-capture access: \(granted ? "granted" : "pending")")
    // 从 ssh 里跑时没有图形会话依附，弹窗可能不出现；配合 `open -a … --args prompt`
    // 让进程活在 GUI 会话里，并留 8 秒给本人点「允许」。
    if !granted { Thread.sleep(forTimeInterval: 8) }
    exit(0)
case "trust":
    print("screen=\(screenTrusted() ? "granted" : "denied") accessibility=\(accessibilityTrusted() ? "granted" : "denied")")
    exit(0)
default:
    fail("unknown command: \(command)")
}
