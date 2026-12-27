import XCTest
@testable import HermesLink

/// 版式规则锁死在这里：气泡上限 = 列宽 × 0.82 − 24（与 Android `bubbleMaxWidthDp` 同一条）。
final class ChatMetricsTest: XCTestCase {
    func testBubbleCapMatchesAndroid() {
        XCTAssertEqual(ChatMetrics.bubbleMaxWidth(columnWidth: 1000), 796, accuracy: 0.5)
        XCTAssertEqual(ChatMetrics.bubbleMaxWidth(columnWidth: 400), 304, accuracy: 0.5)
    }

    /// 回归：气泡上限必须随列宽走。写死 520 的那次，1680 宽的窗口里上限恒为 402，
    /// 半屏白放着 —— 有这条断言，再写死就会红。
    func testBubbleCapTracksColumnWidth() {
        let narrow = ChatMetrics.bubbleMaxWidth(columnWidth: 600)
        let wide = ChatMetrics.bubbleMaxWidth(columnWidth: 1200)
        XCTAssertGreaterThan(wide, narrow * 1.8, "列宽翻倍，气泡上限要跟着走（不是常量）")
        XCTAssertEqual(wide, 1200 * 0.82 - 24, accuracy: 0.5)
    }

    func testBubbleNeverCollapsesOnNarrowWindows() {
        XCTAssertEqual(ChatMetrics.bubbleMaxWidth(columnWidth: 120), 180)
    }

    /// M-2i：聊天气泡内边距与 Android `AppBubble` 签名默认值同源——水平 12、垂直 8，
    /// 不再由每个调用点各写一遍「四边 12」。
    func testBubblePaddingMatchesAndroidDefault() {
        XCTAssertEqual(ChatMetrics.bubblePadding.leading, Ux.spaceSm)
        XCTAssertEqual(ChatMetrics.bubblePadding.trailing, Ux.spaceSm)
        XCTAssertEqual(ChatMetrics.bubblePadding.top, Ux.spaceXs)
        XCTAssertEqual(ChatMetrics.bubblePadding.bottom, Ux.spaceXs)
        XCTAssertEqual(ChatMetrics.bubbleHorizontalPadding, Ux.spaceSm * 2)
        XCTAssertEqual(BubbleMetrics.defaultContentPadding.leading, ChatMetrics.bubblePadding.leading)
        XCTAssertEqual(BubbleMetrics.defaultContentPadding.top, ChatMetrics.bubblePadding.top)
    }

    func testTextMeasureGrowsWithLength() {
        let short = TextMeasure.width("好", size: 13)
        let long = TextMeasure.width("好，继续推进这条消息再长一点看看", size: 13)
        XCTAssertGreaterThan(long, short)
        XCTAssertGreaterThan(short, 0)
    }
}
