import XCTest
import SwiftUI
@testable import HermesLink

/// 组件层与 Android `ui/Components.kt` 的契约。
///
/// `chipColors` 的十个读数逐字对齐 `Components.kt:40 chipColors(tone, dark)`：
/// Neutral = surface-raised / on-surface-variant，Primary = primary-container，
/// Attention = attention（橙），Danger = danger（红），Live = live（青）。
final class ComponentsTest: XCTestCase {
    func testChipColorsMatchesAndroidLight() {
        XCTAssertEqual(chipColors(tone: .neutral, dark: false).bg, 0xFFFFFFFF)
        XCTAssertEqual(chipColors(tone: .neutral, dark: false).fg, 0xFF5C615C)
        XCTAssertEqual(chipColors(tone: .primary, dark: false).bg, 0xFFDFF5D2)
        XCTAssertEqual(chipColors(tone: .primary, dark: false).fg, 0xFFFFFFFF)
        XCTAssertEqual(chipColors(tone: .attention, dark: false).bg, 0xFFB35C00)
        XCTAssertEqual(chipColors(tone: .attention, dark: false).fg, 0xFFFFFFFF)
        XCTAssertEqual(chipColors(tone: .danger, dark: false).bg, 0xFFB3261E)
        XCTAssertEqual(chipColors(tone: .danger, dark: false).fg, 0xFFFFFFFF)
        XCTAssertEqual(chipColors(tone: .live, dark: false).bg, 0xFF2E6B5E)
        XCTAssertEqual(chipColors(tone: .live, dark: false).fg, 0xFFFFFFFF)
    }

    func testChipColorsMatchesAndroidDark() {
        XCTAssertEqual(chipColors(tone: .neutral, dark: true).bg, 0xFF232623)
        XCTAssertEqual(chipColors(tone: .neutral, dark: true).fg, 0xFFC0C6BF)
        XCTAssertEqual(chipColors(tone: .primary, dark: true).bg, 0xFF2C4A24)
        XCTAssertEqual(chipColors(tone: .primary, dark: true).fg, 0xFF1A2E14)
        XCTAssertEqual(chipColors(tone: .attention, dark: true).bg, 0xFFFFB77C)
        XCTAssertEqual(chipColors(tone: .attention, dark: true).fg, 0xFF1A2E14)
        XCTAssertEqual(chipColors(tone: .danger, dark: true).bg, 0xFFF2B8B5)
        XCTAssertEqual(chipColors(tone: .danger, dark: true).fg, 0xFF1A2E14)
        XCTAssertEqual(chipColors(tone: .live, dark: true).bg, 0xFF7BD8C4)
        XCTAssertEqual(chipColors(tone: .live, dark: true).fg, 0xFF1A2E14)
    }

    func testAllFiveTonesAreCovered() {
        XCTAssertEqual(ChipTone.allCases, [.neutral, .primary, .attention, .danger, .live])
    }

    /// 组件不自己写数字：内边距/字号必须直接取自 `Ux`。
    func testStateChipUsesTokens() {
        XCTAssertEqual(ChipMetrics.horizontalPadding, Ux.spaceXs)
        XCTAssertEqual(ChipMetrics.verticalPadding, Ux.space2xs)
        XCTAssertEqual(ChipMetrics.fontSize, Ux.labelSp)
    }

    func testEmptyStateUsesTokens() {
        XCTAssertEqual(EmptyMetrics.padding, Ux.spaceLg)
        XCTAssertEqual(EmptyMetrics.spacing, Ux.spaceXs)
        XCTAssertEqual(EmptyMetrics.titleSize, Ux.titleSp)
        XCTAssertEqual(EmptyMetrics.reasonSize, Ux.bodySmSp)
        XCTAssertEqual(EmptyMetrics.actionSpacing, Ux.space2xs)
    }

    /// AppBubble 的默认内边距与 Android 签名一致：水平 spaceSm、垂直 spaceXs。
    func testAppBubbleDefaultContentPadding() {
        XCTAssertEqual(BubbleMetrics.defaultContentPadding.leading, Ux.spaceSm)
        XCTAssertEqual(BubbleMetrics.defaultContentPadding.trailing, Ux.spaceSm)
        XCTAssertEqual(BubbleMetrics.defaultContentPadding.top, Ux.spaceXs)
        XCTAssertEqual(BubbleMetrics.defaultContentPadding.bottom, Ux.spaceXs)
    }

    /// M-2j：真机对照工具按这个固定 identifier 找气泡框；改名会让内边距退化成 unknown。
    func testBubbleAccessibilityIdentifierIsStable() {
        XCTAssertEqual(BubbleMetrics.accessibilityIdentifier, "bubble")
    }

    /// M-2j：会话行必须是**固定** 64（不是 minHeight）——sidebar List 的默认行内边距
    /// 会把 minHeight(64) 撑成真机读到的 72。标题/摘要/时间取 Android 同名层级。
    func testContactRowFitsFixedRowHeight() {
        XCTAssertEqual(ContactRowMetrics.height, Ux.rowMin)
        XCTAssertEqual(ContactRowMetrics.height, 64)
        XCTAssertEqual(ContactRowMetrics.titleSize, Ux.titleSp)
        XCTAssertEqual(ContactRowMetrics.previewSize, Ux.bodySp)
        XCTAssertEqual(ContactRowMetrics.labelSize, Ux.labelSp)
        // 垂直内边距 + 两行文字必须装进 64；这是行高不再被内容撑大的前提。
        let budget = ContactRowMetrics.verticalPadding * 2
            + ContactRowMetrics.titleSize + ContactRowMetrics.lineSpacing
            + max(ContactRowMetrics.previewSize, ContactRowMetrics.labelSize + 8)
        XCTAssertLessThanOrEqual(budget, ContactRowMetrics.height)
    }
}
