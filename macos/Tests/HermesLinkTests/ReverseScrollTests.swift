import XCTest
import CoreGraphics
@testable import HermesLink

/// M-1c-1：消息列表逆序模型 + 位置恢复的纯函数用例。
///
/// 修前（正序 `LazyVStack` + `scrollPosition(id:)` + 手工 stick）这些函数不存在，
/// 因此 `swift test` 是编译红；对应的行为也是反的：
///   * 列表第一条是最旧（不是最新）；
///   * 「贴底」判的是文档最大偏移（不是 0）；
///   * 屏顶行靠 `.scrollPosition(id:)` 每帧回写（不是内容坐标 frame + clip 几何）。
final class ReverseScrollTests: XCTestCase {
    private func msg(_ seq: Int64, _ text: String) -> Msg {
        Msg(seq: seq, msgId: "m\(seq)", direction: seq % 2 == 0 ? "app" : "node",
            text: text, kind: "message", at: nil, node: "n", profile: "p", mediaUrl: nil)
    }

    private func rows(_ n: Int) -> [Msg] {
        (0..<n).map { msg(Int64($0 + 1), "第\($0)条") }
    }

    /// 数据顺序：最新在前（index 0 = 视觉底部 = 最新一条），与 Android 的
    /// `timeline.asReversed()` + `reverseLayout = true` 同形。
    func testVisualOrderPutsNewestFirst() {
        let prepared = ChatListModel.prepare(rows: rows(3), unreadFrom: 0)
        XCTAssertEqual(ChatListModel.visualOrder(prepared).map(\.msg.seq), [3, 2, 1])
        XCTAssertEqual(ChatListModel.visualRows(rows(3)).map(\.seq), [3, 2, 1])
    }

    /// 反序模型里「贴底」是内容偏移 0，不是「文档最大偏移」。
    func testTailIsContentOffsetZeroNotMaxOffset() {
        XCTAssertTrue(ChatListModel.isAtTail(contentOffset: 0))
        XCTAssertTrue(ChatListModel.isAtTail(contentOffset: 7))
        XCTAssertFalse(ChatListModel.isAtTail(contentOffset: 12))
        // 视觉顶边 = 偏移 + 视口高度；贴底时是视口高度本身。
        XCTAssertEqual(ChatListModel.contentTopY(contentOffset: 0, viewportHeight: 600), 600)
        XCTAssertEqual(ChatListModel.contentTopY(contentOffset: 120, viewportHeight: 600), 720)
    }

    /// 视觉顶边落在哪一行：反序内容坐标里帧越大越靠视觉顶部。
    func testTopRowAtViewportTopUsesContentFrames() {
        let frames: [String: CGRect] = [
            "a": CGRect(x: 0, y: 0, width: 100, height: 50),     // 最新（视觉底部）
            "b": CGRect(x: 0, y: 50, width: 100, height: 50),
            "c": CGRect(x: 0, y: 100, width: 100, height: 50),   // 最旧（视觉顶部）
        ]
        XCTAssertEqual(ChatListModel.rowID(atContentY: 0, frames: frames), "a")
        XCTAssertEqual(ChatListModel.rowID(atContentY: 60, frames: frames), "b")
        XCTAssertEqual(ChatListModel.rowID(atContentY: 100, frames: frames), "c")
        XCTAssertEqual(ChatListModel.rowID(atContentY: 130, frames: frames), "c")
    }

    /// 视口顶边落在 8pt 行间距里时，取压在屏顶上的那一行（不是下面那一行）。
    func testTopRowInRowGapUsesTheRowAbove() {
        let frames: [String: CGRect] = [
            "a": CGRect(x: 0, y: 0, width: 100, height: 50),
            "b": CGRect(x: 0, y: 58, width: 100, height: 50),
        ]
        XCTAssertEqual(ChatListModel.rowID(atContentY: 54, frames: frames), "b")
    }

    /// 恢复：把目标行的视觉上边缘（maxY）放到视口顶边 → 偏移 = maxY - 视口高度。
    func testRestoreOffsetPutsRowTopAtViewportTop() {
        let h: CGFloat = 100
        let offset = ChatListModel.restoreOffset(rowMaxY: 240, viewportHeight: h)
        XCTAssertEqual(offset, 140)
        XCTAssertEqual(ChatListModel.contentTopY(contentOffset: offset, viewportHeight: h), 240)
    }

    /// 「被新消息追上」：新消息插在视觉底部，把锚点行整体推到更大的内容坐标；
    /// 保持同一行视觉位置所需的偏移要跟着增加同样的 delta。
    func testPreservedOffsetKeepsAnchorWhenNewestMessageArrives() {
        let viewport: CGFloat = 100
        let oldContentTop: CGFloat = 500
        let oldRowMaxY: CGFloat = 520
        let offsetFromTop = oldContentTop - oldRowMaxY          // 屏顶那一行在视口上方 20pt
        XCTAssertEqual(offsetFromTop, -20)

        // 新消息在内容坐标 0 插入，锚点行 maxY 从 520 被推到 580（delta=60）。
        let preserved = ChatListModel.preservedOffset(
            rowMaxY: 580, offsetFromTop: offsetFromTop, viewportHeight: viewport)
        XCTAssertEqual(preserved, 460)

        let newContentTop = ChatListModel.contentTopY(contentOffset: preserved, viewportHeight: viewport)
        XCTAssertEqual(newContentTop - 580, offsetFromTop, "锚点行相对屏顶的位置必须没变")
    }

    /// 搜索跳转：把目标行居中（视觉顶边 = 偏移 + 视口高度）。
    func testCenterOffsetPutsRowInTheMiddle() {
        let h: CGFloat = 200
        let offset = ChatListModel.centerOffset(rowMidY: 500, viewportHeight: h)
        XCTAssertEqual(offset, 400)
        XCTAssertEqual(ChatListModel.contentTopY(contentOffset: offset, viewportHeight: h) - 500, h / 2)
    }

    /// 锚点已经贴底时不能被校正成负数（内容比视口短 / 只剩最后一行）。
    func testPreservedOffsetClampsAtTail() {
        XCTAssertEqual(ChatListModel.preservedOffset(rowMaxY: 30, offsetFromTop: 0, viewportHeight: 100), 0)
    }

    /// 历史追加在视觉顶部（内容坐标尾部），已有行坐标不变 → 保存的屏顶行不动。
    func testHistoryAppendDoesNotChangeExistingTopRow() {
        var frames: [String: CGRect] = [
            "a": CGRect(x: 0, y: 0, width: 100, height: 50),
            "b": CGRect(x: 0, y: 50, width: 100, height: 50),
            "c": CGRect(x: 0, y: 100, width: 100, height: 50),
        ]
        let before = ChatListModel.rowID(atContentY: 120, frames: frames)
        frames["older"] = CGRect(x: 0, y: 150, width: 100, height: 50)   // 追加在视觉顶部
        let after = ChatListModel.rowID(atContentY: 120, frames: frames)
        XCTAssertEqual(before, "c")
        XCTAssertEqual(after, "c")
    }
}
