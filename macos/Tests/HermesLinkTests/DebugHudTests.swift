import XCTest
@testable import HermesLink
/// 调试 HUD（M-3）：raw 快照是纯函数（同输入同输出、不读全局状态），且含真读数。
final class DebugHudTests: XCTestCase {
    private func input() -> DebugHudInput {
        DebugHudInput(appVersion: "0.7.26", appBuild: 329, endpoint: "https://hl.example:50191",
                      linkStatus: "linked", node: "node-1", profile: "default", rows: 200,
                      unread: 3, queue: 1, lastSeq: 12_345, lastReadAtMs: 1_700_000_000_000,
                      renderTotal: 210, renderUnchanged: 0, snapshotLabel: "快照 · 4 分钟前")
    }
    /// 纯函数（同输入同输出）+ 不读全局状态：改动 RenderProbe 的全局计数不改变同一输入的输出。
    func testSnapshotIsPureAndDoesNotReadGlobals() {
        let before = DebugHud.snapshot(input(), nowMs: 1_700_000_000_000)
        XCTAssertEqual(before, DebugHud.snapshot(input(), nowMs: 1_700_000_000_000))
        XCTAssertFalse(before.isEmpty)
        RenderProbe.reset()
        RenderProbe.record(rows: (0..<99).map {
            Msg(seq: Int64($0), msgId: "x\($0)", direction: "node", text: "t", kind: "message",
                at: nil, node: "n", profile: "p", mediaUrl: nil, replyTo: nil, resolvedChoice: nil)
        })
        XCTAssertEqual(before, DebugHud.snapshot(input(), nowMs: 1_700_000_000_000))
        RenderProbe.reset()
    }
    func testSnapshotCarriesReadings() {
        let text = DebugHud.snapshot(input(), nowMs: 1_700_000_000_000)
        for frag in ["HL 0.7.26 (329)", "endpoint=https://hl.example:50191", "link=linked",
                     "chat=node-1/default", "rows=200 unread=3 queue=1", "lastSeq=12345",
                     "render=total 210 unchanged 0", "snapshot=快照 · 4 分钟前"] {
            XCTAssertTrue(text.contains(frag), "缺 \(frag):\n\(text)")
        }
    }
    func testLastReadAgeAndEmptyChat() {
        let text = DebugHud.snapshot(input(), nowMs: 1_700_000_000_000 + 10 * 60_000)
        XCTAssertTrue(text.contains("lastRead=") && text.contains("10 分钟前"), text)
        let empty = DebugHud.snapshot(DebugHudInput(), nowMs: 0)
        XCTAssertTrue(empty.contains("chat=-") && empty.contains("lastRead=null"), empty)
        XCTAssertEqual(ageLabel(59_000), "刚刚")
        XCTAssertEqual(ageLabel(60_000), "1 分钟前")
        XCTAssertEqual(ageLabel(60 * 60_000), "1 小时前")
    }
}
