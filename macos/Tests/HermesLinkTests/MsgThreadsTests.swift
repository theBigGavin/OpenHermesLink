import XCTest
@testable import HermesLink

/// `MsgThreads` 的规则测试。
///
/// 这几条规则全部来自真实故障（重复气泡、消息不全、乐观行消失），以前它们藏在
/// `AppState` 的私有方法里，只能靠"打开 App 看看"验证；现在是纯函数，逐条断言。
final class MsgThreadsTests: XCTestCase {

    private func msg(_ seq: Int64, _ id: String, dir: String = "node",
                     text: String = "x", at: String? = nil) -> Msg {
        Msg(seq: seq, msgId: id, direction: dir, text: text, kind: "message",
            at: at ?? ISO8601DateFormatter().string(from: Date()),
            node: "n", profile: "p", mediaUrl: nil)
    }

    // MARK: 去重

    func testDuplicateBaseIdAndSameTextCollapsesToOne() {
        // 网关撞 id 会加 `:nxx` 后缀；同方向同文本就是同一句话的重复下发。
        let rows = [msg(10, "abc"), msg(11, "abc:n1"), msg(12, "abc:n2")]
        XCTAssertEqual(MsgThreads.deduped(rows).count, 1)
    }

    func testDifferentTextSameBaseIsKept() {
        // 节点连发多条、msgId 撞在一起时，**不同文本**必须都留下（曾经被判重复丢掉 = "消息不全"）。
        let rows = [msg(10, "abc", text: "第一条"), msg(11, "abc", text: "第二条")]
        XCTAssertEqual(MsgThreads.deduped(rows).count, 2)
    }

    func testEmptyMsgIdRowsAreNeverDeduped() {
        let rows = [msg(1, "", text: "same"), msg(2, "", text: "same")]
        XCTAssertEqual(MsgThreads.deduped(rows).count, 2)
    }

    /// 文本不是唯一判据：两张**无文字**图片是两条消息，折叠会吞掉一张。
    /// （与 Android `Timeline.dedupeRedelivered` 同口径，2026-10-30 HO-10。）
    func testBlankTextWithDifferentMediaIsKept() {
        var a = msg(10, "pic:n1", text: "")
        a.attachments = [Attachment(mediaId: "m1", name: "a.png")]
        var b = msg(11, "pic:n2", text: "")
        b.attachments = [Attachment(mediaId: "m2", name: "b.png")]
        XCTAssertEqual(MsgThreads.deduped([a, b]).count, 2)
    }

    func testBlankTextWithSameMediaCollapses() {
        var a = msg(10, "pic:n1", text: "")
        a.attachments = [Attachment(mediaId: "m1", name: "a.png")]
        var b = msg(11, "pic:n2", text: "")
        b.attachments = [Attachment(mediaId: "m1", name: "a.png")]
        XCTAssertEqual(MsgThreads.deduped([a, b]).count, 1)
    }

    // MARK: 合并

    func testServerRowWinsOverLocalSameMsgId() {
        let local = [msg(-1, "abc", dir: "app", text: "hi")]
        let page = [msg(42, "abc", dir: "app", text: "hi")]
        let merged = MsgThreads.merge(local: local, page: page)
        XCTAssertEqual(merged.map(\.seq), [42], "服务端回显要顶掉本地乐观行，不能两行")
    }

    func testRecentOptimisticRowSurvives() {
        let local = [msg(-1, "local-only", dir: "app", text: "还没回执")]
        let page = [msg(42, "other")]
        let merged = MsgThreads.merge(local: local, page: page)
        XCTAssertEqual(merged.map(\.msgId), ["other", "local-only"], "乐观行必须留，且排在最后")
    }

    func testStaleOptimisticRowIsDropped() {
        let old = ISO8601DateFormatter().string(from: Date().addingTimeInterval(-3600))
        let local = [msg(-1, "stale", dir: "app", text: "上轮进程遗留", at: old)]
        let merged = MsgThreads.merge(local: local, page: [msg(42, "other")])
        XCTAssertEqual(merged.map(\.msgId), ["other"], "超 10 分钟无回执的乐观行要丢掉")
    }

    func testMergePreservesOrderAndDropsSecondCopyOfEcho() {
        let local = [msg(5, "a"), msg(-1, "b", dir: "app", text: "新发的")]
        let page = [msg(5, "a"), msg(6, "b", dir: "app", text: "新发的")]
        let merged = MsgThreads.merge(local: local, page: page)
        XCTAssertEqual(merged.map(\.seq), [5, 6])
    }

    // MARK: 批插入

    func testAppendingSkipsExistingSeqButKeepsNew() {
        let (rows, added) = MsgThreads.appending([msg(5, "a")], [msg(5, "a"), msg(4, "b")])
        XCTAssertEqual(added, 1)
        XCTAssertEqual(rows.map(\.seq), [4, 5], "按 seq 升序，重复 seq 不插入")
    }

    func testAppendingAllDuplicatesReportsZero() {
        let (rows, added) = MsgThreads.appending([msg(5, "a"), msg(6, "b")], [msg(5, "a")])
        XCTAssertEqual(added, 0)
        XCTAssertEqual(rows.map(\.seq), [5, 6])
    }
}
