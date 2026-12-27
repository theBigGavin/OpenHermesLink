import XCTest
@testable import HermesLink

/// 回归 M-2g：短消息（「好的」）带撤回倒计时时，自然宽度必须能容下 footer，
/// 否则倒计时被钉死的气泡宽度挤没/截断。
final class BubbleWidthTest: XCTestCase {
    private let column = ChatMetrics.bubbleMaxWidth(columnWidth: AdaptiveLayout.columnWidth(nil))

    /// 「好的」+ 5 秒撤回倒计时：正文宽度之外的 footer 必须被算进气泡宽度。
    func testWithdrawFooterWidensShortBubble() {
        let width = BubbleWidth.naturalWidth(
            rawText: "好的", deleted: false, isCard: false, hasBlockMarkup: false,
            showsStamp: true, stamp: "18:59", isMine: true, withdrawSeconds: 5,
            maxWidth: column)
        let footer = BubbleWidth.footerWidth(
            showsStamp: true, stamp: "18:59", isMine: true, withdrawSeconds: 5)
        let contentWidth = (width ?? 0) - ChatMetrics.bubbleHorizontalPadding - 2
        XCTAssertGreaterThan(footer, TextMeasure.width("好的", size: Ux.bodySmSp),
                             "夹具要能复现缺陷：footer 比正文宽")
        XCTAssertGreaterThanOrEqual(contentWidth, footer)
    }

    /// 纯文本短消息（无 footer）宽度不因这次修复变宽。
    func testPlainShortBubbleWidthUnchanged() {
        let width = BubbleWidth.naturalWidth(
            rawText: "好的", deleted: false, isCard: false, hasBlockMarkup: false,
            showsStamp: false, stamp: nil, isMine: false, withdrawSeconds: nil,
            maxWidth: column)
        XCTAssertEqual(width ?? 0,
                       TextMeasure.width("好的", size: Ux.bodySmSp) + ChatMetrics.bubbleHorizontalPadding + 2,
                       accuracy: 0.5)
    }

    /// 长文本仍交给 maxWidth 约束，不越界。
    func testLongTextStaysWithinMaxWidth() {
        let long = String(repeating: "很长的消息内容，", count: 80)
        let width = BubbleWidth.naturalWidth(
            rawText: long, deleted: false, isCard: false, hasBlockMarkup: false,
            showsStamp: true, stamp: "18:59", isMine: true, withdrawSeconds: 5,
            maxWidth: column)
        XCTAssertNil(width, "超过上限应返回 nil，由 AppBubble 的 maxWidth 收口")
    }
}
