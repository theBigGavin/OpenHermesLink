import XCTest
import SwiftUI
import AppKit
@testable import HermesLink

/// 把输入框放进真宿主（`NSHostingView` + `NSWindow`）——滚动/长高这类行为只有在真宿主里才成立。
private struct WindowedComposer: View {
    @State private var text: String
    init(text: String) { _text = State(initialValue: text) }
    var body: some View {
        ComposerTextView(text: $text,
                         placeholder: "发消息…",
                         font: NSFont.preferredFont(forTextStyle: .body),
                         onSend: {},
                         onPasteFiles: {})
            .frame(width: 300)
    }
}

/// 宽度跟窗口走（`maxWidth`），用于「窗口改宽后重排」这条崩溃路径（M-436）。
private struct ResizableComposer: View {
    @State private var text: String = ""
    var body: some View {
        ComposerTextView(text: $text,
                         placeholder: "发消息…",
                         font: NSFont.preferredFont(forTextStyle: .body),
                         onSend: {},
                         onPasteFiles: {})
            .frame(maxWidth: .infinity)
    }
}

/// M-1047：IME 组合判据用的宿主模型。`tick` 代表**与本输入框无关的 SwiftUI 重绘**
/// （真机里由流式消息 / 计时器 / 改窗等触发）——组合中途这类重绘会跑 `updateNSView`。
@MainActor
private final class ComposerRerenderModel: ObservableObject {
    @Published var text: String
    @Published var tick = 0
    init(_ text: String) { self.text = text }
}

private struct RerenderComposer: View {
    @ObservedObject var model: ComposerRerenderModel
    var body: some View {
        let _ = model.tick   // 让 body 依赖无关状态：改 tick 即触发一次父级重绘
        ComposerTextView(text: $model.text,
                         placeholder: "发消息…",
                         font: NSFont.preferredFont(forTextStyle: .body),
                         onSend: {},
                         onPasteFiles: {})
            .frame(width: 300)
    }
}

@MainActor
private func hostInOffscreenWindow(_ root: some View) -> NSWindow {
    let win = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 400, height: 200),
                       styleMask: [.titled], backing: .buffered, defer: false)
    win.contentView = NSHostingView(rootView: root)
    win.setFrameOrigin(NSPoint(x: -5000, y: -5000))
    win.orderFrontRegardless()
    return win
}

@MainActor
private func pump(_ win: NSWindow, until: () -> Bool) {
    let deadline = Date().addingTimeInterval(3)
    while Date() < deadline {
        win.contentView?.layoutSubtreeIfNeeded()
        win.displayIfNeeded()
        RunLoop.current.run(mode: .default, before: Date().addingTimeInterval(0.02))
        if until() { break }
    }
}

/// 固定帧数的轻量 pump（`pump(_:until:)` 要等条件/超时，改宽这类场景只需跑几帧）。
@MainActor
private func pumpFrames(_ win: NSWindow, _ n: Int = 6) {
    for _ in 0..<n {
        win.contentView?.layoutSubtreeIfNeeded()
        win.displayIfNeeded()
        RunLoop.current.run(mode: .default, before: Date().addingTimeInterval(0.02))
    }
}

@MainActor
private func findScrollView(_ root: NSView) -> NSScrollView? {
    if let sv = root as? NSScrollView { return sv }
    for sub in root.subviews {
        if let hit = findScrollView(sub) { return hit }
    }
    return nil
}

@MainActor
private func findComposerTextView(_ root: NSView) -> ComposerNSTextView? {
    if let tv = root as? ComposerNSTextView { return tv }
    for sub in root.subviews {
        if let hit = findComposerTextView(sub) { return hit }
    }
    return nil
}

/// 输入框真身（`NSTextView` + `NSScrollView`）的行为读数（M-432 / M-436）。
///
/// 纯函数 `ComposerInputTest` 锁的是规则；这里锁的是"规则真的接在了 AppKit 文本系统上"：
/// 回车在光标处插入、选区被替换、粘贴落在光标处、多行可滚、滚到光标可见、高度封顶 4 行。
/// 「可滚 / 光标可见」这些用例要真宿主（`NSHostingView` + 窗口）才成立 —— M-436 的崩溃也
/// 只在真宿主里出现（另见 `ComposerPasteCrashTests`）。
@MainActor
final class ComposerTextViewTests: XCTestCase {

    private func makeTextView(_ text: String, caret: Int) -> ComposerNSTextView {
        let view = ComposerNSTextView()
        view.font = NSFont.preferredFont(forTextStyle: .body)
        view.string = text
        view.setSelectedRange(NSRange(location: caret, length: 0))
        return view
    }

    /// 症状①：文本中间敲回车不再落末尾，光标停在插入点之后。
    func testReturnInMiddleInsertsAtCursor() {
        let view = makeTextView("abcdef", caret: 3)
        view.insertNewline(nil)
        XCTAssertEqual(view.string, "abc\ndef")
        XCTAssertEqual(view.selectedRange(), NSRange(location: 4, length: 0))
    }

    func testShiftOptionReturnAlsoInsertsAtCursor() {
        let view = makeTextView("ab", caret: 1)
        view.insertNewlineIgnoringFieldEditor(nil)
        XCTAssertEqual(view.string, "a\nb")
        XCTAssertEqual(view.selectedRange(), NSRange(location: 2, length: 0))
    }

    func testReturnReplacesSelection() {
        let view = makeTextView("abcdef", caret: 2)
        view.setSelectedRange(NSRange(location: 2, length: 3))
        view.insertNewline(nil)
        XCTAssertEqual(view.string, "ab\nf")
        XCTAssertEqual(view.selectedRange(), NSRange(location: 3, length: 0))
    }

    /// 粘贴纯文本落在光标处，光标跟在粘贴内容之后（不是跳到末尾）。
    func testPasteTextLandsAtCursor() {
        let pb = NSPasteboard.general
        // 先按 (type, data) 存下原剪贴板内容再还原：`NSPasteboardItem` 在较新的 macOS 上
        // **不响应 `-copyWithZone:`**（旧写法 `$0.copy() as! NSPasteboardItem` 会抛
        // `unrecognized selector` → 整条 swift test 红）。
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
        pb.setString("XYZ", forType: .string)

        let view = makeTextView("abcdef", caret: 2)
        view.paste(nil)
        XCTAssertEqual(view.string, "abXYZcdef")
        XCTAssertEqual(view.selectedRange(), NSRange(location: 5, length: 0))
    }

    /// 症状②：40 行文本时文档视图比视口高 ⇒ `NSScrollView` 能滚。
    func testScrollableWhenContentExceedsViewport() {
        let forty = (1...40).map { "第\($0)行" }.joined(separator: "\n")
        let win = hostInOffscreenWindow(WindowedComposer(text: forty))
        defer { win.orderOut(nil) }
        var scroll: NSScrollView?
        pump(win, until: {
            scroll = findScrollView(win.contentView ?? NSView())
            return scroll?.documentView is ComposerNSTextView
        })
        guard let scroll, let tv = scroll.documentView as? NSTextView else {
            XCTFail("composer 的 NSScrollView / NSTextView 没建起来")
            return
        }
        XCTAssertTrue(scroll.hasVerticalScroller, "输入框必须有滚动条容器")
        XCTAssertGreaterThan(tv.frame.height, scroll.contentSize.height,
                             "40 行文本的文档视图要比视口高，否则滚不动（M-432 症状②）")
    }

    /// M-436 症状②：把光标移到末尾后，视图滚动到**光标可见**，`scrollOffset` 不回到 0。
    ///
    /// 旧实现每次文本/布局变化都重置滚动位置 → 多行时看不见最后一行，光标也动不了。
    func testCaretScrollsToCaretNotBackToTop() {
        let hundred = (1...100).map { "第 \($0) 行" }.joined(separator: "\n")
        let win = hostInOffscreenWindow(WindowedComposer(text: hundred))
        defer { win.orderOut(nil) }
        var scroll: NSScrollView?
        pump(win, until: {
            scroll = findScrollView(win.contentView ?? NSView())
            return scroll?.documentView is ComposerNSTextView
        })
        guard let scroll, let tv = scroll.documentView as? ComposerNSTextView else {
            XCTFail("composer 的 NSScrollView / NSTextView 没建起来")
            return
        }
        XCTAssertGreaterThan(tv.frame.height, scroll.contentSize.height,
                             "100 行文本的文档视图必须比视口高（否则无从滚动）")

        // 光标移到末尾（用键盘/程序等价动作），滚动应跟随到插入点。
        tv.setSelectedRange(ComposerInput.endSelection(in: tv.string))
        tv.scrollCaretToVisible()
        // 让滚动落定（有界）：连续两帧读数不变即认为稳定。
        var last = scroll.contentView.bounds.origin.y
        for _ in 0..<30 {
            win.contentView?.layoutSubtreeIfNeeded()
            win.displayIfNeeded()
            RunLoop.current.run(mode: .default, before: Date().addingTimeInterval(0.02))
            let now = scroll.contentView.bounds.origin.y
            if now == last { break }
            last = now
        }
        let scrolled = scroll.contentView.bounds.origin.y

        var caretRect = NSRect.zero
        if let lm = tv.layoutManager, let container = tv.textContainer, tv.string.utf16.count > 0 {
            let glyph = lm.glyphIndexForCharacter(at: tv.string.utf16.count - 1)
            caretRect = lm.boundingRect(forGlyphRange: NSRange(location: glyph, length: 1), in: container)
            caretRect.origin.y += tv.textContainerInset.height
        }
        XCTAssertNotEqual(scrolled, 0,
                          "滚到光标可见后 scrollOffset 不能回到 0（M-436 症状②）")
        // 光标必须真的落在可见区里（不是滚到第一行）——都在文本视图自己的坐标系里比。
        if !caretRect.isEmpty {
            XCTAssertTrue(tv.visibleRect.intersects(caretRect),
                          "末尾光标 \(caretRect) 必须落在可见区 \(tv.visibleRect) 内（M-436 症状②）")
        }
    }

    /// 高度：默认 56、封顶 4 行（与 Android `maxLines = 4` 同口径）。
    func testMeasuredHeightCappedAtFourLines() {
        let font = NSFont.preferredFont(forTextStyle: .body)
        let oneLine = ComposerTextMeasure.height(text: "一行", width: 300, font: font)
        let manyLines = ComposerTextMeasure.height(
            text: (1...40).map { "行\($0)" }.joined(separator: "\n"), width: 300, font: font)
        XCTAssertGreaterThan(manyLines, oneLine)
        XCTAssertEqual(ComposerLayout.fieldHeight(measuredTextHeight: manyLines),
                       ComposerLayout.maxLinesHeight, accuracy: 0.01,
                       "40 行文本的输入框高度必须封顶在 4 行")
        XCTAssertEqual(ComposerLayout.fieldHeight(measuredTextHeight: 0),
                       ComposerLayout.fieldDefaultHeight, accuracy: 0.01)
    }

    /// M-436 崩溃的旧路径之一就是「窗口改宽/SwiftUI 定高」时重排（M-432 在 `layout()` 里改 frame）。
    /// 真宿主里粘贴 100 行后再反复改窗口宽高重排，必须不崩（abort 由 xctest 进程整体失败暴露）。
    func testResizeAfterPasteDoesNotAbort() {
        let win = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 400, height: 220),
                           styleMask: [.titled, .resizable], backing: .buffered, defer: false)
        win.contentView = NSHostingView(rootView: ResizableComposer())
        win.setFrameOrigin(NSPoint(x: -5000, y: -5000))
        win.orderFrontRegardless()
        defer { win.orderOut(nil) }
        pumpFrames(win)

        guard let scroll = findScrollView(win.contentView ?? NSView()),
              let tv = scroll.documentView as? ComposerNSTextView else {
            XCTFail("composer 的 NSScrollView / NSTextView 没建起来")
            return
        }

        let pb = NSPasteboard.general
        pb.clearContents()
        pb.setString((1...100).map { "第 \($0) 行" }.joined(separator: "\n"), forType: .string)
        tv.setSelectedRange(ComposerInput.endSelection(in: tv.string))
        tv.paste(nil)
        pumpFrames(win)

        for width in [260.0, 640.0, 300.0, 900.0, 200.0] {
            var frame = win.frame
            frame.size.width = width
            win.setFrame(frame, display: true)
            pumpFrames(win)
        }

        XCTAssertTrue(tv.string.contains("第 100 行"), "粘贴的内容必须还在（重排后不丢）")
    }

    /// M-1047（owner 2026-12-15 实测）：中文 IME 组合输入后文字跳到末尾。
    ///
    /// 根因：组合期间 `textView.string` 里是 marked（未上屏）文本 —— 它是唯一真源，而 SwiftUI 的
    /// 绑定此刻**可能落后**（`textDidChange` 不把 marked text 写回 binding）。旧 `updateNSView` 只按
    /// 「`string != text`」就 `textView.string = text` 并把光标 `setSelectedRange(末尾)`——组合中途任何
    /// **无关重绘**（流式消息 / 计时器 / 改窗）都会跑到这里，于是组合串被拆掉、光标弹到末尾，提交后
    /// 中文落到文本末尾。修后组合期间不回灌，提交落在原光标处。
    func testComposingSurvivesUnrelatedRerenderAndCommitsAtCaret() {
        let model = ComposerRerenderModel("hello world")
        let win = hostInOffscreenWindow(RerenderComposer(model: model))
        defer { win.orderOut(nil) }
        var tv: ComposerNSTextView?
        pump(win, until: {
            tv = findComposerTextView(win.contentView ?? NSView())
            return tv != nil
        })
        guard let tv else {
            XCTFail("composer 的 NSTextView 没建起来")
            return
        }
        win.makeFirstResponder(tv)
        tv.setSelectedRange(NSRange(location: 5, length: 0))   // 光标在 "hello| world"
        pumpFrames(win)

        // 开始中文组合：在光标 5 处插入 marked text "nihao"。
        tv.setMarkedText("nihao", selectedRange: NSRange(location: 5, length: 0),
                         replacementRange: NSRange(location: NSNotFound, length: 0))
        pumpFrames(win)
        XCTAssertTrue(tv.hasMarkedText(), "组合应处于进行中")
        XCTAssertEqual(tv.string, "hellonihao world", "组合期间文本视图应含 marked text")

        // 组合中途来一次**无关重绘**（真机里由流式消息 / 计时器 / 改窗触发）。
        model.tick += 1
        pumpFrames(win, 10)
        XCTAssertEqual(tv.string, "hellonihao world",
                       "组合期间无关重绘不得清掉正在组合的 marked text（M-1047）")
        XCTAssertTrue(tv.hasMarkedText(), "无关重绘后组合必须仍在进行（M-1047）")

        // 提交候选词：中文必须落在原光标（"hello| world"）处，不是文本末尾。
        tv.insertText("你好", replacementRange: tv.markedRange())
        pumpFrames(win, 10)
        XCTAssertEqual(tv.string, "hello你好 world",
                       "中文必须落在原光标处，不是文本末尾（M-1047 owner 实测症状）")
        XCTAssertEqual(model.text, "hello你好 world", "提交后 binding 应同步为提交结果")
    }
}
