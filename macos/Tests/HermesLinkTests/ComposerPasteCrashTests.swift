import XCTest
import SwiftUI
import AppKit
@testable import HermesLink

/// M-436：粘贴长文本崩溃（SIGABRT，M-432 回归）的现场复现。
///
/// 崩溃栈：`ComposerNSTextView.draw → _resizeTextViewForTextContainer → setFrameSize →
/// NSHostingView.beginTransaction → NSWindow _postWindowNeedsUpdateConstraints → NSException → abort`
/// —— **绘制期改布局**。真身必须在「NSHostingView（SwiftUI）里挂输入框」这个真实宿主下才会崩，
/// 只 new 一个 NSTextView 不会。所以这里把 `ComposerTextView` 放进 NSHostingView 再压 100 行。
///
/// 修复前：本用例会把进程 abort（整条 swift test 红）；修复后：跑完不崩、且下列不变式成立。
@MainActor
final class ComposerPasteCrashTests: XCTestCase {

    private struct Host: View {
        @State private var text: String
        init(text: String) { _text = State(initialValue: text) }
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

    /// 复现：100 行草稿在真宿主里跑完整的 layout + draw。
    func testHundredLineDraftDoesNotAbortInHostingView() {
        let win = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 400, height: 200),
                           styleMask: [.titled], backing: .buffered, defer: false)
        win.contentView = NSHostingView(rootView: Host(text: Self.hundred))
        win.setFrameOrigin(NSPoint(x: -5000, y: -5000))
        win.orderFrontRegardless()
        for _ in 0..<8 {
            win.contentView?.layoutSubtreeIfNeeded()
            win.displayIfNeeded()
            RunLoop.current.run(mode: .default, before: Date().addingTimeInterval(0.02))
        }
        win.orderOut(nil)
        XCTAssertNotNil(win.contentView)
    }
}
