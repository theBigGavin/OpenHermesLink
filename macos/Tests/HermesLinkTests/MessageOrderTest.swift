import XCTest
@testable import HermesLink

/// 气泡顺序的回归测试。
///
/// 这组断言对应 owner 报的"聊天气泡乱跳"：本地乐观消息（seq <= 0）必须排在最后，
/// 落库消息必须按 seq 升序，合并服务端页时不能把已有行重排掉。
final class MessageOrderTest: XCTestCase {

    private func msg(_ seq: Int64, _ id: String, dir: String = "node", text: String = "x") -> Msg {
        Msg(seq: seq, msgId: id, direction: dir, text: text, kind: "message",
            at: ISO8601DateFormatter().string(from: Date()),
            node: "n", profile: "p", mediaUrl: nil)
    }

    func testPendingStaysAtBottom() {
        let rows = [msg(-2, "local-b", dir: "app"), msg(10, "a"), msg(-1, "local-a", dir: "app"), msg(11, "b")]
        let ordered = Msg.ordered(rows)
        XCTAssertEqual(ordered.map(\.seq), [10, 11, -2, -1])
    }

    func testIdsAreUniqueEvenWithoutMsgId() {
        // 网关对节点自动生成的消息可能没有 msg_id：不能挤成同一个 ForEach id。
        let a = msg(5, ""), b = msg(6, "")
        XCTAssertNotEqual(a.id, b.id)
    }

    func testMergeKeepsLocalRowsAndPrefersServer() {
        let local = [msg(10, "a"), msg(11, "b")]
        let page = [msg(11, "b", text: "server"), msg(12, "c")]
        let merged = MsgThreads.merge(local: local, page: page)
        XCTAssertEqual(merged.map(\.seq), [10, 11, 12])
        XCTAssertEqual(merged.first { $0.seq == 11 }?.text, "server")
    }

    func testMergeReplacesOptimisticRowWithServerEcho() {
        let local = [msg(-1, "tmp-1", dir: "app", text: "你好"), msg(10, "a")]
        let page = [msg(10, "a"), msg(11, "tmp-1", dir: "app", text: "你好")]
        let merged = MsgThreads.merge(local: local, page: page)
        XCTAssertEqual(merged.map(\.seq), [10, 11])
        XCTAssertEqual(merged.filter { $0.text == "你好" }.count, 1)
    }

    func testMergeIsIdempotent() {
        let page = [msg(10, "a"), msg(11, "b")]
        let once = MsgThreads.merge(local: [], page: page)
        let twice = MsgThreads.merge(local: once, page: page)
        XCTAssertEqual(once.map(\.id), twice.map(\.id))
    }
}
