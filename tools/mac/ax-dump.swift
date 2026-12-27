// 只读 AX 控件树（macOS）。用途：远程定位 HermesLink 里的输入框/消息行，
// 让"点哪儿、发没发出去、停在哪个会话"有控件级读数，而不是靠截图猜。
//
// 与 agent-tools 分开编译的原因：那个二进制已经拿到了 TCC 授权，重编会让授权作废。
// 这个工具只用辅助功能（AX）接口，不碰屏幕录制。
//
//   swiftc -O -o ~/bin/hl-ax tools/mac/ax-dump.swift
//   ~/bin/hl-ax dump [maxDepth]          # 打印前台 App（HermesLink）的控件树
//   ~/bin/hl-ax find "发消息"             # 找 value/title/description 含该串的控件及其屏幕坐标
//   ~/bin/hl-ax text                     # 只列可输入的控件（AXTextField / AXTextArea）
//   ~/bin/hl-ax set "文字"                # 直接把文字写进输入框（绕开输入法）
//   ~/bin/hl-ax press "发送"              # 按文字/描述点按钮

import AppKit
import ApplicationServices

func fail(_ m: String, _ code: Int32 = 1) -> Never {
    FileHandle.standardError.write((m + "\n").data(using: .utf8)!)
    exit(code)
}

func attr(_ el: AXUIElement, _ name: String) -> AnyObject? {
    var value: AnyObject?
    let err = AXUIElementCopyAttributeValue(el, name as CFString, &value)
    return err == .success ? value : nil
}

func str(_ el: AXUIElement, _ name: String) -> String {
    (attr(el, name) as? String) ?? ""
}

func axValue(_ el: AXUIElement, _ name: String) -> AXValue? {
    // Swift 6 不允许把 CF 类型做条件转换（永远成功），所以先查类型 ID 再按位取。
    guard let raw = attr(el, name), CFGetTypeID(raw) == AXValueGetTypeID() else { return nil }
    return unsafeBitCast(raw, to: AXValue.self)
}

func point(_ el: AXUIElement) -> CGPoint? {
    guard let v = axValue(el, kAXPositionAttribute) else { return nil }
    var p = CGPoint.zero
    return AXValueGetValue(v, .cgPoint, &p) ? p : nil
}

func size(_ el: AXUIElement) -> CGSize? {
    guard let v = axValue(el, kAXSizeAttribute) else { return nil }
    var s = CGSize.zero
    return AXValueGetValue(v, .cgSize, &s) ? s : nil
}

func children(_ el: AXUIElement) -> [AXUIElement] {
    (attr(el, kAXChildrenAttribute) as? [AXUIElement]) ?? []
}

let args = Array(CommandLine.arguments.dropFirst())
guard let command = args.first else { fail("usage: dump [depth] | find <text> | text") }

guard let app = NSWorkspace.shared.runningApplications.first(where: {
    $0.bundleIdentifier == "cd.hermes.hermeslink.mac" || $0.localizedName == "HermesLink"
}) else {
    fail("HermesLink 没在运行")
}
guard AXIsProcessTrusted() else {
    fail("no-accessibility-permission: 给运行本工具的进程开 辅助功能")
}

let root = AXUIElementCreateApplication(app.processIdentifier)
let pid = app.processIdentifier

func describe(_ el: AXUIElement, depth: Int) -> String {
    let role = str(el, kAXRoleAttribute)
    let title = str(el, kAXTitleAttribute)
    let value = str(el, kAXValueAttribute).replacingOccurrences(of: "\n", with: "⏎")
    let desc = str(el, kAXDescriptionAttribute)
    let id = str(el, kAXIdentifierAttribute)
    let p = point(el).map { "\(Int($0.x)),\(Int($0.y))" } ?? "?"
    let s = size(el).map { "\(Int($0.width))x\(Int($0.height))" } ?? "?"
    var line = String(repeating: "  ", count: depth) + "\(role) pos=\(p) size=\(s)"
    if !id.isEmpty { line += " id=\(id.prefix(40))" }
    if !title.isEmpty { line += " title=\(title.prefix(40))" }
    if !desc.isEmpty { line += " desc=\(desc.prefix(40))" }
    if !value.isEmpty { line += " value=\(value.prefix(80))" }
    return line
}

switch command {
case "dump":
    let maxDepth = args.count > 1 ? (Int(args[1]) ?? 6) : 6
    var out: [String] = []
    var stack: [(AXUIElement, Int)] = [(root, 0)]
    while let (el, depth) = stack.popLast() {
        out.append(describe(el, depth: depth))
        if depth < maxDepth {
            for child in children(el) { stack.append((child, depth + 1)) }
        }
    }
    print("pid=\(pid) nodes=\(out.count)")
    print(out.joined(separator: "\n"))
    exit(0)

case "find":
    let needle = args.count > 1 ? args[1] : ""
    var found = 0
    var stack: [(AXUIElement, Int)] = [(root, 0)]
    while let (el, depth) = stack.popLast() {
        let hay = str(el, kAXTitleAttribute) + str(el, kAXValueAttribute) + str(el, kAXDescriptionAttribute)
        if !needle.isEmpty, hay.contains(needle) {
            print(describe(el, depth: depth))
            found += 1
        }
        if depth < 20 { for child in children(el) { stack.append((child, depth + 1)) } }
    }
    print("found=\(found)")
    exit(found > 0 ? 0 : 1)

case "text":
    var found = 0
    var stack: [(AXUIElement, Int)] = [(root, 0)]
    while let (el, depth) = stack.popLast() {
        let role = str(el, kAXRoleAttribute)
        if role == "AXTextField" || role == "AXTextArea" || role == "AXComboBox" {
            print(describe(el, depth: depth))
            found += 1
        }
        if depth < 20 { for child in children(el) { stack.append((child, depth + 1)) } }
    }
    print("inputs=\(found)")
    exit(found > 0 ? 0 : 1)

case "scrollup", "scrolldown":
    // 让滚动区域滚一页：AXScrollUpByPage / AXScrollDownByPage。
    // 用它替代滚轮事件 —— CGEvent 只有拿到了输入权限的那个 App 才能发，
    // 而 AX 动作在辅助功能权限下就能用。
    var hit = 0
    var stack: [(AXUIElement, Int)] = [(root, 0)]
    while let (el, depth) = stack.popLast() {
        if str(el, kAXRoleAttribute) == "AXScrollArea" {
            let action = command == "scrollup" ? "AXScrollUpByPage" : "AXScrollDownByPage"
            let err = AXUIElementPerformAction(el, action as CFString)
            print("scroll \(action): \(err == .success ? "ok" : "err=\(err.rawValue)")")
            hit += 1
            break
        }
        if depth < 20 { for child in children(el) { stack.append((child, depth + 1)) } }
    }
    exit(hit > 0 ? 0 : 1)

case "set":
    // 直接写 AXValue，绕开输入法：CGEvent 注入的字符会被中文输入法拦下改成别的字
    // （实测「滚动自测 1316」变成了「我感觉chogn」）。
    guard args.count > 1 else { fail("usage: set <text>") }
    var target: AXUIElement?
    var stack: [(AXUIElement, Int)] = [(root, 0)]
    while let (el, depth) = stack.popLast() {
        let role = str(el, kAXRoleAttribute)
        if role == "AXTextField" || role == "AXTextArea" { target = el; break }
        if depth < 20 { for child in children(el) { stack.append((child, depth + 1)) } }
    }
    guard let field = target else { fail("找不到输入框") }
    let err = AXUIElementSetAttributeValue(field, kAXValueAttribute as CFString, args[1] as CFTypeRef)
    print("set \(args[1].count) chars on \(str(field, kAXRoleAttribute)): \(err == .success ? "ok" : "err=\(err.rawValue)")")
    exit(err == .success ? 0 : 1)

case "press":
    // 按可见文字/描述点按钮（发送、停止…）。AXPress 比坐标点击稳：不依赖窗口位置。
    let needle = args.count > 1 ? args[1] : ""
    var hit: AXUIElement?
    var stack: [(AXUIElement, Int)] = [(root, 0)]
    while let (el, depth) = stack.popLast() {
        let hay = str(el, kAXTitleAttribute) + str(el, kAXDescriptionAttribute) + str(el, kAXValueAttribute)
        if hay.contains(needle), str(el, kAXRoleAttribute) == "AXButton" { hit = el; break }
        if depth < 20 { for child in children(el) { stack.append((child, depth + 1)) } }
    }
    guard let button = hit else { fail("找不到按钮: \(needle)") }
    let err = AXUIElementPerformAction(button, kAXPressAction as CFString)
    print("press \(needle): \(err == .success ? "ok" : "err=\(err.rawValue)")")
    exit(err == .success ? 0 : 1)

default:
    fail("unknown command: \(command)")
}
