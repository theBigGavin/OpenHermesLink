// 屏幕提示条：Hermes 正在操作这台 Mac 时，在屏幕顶部显示一条橙色横幅。
//
// 为什么单独一个 App：agent-tools 那个二进制绑着屏幕录制的 TCC 授权，重编就会废掉；
// 这个提示条不需要任何权限，所以独立编。
//
// 关键：`ignoresMouseEvents = true` —— 鼠标点击穿透到下面的窗口，用户不需要"抢鼠标"。
//
//   swiftc -O -o ~/bin/HermesBusy.app/Contents/MacOS/HermesBusy tools/mac/busy-banner.swift
//   open -na ~/bin/HermesBusy.app --args "Hermes 正在操作 · 滚动门禁"
//   pkill -f HermesBusy      # 结束
import AppKit

let text = CommandLine.arguments.dropFirst().joined(separator: " ")
let title = text.isEmpty ? "Hermes 正在操作这台 Mac" : text

final class Banner: NSObject, NSApplicationDelegate {
    var panel: NSPanel?

    func applicationDidFinishLaunching(_ note: Notification) {
        NSApp.setActivationPolicy(.accessory)   // 不进 Dock、不抢焦点

        // 宽度按**实际文字**量出来：按字符数估宽对中文完全不准（实测字被截）。
        let font = NSFont.systemFont(ofSize: 13, weight: .semibold)
        let text = "⚙︎ " + title
        let textSize = (text as NSString).size(withAttributes: [.font: font])
        let rect = NSRect(x: 0, y: 0, width: ceil(textSize.width) + 44, height: 30)
        let p = NSPanel(contentRect: rect,
                        styleMask: [.borderless, .nonactivatingPanel],
                        backing: .buffered, defer: false)
        p.level = .statusBar
        p.isOpaque = false
        p.backgroundColor = .clear
        p.hasShadow = true
        p.ignoresMouseEvents = true          // 点击穿透：用户不用抢鼠标
        p.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .stationary]

        let box = NSView(frame: rect)
        box.wantsLayer = true
        box.layer?.backgroundColor = NSColor.systemOrange.withAlphaComponent(0.92).cgColor
        box.layer?.cornerRadius = 15

        let label = NSTextField(labelWithString: text)
        label.textColor = .black
        label.font = font
        label.alignment = .center
        label.frame = NSRect(x: 0, y: (rect.height - textSize.height) / 2,
                             width: rect.width, height: textSize.height)
        box.addSubview(label)
        p.contentView = box

        // 屏幕顶部居中（多屏时放主屏）
        if let screen = NSScreen.main {
            let f = screen.visibleFrame
            p.setFrameOrigin(NSPoint(x: f.midX - rect.width / 2,
                                     y: f.maxY - rect.height - 6))
        }
        p.orderFrontRegardless()
        panel = p
    }
}

let app = NSApplication.shared
let delegate = Banner()
app.delegate = delegate
app.run()
