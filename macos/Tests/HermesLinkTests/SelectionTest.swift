import XCTest
@testable import HermesLink

/// 多选状态机 + 批量删除范围。对应"M1-3 多选没有入口"：`selectionBar` 早已画好、删除按钮
/// 也有实现，缺的是进入多选模式的入口。状态机（`ChatSelection`）与删除范围（`BatchDelete`）
/// 直接单测。
final class SelectionTest: XCTestCase {

    private func msg(_ msgId: String, dir: String) -> Msg {
        Msg(seq: 1, msgId: msgId, direction: dir, text: "t", kind: "message",
            at: ISO8601DateFormatter().string(from: Date()),
            node: "n", profile: "p", mediaUrl: nil)
    }

    func testEnterSelectThenExitClears() {
        let s = ChatSelection()
        s.begin()
        XCTAssertTrue(s.selecting)
        s.toggle("a")
        s.toggle("b")
        XCTAssertEqual(s.selected, ["a", "b"])
        s.clear()
        XCTAssertFalse(s.selecting)
        XCTAssertTrue(s.selected.isEmpty, "退出后选择必须清空")
    }

    func testToggleTwiceUnselects() {
        let s = ChatSelection()
        s.begin()
        s.toggle("a")
        s.toggle("a")
        XCTAssertTrue(s.selected.isEmpty)
    }

    func testBatchDeleteOnlyActsOnSelectedMine() {
        let mineSelected = msg("m1", dir: "app")
        let mineUnselected = msg("m2", dir: "app")
        let nodeSelected = msg("n1", dir: "node")
        let victims = BatchDelete.victims(rows: [mineSelected, mineUnselected, nodeSelected],
                                          selected: [mineSelected.id, nodeSelected.id])
        XCTAssertEqual(victims.map(\.id), [mineSelected.id], "批量删除只作用于选中项里自己发的")
    }
}
