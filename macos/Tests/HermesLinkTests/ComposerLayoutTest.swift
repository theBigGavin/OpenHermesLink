import XCTest
@testable import HermesLink

/// 输入条与 Android 对齐（M-2k）：控件顺序、默认高度、以及多行长高封顶在 `maxLines`（#365）。
final class ComposerLayoutTest: XCTestCase {

    /// Android `ChatScreen.kt` 输入条 Row：`OutlinedTextField` → `Spacer(Ux.spaceXs)` →
    /// 附件 `IconButton` → 发送 `IconButton`。
    func testControlOrderMatchesAndroid() {
        XCTAssertEqual(ComposerLayout.order, [.field, .attach, .send])
    }

    /// 56 = Android Material `OutlinedTextField` 默认 56dp（2026-11-06 真机实测 56.1dp）。
    func testFieldDefaultHeightMatchesAndroidMaterial() {
        XCTAssertEqual(ComposerLayout.fieldDefaultHeight, 56, accuracy: 0.01)
        XCTAssertEqual(ComposerLayout.fieldHeight(lineCount: 1), 56, accuracy: 0.01)
    }

    /// 多行必须继续长高：默认 56 不是 `maxHeight`。
    func testFieldGrowsBeyondDefaultHeightOnMultipleLines() {
        XCTAssertGreaterThan(ComposerLayout.fieldHeight(lineCount: 3), 56)
        XCTAssertGreaterThan(ComposerLayout.fieldHeight(lineCount: 4), 56)
    }

    /// #365：粘贴多行文本后输入框只该长到 `maxLines` 行。
    ///
    /// 旧实现不封顶：粘 99 行时 `minHeight` 被撑到 99 行高，而 TextField 受
    /// `.lineLimit(1...4)` 只画 4 行 —— 容器里一大片空白，看起来像"粘贴后界面坏了"。
    /// 修前这条必 FAIL（99 行高 ≠ 4 行高）。
    func testFieldHeightIsCappedAtMaxLinesSoPasteDoesNotBlowUp() {
        XCTAssertEqual(ComposerLayout.maxLines, 4)
        let four = ComposerLayout.fieldHeight(lineCount: 4)
        XCTAssertEqual(ComposerLayout.fieldHeight(lineCount: 99), four, accuracy: 0.01,
                       "粘贴长文后输入框高度要停在 maxLines 行，不能随行数无限长高")
        XCTAssertEqual(ComposerLayout.fieldHeight(lineCount: 1000), four, accuracy: 0.01)
    }
}
