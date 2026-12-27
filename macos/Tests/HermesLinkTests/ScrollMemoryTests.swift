import XCTest
@testable import HermesLink

/// 阅读位置记忆：与 Android `ScrollMemory` 同语义（seq + 是否贴尾）。
/// 这些断言防的正是"看起来记住了、其实记的是会变的东西"（下标 / 乐观行 id）。
final class ScrollMemoryTests: XCTestCase {
    private let node = "selftest-node"
    private let profile = "selftest-profile"

    override func tearDown() {
        ScrollMemory.clear(node: node, profile: profile)
        super.tearDown()
    }

    func testRoundTripAtTail() {
        ScrollMemory.save(node: node, profile: profile, seq: 30695, atTail: true)
        let a = ScrollMemory.load(node: node, profile: profile)
        XCTAssertEqual(a?.seq, 30695)
        XCTAssertEqual(a?.atTail, true)
    }

    func testRoundTripAnchor() {
        ScrollMemory.save(node: node, profile: profile, seq: 29000, atTail: false)
        let a = ScrollMemory.load(node: node, profile: profile)
        XCTAssertEqual(a?.seq, 29000)
        XCTAssertEqual(a?.atTail, false)
    }

    /// 乐观行（seq <= 0）不能记：它的 id/seq 在服务端回显后会变，存下来下次必然找不到。
    func testOptimisticRowIsNotStored() {
        ScrollMemory.save(node: node, profile: profile, seq: 42, atTail: false)
        ScrollMemory.save(node: node, profile: profile, seq: -1793456789, atTail: false)
        XCTAssertEqual(ScrollMemory.load(node: node, profile: profile)?.seq, 42,
                       "负数 seq 必须被忽略，不能覆盖已有锚点")
    }

    /// 同一 base msg_id + 同文本的重发行只留一条；不同 id 的同文（定时回执）必须都留。
    func testDuplicateBaseIdCollapsesButRepeatedIdsDoNot() {
        func m(_ seq: Int64, _ id: String, _ text: String) -> Msg {
            Msg(seq: seq, msgId: id, direction: "node", text: text, kind: "message",
                at: nil, node: "n", profile: "p", mediaUrl: nil, replyTo: nil,
                attachments: [], resolvedChoice: nil)
        }
        let rows = [
            m(10, "abc:n1a", "同一条重试"),
            m(12, "abc:n2b", "同一条重试"),      // 同一 base、同文本 → 折叠
            m(20, "xyz", "✅ Background task finished"),
            m(40, "uvw", "✅ Background task finished"), // 不同 id 的定时回执 → 保留
        ]
        let out = MsgThreads.deduped(rows)
        XCTAssertEqual(out.map(\.seq), [10, 20, 40])
    }

    func testUnknownConversationHasNoAnchor() {
        ScrollMemory.clear(node: node, profile: profile)
        XCTAssertNil(ScrollMemory.load(node: node, profile: profile))
    }
}
