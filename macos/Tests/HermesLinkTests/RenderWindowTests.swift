import XCTest
@testable import HermesLink

/// 渲染窗口（HO-7）：只把最近 N 行交给列表，且**位置锚点必须留在窗口里**。
/// 后者是窗口化最容易踩的坑：锚点被切掉 → `ChatScroll` 以为锚点早于已加载窗口 → 去补页再回到底部，
/// 位置记忆看起来"失效"，但日志里全是正常的补页记录。
final class RenderWindowTests: XCTestCase {

    private func rows(_ n: Int) -> [Msg] {
        (0..<n).map { i in
            Msg(seq: Int64(100 + i), msgId: "w\(i)", direction: "node", text: "第\(i)条",
                kind: "message", at: nil, node: "n", profile: "p", mediaUrl: nil)
        }
    }

    func testCapZeroKeepsEverything() {
        let r = rows(1200)
        XCTAssertEqual(ChatListModel.renderWindow(r, cap: 0).count, 1200)
    }

    func testCapSmallerThanDataKeepsNewestTail() {
        let r = rows(1200)
        let out = ChatListModel.renderWindow(r, cap: 400)
        XCTAssertEqual(out.count, 400)
        XCTAssertEqual(out.first?.seq, 900, "窗口取的是最新一段，不是最早一段")
        XCTAssertEqual(out.last?.seq, 1299)
    }

    func testCapLargerThanDataIsNoOp() {
        let r = rows(300)
        XCTAssertEqual(ChatListModel.renderWindow(r, cap: 400).count, 300)
    }

    /// 锚点比窗口更早 → 窗口放宽到该锚点，且仍以最新一行为尾。
    func testAnchorOlderThanWindowWidensWindow() {
        let r = rows(1200)
        let out = ChatListModel.renderWindow(r, cap: 400, including: 200)   // seq 200 = 第 100 行
        XCTAssertEqual(out.first?.seq, 200)
        XCTAssertEqual(out.count, 1100)
        XCTAssertEqual(out.last?.seq, 1299)
    }

    /// 锚点已在窗口内 → 窗口不变（不要无谓地放大）。
    func testAnchorInsideWindowDoesNotWiden() {
        let r = rows(1200)
        XCTAssertEqual(ChatListModel.renderWindow(r, cap: 400, including: 1000).count, 400)
    }

    /// 锚点 seq 不落在任何一行（被删/未加载）→ 取"不晚于锚点"的最近一行，不要越过它。
    func testAnchorBetweenRowsUsesNearestEarlierRow() {
        let gapped = rows(1200).filter { $0.seq != 250 }
        let out = ChatListModel.renderWindow(gapped, cap: 100, including: 250)
        XCTAssertTrue(out.contains { $0.seq == 249 }, "锚点 250 缺失时必须把 249 放进窗口")
        XCTAssertEqual(out.count, 1050)
    }
}
