import XCTest
import SwiftUI
import AppKit
@testable import HermesLink

/// M-436 的**真粘贴路径**回归：挂载到真宿主（`NSHostingView` + `NSWindow`）之后，
/// 再把 100 行长文本经 `paste(_:)` 灌进文本视图（走 `didChangeText`），而不是像
/// `ComposerPasteCrashTests` 那样在**挂载前**就把长文本设好。
///
/// 为什么要另起一份：挂载前设文本只覆盖「静态长文本的 draw」；而 owner 实测的崩溃是
/// **粘贴**（内容在显示期变化）触发的 —— 内容变化后 `NSLayoutManager` 会在绘制期
/// `_resizeTextViewForTextContainer:`。只在挂载前设文本的用例过不了这条路径。
/// 修复前（M-432：`layout()` 里 setFrame）本用例会 abort；修复后不崩，且光标/滚动跟随插入点。
@MainActor
final class ComposerPasteMountedTests: XCTestCase {

    private struct Host: View {
        @State var text: String = "开头"
        var body: some View {
            ComposerTextView(text: $text,
                             placeholder: "发消息…",
                             font: NSFont.preferredFont(forTextStyle: .body),
                             onSend: {},
                             onPasteFiles: {})
                .frame(width: 320)
        }
    }

    private static let hundred = (1...100).map { "第 \($0) 行" }.joined(separator: "\n")

    private func find<T: NSView>(_ root: NSView, _ want: T.Type) -> T? {
        if let hit = root as? T { return hit }
        for s in root.subviews { if let hit = find(s, want) { return hit } }
        return nil
    }

    /// 挂载后粘贴 100 行：不崩 + 滚动到插入点可见（`scrollOffset` 不回到 0）。
    func testPasteAfterMountDoesNotAbortAndScrollsToCaret() {
        let win = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 400, height: 200),
                           styleMask: [.titled], backing: .buffered, defer: false)
        win.contentView = NSHostingView(rootView: Host())
        win.setFrameOrigin(NSPoint(x: -5000, y: -5000))
        win.orderFrontRegardless()
        defer { win.orderOut(nil) }
        for _ in 0..<5 {
            win.contentView?.layoutSubtreeIfNeeded()
            win.displayIfNeeded()
            RunLoop.current.run(mode: .default, before: Date().addingTimeInterval(0.02))
        }
        guard let tv = find(win.contentView ?? NSView(), ComposerNSTextView.self),
              let scroll = find(win.contentView ?? NSView(), ComposerScrollView.self) else {
            XCTFail("composer 的 NSTextView / NSScrollView 没建起来")
            return
        }

        // 真粘贴：把 100 行放进粘贴板，光标先移到末尾，再走 `paste(_:)`。
        // 先按 (type, data) 存下原剪贴板再还原（与 `ComposerTextViewTests` 同口径）。
        let pb = NSPasteboard.general
        let saved: [[(NSPasteboard.PasteboardType, Data)]]? = pb.pasteboardItems?.map { item in
            item.types.compactMap { t in item.data(forType: t).map { (t, $0) } }
        }
        defer {
            pb.clearContents()
            if let saved {
                pb.writeObjects(saved.map { pairs in
                    let item = NSPasteboardItem()
                    for (t, d) in pairs { item.setData(d, forType: t) }
                    return item
                })
            }
        }
        pb.clearContents()
        pb.setString(Self.hundred, forType: .string)
        tv.setSelectedRange(ComposerInput.endSelection(in: tv.string))
        tv.paste(nil)

        for _ in 0..<12 {
            win.contentView?.layoutSubtreeIfNeeded()
            win.displayIfNeeded()
            RunLoop.current.run(mode: .default, before: Date().addingTimeInterval(0.02))
        }

        XCTAssertTrue(tv.string.contains("第 100 行"), "粘贴的内容必须落进文本视图")
        XCTAssertEqual(tv.selectedRange(), ComposerInput.endSelection(in: tv.string),
                       "粘贴后光标应停在插入点之后")
        XCTAssertGreaterThan(scroll.contentView.bounds.origin.y, 0,
                             "滚动应跟随插入点，scrollOffset 不能回到 0（M-436 症状②）")
    }
}
