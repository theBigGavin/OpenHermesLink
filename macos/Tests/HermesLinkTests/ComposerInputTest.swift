import XCTest
@testable import HermesLink

/// 输入条按键的纯判定：Return/Shift/Option+Return **在光标处**换行、⌘Return 发送、
/// 普通字符在光标处插入（M-432）。
///
/// 旧实现（`M-2g`）是"把字符/换行追加到字符串末尾"的纯追加函数 —— 没有光标参数，
/// 所以在文本中间敲回车会落到末尾。修后签名必须带 `selection`，本文件用纯函数锁死：
/// 中间插入、行首/行尾插入、选区替换、粘贴后光标，各用例。
///
/// 光标/选区统一用 UTF-16 的 `NSRange`（与 `NSTextView.selectedRange()` 同坐标系）。
final class ComposerInputTest: XCTestCase {

    private func end(_ s: String) -> NSRange { ComposerInput.endSelection(in: s) }

    // MARK: - Return：在光标处换行（核心缺陷）

    func testReturnInMiddleInsertsAtCursorNotEnd() {
        // "abc|def"：光标在 c 与 d 之间。
        let r = ComposerInput.apply(.return, to: "abcdef", selection: NSRange(location: 3, length: 0))
        XCTAssertEqual(r.text, "abc\ndef", "回车必须插在光标处，不是追加到末尾")
        XCTAssertEqual(r.selection, NSRange(location: 4, length: 0), "光标要停在插入的换行之后")
        XCTAssertFalse(r.send)
    }

    func testReturnAtLineStart() {
        let r = ComposerInput.apply(.return, to: "abc", selection: NSRange(location: 0, length: 0))
        XCTAssertEqual(r.text, "\nabc")
        XCTAssertEqual(r.selection, NSRange(location: 1, length: 0))
    }

    func testReturnAtEnd() {
        let r = ComposerInput.apply(.return, to: "abc", selection: NSRange(location: 3, length: 0))
        XCTAssertEqual(r.text, "abc\n")
        XCTAssertEqual(r.selection, NSRange(location: 4, length: 0))
    }

    /// 换行时选中一段文本 → 整段被换行替换（不是"末尾再加一行"）。
    func testReturnReplacesSelection() {
        let r = ComposerInput.apply(.return, to: "abcdef", selection: NSRange(location: 2, length: 3))
        XCTAssertEqual(r.text, "ab\nf")
        XCTAssertEqual(r.selection, NSRange(location: 3, length: 0))
    }

    // MARK: - Shift / Option + Return：与裸 Return 同义，光标处换行

    func testNewlineInsertsAtCursor() {
        let r = ComposerInput.apply(.newline, to: "你好世", selection: NSRange(location: 2, length: 0))
        XCTAssertEqual(r.text, "你好\n世")
        XCTAssertEqual(r.selection, NSRange(location: 3, length: 0))
    }

    // MARK: - 普通字符：在光标处插入

    func testCharacterInsertsAtCursor() {
        let r = ComposerInput.apply(.character("b"), to: "ac", selection: NSRange(location: 1, length: 0))
        XCTAssertEqual(r.text, "abc")
        XCTAssertEqual(r.selection, NSRange(location: 2, length: 0))
        XCTAssertFalse(r.send)
    }

    func testCharacterReplacesSelection() {
        let r = ComposerInput.apply(.character("X"), to: "abc", selection: NSRange(location: 0, length: 1))
        XCTAssertEqual(r.text, "Xbc")
        XCTAssertEqual(r.selection, NSRange(location: 1, length: 0))
    }

    // MARK: - ⌘Return：发送且不改文本/光标

    func testCommandReturnSendsAndKeepsTextAndCaret() {
        let caret = NSRange(location: 1, length: 0)
        let r = ComposerInput.apply(.commandReturn, to: "你好", selection: caret)
        XCTAssertEqual(r.text, "你好", "⌘Return 只发送，不改文本")
        XCTAssertEqual(r.selection, caret, "发送不改光标")
        XCTAssertTrue(r.send)
    }

    // MARK: - 选区越界 / 无选区

    func testNSNotFoundSelectionFallsToEnd() {
        let r = ComposerInput.apply(.return, to: "abc",
                                    selection: NSRange(location: NSNotFound, length: 0))
        XCTAssertEqual(r.text, "abc\n")
        XCTAssertEqual(r.selection, NSRange(location: 4, length: 0))
    }

    func testOutOfRangeSelectionClampedToEnd() {
        let r = ComposerInput.apply(.character("!"), to: "ab",
                                    selection: NSRange(location: 99, length: 5))
        XCTAssertEqual(r.text, "ab!")
        XCTAssertEqual(r.selection, NSRange(location: 3, length: 0))
    }

    // MARK: - UTF-16（emoji 占两个 code unit，避免按 Character 数错位）

    func testCaretAfterEmojiUsesUTF16Length() {
        // "😀" = 2 个 UTF-16 unit，"a" = 1。
        let r = ComposerInput.apply(.character("b"), to: "😀a", selection: NSRange(location: 3, length: 0))
        XCTAssertEqual(r.text, "😀ab")
        XCTAssertEqual(r.selection, NSRange(location: 4, length: 0))
    }

    // MARK: - M-1047 组合输入（IME）：组合中不得回灌绑定文本 / 不得把光标弹到末尾

    /// 组合输入期间（`hasMarkedText == true`），视图里的 marked 文本是唯一真源；绑定此时可能
    /// 暂时落后。**绝不能按「绑定 ≠ 视图」回灌** —— 那会拆掉组合串，并把光标 `setSelectedRange`
    /// 弹到末尾（症状：组合输入后文字/光标跳到末尾）。旧实现（不判组合）在这里必红。
    func testComposingNeverOverwritesViewAndKeepsCaret() {
        let caret = NSRange(location: 5, length: 0)      // 光标在「前面你好」末位
        let sync = ComposerInput.externalSync(
            view: "前面你好", binding: "前面",             // 绑定落后于视图（marked 未上屏）
            hasMarkedText: true, currentSelection: caret)
        XCTAssertFalse(sync.apply, "组合输入期间不得用绑定回灌 —— 会拆掉组合串")
        XCTAssertEqual(sync.selection, caret, "组合期间不得把光标弹到末尾")
    }

    /// 组合串在文本**中间**时同理：视图 "abc你好def"、绑定 "abcdef"，光标在组合串之后。
    /// 旧实现会把光标弹到末尾并毁掉中间的组合。
    func testComposingInMiddleKeepsCaretInsideNotAtEnd() {
        let caret = NSRange(location: 5, length: 0)      // "abc你好" 之后、"def" 之前
        let sync = ComposerInput.externalSync(
            view: "abc你好def", binding: "abcdef",
            hasMarkedText: true, currentSelection: caret)
        XCTAssertFalse(sync.apply)
        XCTAssertEqual(sync.selection, caret)
        XCTAssertNotEqual(sync.selection.location, ("abc你好def" as NSString).length,
                          "组合中光标不得落到末尾")
    }

    /// 非组合、外部真改过草稿（切会话 / 发送后清空 / 失败还原）→ 仍要回灌并把光标放到末尾
    /// （M-432 原口径，不能被本修破坏）。
    func testExternalEditStillAppliesAndCaretGoesToEnd() {
        let sync = ComposerInput.externalSync(
            view: "旧草稿", binding: "切换后的草稿",
            hasMarkedText: false, currentSelection: NSRange(location: 1, length: 0))
        XCTAssertTrue(sync.apply, "外部改过草稿必须回灌")
        XCTAssertEqual(sync.selection, ComposerInput.endSelection(in: "切换后的草稿"))
    }

    /// 非组合、用户正在打字（视图 == 绑定）→ 不回灌、光标保持（不得因一次 SwiftUI 刷新把光标弹走）。
    func testUserTypingKeepsCaret() {
        let caret = NSRange(location: 2, length: 0)
        let sync = ComposerInput.externalSync(
            view: "ab", binding: "ab", hasMarkedText: false, currentSelection: caret)
        XCTAssertFalse(sync.apply)
        XCTAssertEqual(sync.selection, caret)
    }

    // MARK: - 端到端组合：粘一大段后在中间敲回车，光标留在插入点

    func testCompositionKeepsCaretAtInsertionPoint() {
        var text = "第一行"
        var caret = end(text)
        // 行尾回车 → 新起一行。
        var r = ComposerInput.apply(.return, to: text, selection: caret)
        text = r.text; caret = r.selection
        XCTAssertEqual(text, "第一行\n")
        // 输入字符落到新行。
        r = ComposerInput.apply(.character("a"), to: text, selection: caret)
        text = r.text; caret = r.selection
        XCTAssertEqual(text, "第一行\na")
        // 把光标移到行首（第一行前）再回车：必须插在最前面，不是末尾。
        r = ComposerInput.apply(.return, to: text, selection: NSRange(location: 0, length: 0))
        XCTAssertEqual(r.text, "\n第一行\na")
        XCTAssertEqual(r.selection, NSRange(location: 1, length: 0))
    }
}
