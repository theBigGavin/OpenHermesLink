import XCTest
@testable import HermesLink

/// 气泡分组的回归测试 —— 与 Android 的 `ChatGroupingTest` 同一批用例。
///
/// 规则：时间戳只在一组之末出现（换说话人 / 跨天 / 最后一条）。两端各自发明一套，
/// 同一个会话在两个客户端上就会长得不一样。
final class ChatGroupingTest: XCTestCase {

    private func msg(_ seq: Int64, dir: String, at: Date) -> Msg {
        let f = ISO8601DateFormatter()
        f.formatOptions = [.withInternetDateTime]
        return Msg(seq: seq, msgId: "m\(seq)", direction: dir, text: "x", kind: "message",
                   at: f.string(from: at), node: "n", profile: "p", mediaUrl: nil)
    }

    private var base: Date {
        Calendar.current.date(from: DateComponents(year: 2026, month: 10, day: 29, hour: 14, minute: 0))!
    }

    func testSameSenderRunShowsOneStampAtTheEnd() {
        let rows = [
            msg(1, dir: "node", at: base),
            msg(2, dir: "node", at: base.addingTimeInterval(20)),
            msg(3, dir: "node", at: base.addingTimeInterval(40)),
        ]
        XCTAssertEqual(ChatGrouping.stamps(for: rows), [false, false, true])
    }

    func testSenderChangeClosesTheGroup() {
        let rows = [
            msg(1, dir: "node", at: base),
            msg(2, dir: "app", at: base.addingTimeInterval(10)),
        ]
        XCTAssertEqual(ChatGrouping.stamps(for: rows), [true, true])
    }

    func testCrossingMidnightClosesTheGroup() {
        let late = Calendar.current.date(from: DateComponents(year: 2026, month: 10, day: 29, hour: 23, minute: 58))!
        let after = Calendar.current.date(from: DateComponents(year: 2026, month: 10, day: 30, hour: 0, minute: 3))!
        let rows = [msg(1, dir: "node", at: late), msg(2, dir: "node", at: after)]
        XCTAssertEqual(ChatGrouping.stamps(for: rows), [true, true])
    }

    func testSingleMessageKeepsItsStamp() {
        XCTAssertEqual(ChatGrouping.stamps(for: [msg(1, dir: "node", at: base)]), [true])
    }

    func testEmptyTimeline() {
        XCTAssertEqual(ChatGrouping.stamps(for: []), [])
    }

    func testLengthAlwaysMatchesRows() {
        let rows = (1...17).map { msg(Int64($0), dir: $0 % 4 == 0 ? "app" : "node",
                                       at: base.addingTimeInterval(Double($0) * 60)) }
        XCTAssertEqual(ChatGrouping.stamps(for: rows).count, rows.count)
    }
}
