import XCTest
import SwiftUI
import AppKit
@testable import HermesLink

/// M-1108：反复粘贴大量文本卡死输入端的**成本 + 行为**判据。
///
/// owner 实测（2026-12-16）：「Mac 端重复复制粘贴大量的文本进入输入框，还是会出现卡死」。
/// 走读：文本粘贴没有分块、没有长度上限、没有节流 —— `NSTextView` 里草稿**无上界地长**，
/// 而每次 `didChangeText` → SwiftUI 绑定变更 → `sizeThatFits` 会用 `NSLayoutManager` 重新量
/// **整段**文本（`ComposerTextMeasure.height`）。逐次粘贴叠起来就是 O(总长²) 的主线程重排 ⇒ 卡死。
///
/// 本用例量的正是**公共入口**（真宿主里 `tv.paste(nil)` 连粘 N 次 × M KB）的墙钟耗时：
/// 修前草稿无界增长 → 超预算（红）；修后草稿被上限封顶、分块插入、测量被节流 → 稳在预算内（绿）。
@MainActor
final class ComposerLargePasteTests: XCTestCase {

    private struct Host: View {
        @State var text: String = ""
        var body: some View {
            ComposerTextView(text: $text,
                             placeholder: "发消息…",
                             font: NSFont.preferredFont(forTextStyle: .body),
                             onSend: {},
                             onPasteFiles: {})
                .frame(width: 340)
        }
    }

    private func find<T: NSView>(_ root: NSView, _ want: T.Type) -> T? {
        if let hit = root as? T { return hit }
        for s in root.subviews { if let hit = find(s, want) { return hit } }
        return nil
    }

    private func host(_ root: some View) -> NSWindow {
        let win = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 420, height: 220),
                           styleMask: [.titled], backing: .buffered, defer: false)
        win.contentView = NSHostingView(rootView: root)
        win.setFrameOrigin(NSPoint(x: -5000, y: -5000))
        win.orderFrontRegardless()
        return win
    }

    /// 一帧 `layout + display + runloop`：模拟用户一次「界面还能不能响应」。
    private func pump(_ win: NSWindow, frames: Int) {
        for _ in 0..<frames {
            win.contentView?.layoutSubtreeIfNeeded()
            win.displayIfNeeded()
            RunLoop.current.run(mode: .default, before: Date().addingTimeInterval(0.02))
        }
    }

    private func withPasteboardString(_ s: String, _ body: () -> Void) {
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
        pb.setString(s, forType: .string)
        body()
    }

    /// 单块约 256 KB 的文本（含换行，逼 `NSLayoutManager` 真的排多行）。
    private static func blob(kb: Int) -> String {
        let line = "粘贴的大段文本 pasted-line-0123456789 abcdefghijklmnopqrstuvwxyz\n"
        let need = kb * 1024
        return String(repeating: line, count: max(1, need / (line as NSString).length))
    }

    /// 连粘 N 次 × M KB：整段操作（含每次之后的那一帧）必须在预算秒数内完成。
    func testRepeatedLargePasteStaysResponsive() {
        let win = host(Host())
        defer { win.orderOut(nil) }
        pump(win, frames: 6)
        guard let tv = find(win.contentView ?? NSView(), ComposerNSTextView.self) else {
            XCTFail("composer 的 NSTextView 没建起来")
            return
        }
        tv.setSelectedRange(ComposerInput.endSelection(in: tv.string))

        let repeats = 20
        let blobKB = 256
        let budgetSeconds = 10.0
        let blob = Self.blob(kb: blobKB)

        let start = CACurrentMediaTime()
        var worstFrameMs = 0.0
        for _ in 0..<repeats {
            let frameStart = CACurrentMediaTime()
            withPasteboardString(blob) {
                tv.setSelectedRange(ComposerInput.endSelection(in: tv.string))
                tv.paste(nil)
            }
            pump(win, frames: 1)
            worstFrameMs = max(worstFrameMs, (CACurrentMediaTime() - frameStart) * 1000)
        }
        let elapsed = CACurrentMediaTime() - start
        let finalChars = (tv.string as NSString).length
        print("M-1108 READING repeats=\(repeats) blobKB=\(blobKB) finalChars=\(finalChars) "
              + "elapsedMs=\(Int(elapsed * 1000)) worstFrameMs=\(Int(worstFrameMs)) "
              + "budgetMs=\(Int(budgetSeconds * 1000))")

        XCTAssertLessThan(elapsed, budgetSeconds,
                          "连粘 \(repeats) 次 × \(blobKB) KB 花了 \(Int(elapsed * 1000))ms（预算 \(Int(budgetSeconds * 1000))ms）— 输入端又卡死了？")
        XCTAssertFalse(tv.string.isEmpty, "粘贴的内容必须落进文本视图（不是被静默丢弃）")
    }
}
